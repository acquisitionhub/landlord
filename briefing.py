#!/usr/bin/env python3
"""
MK Landlord Briefing - weekly GOV.UK monitor (prototype)

Checks GOV.UK for new guidance, news and consultations that affect private
landlords in England, keeps only what's new since the last run, and writes a
DRAFT digest for you to check before anything is sent:

    out/digest-YYYY-MM-DD.html   email-ready draft
    out/digest-YYYY-MM-DD.md     same, as plain text / markdown
    out/sms-YYYY-MM-DD.txt       one-line alerts for urgent items only

Nothing is emailed or texted automatically. Approve the draft, then send it
from your email tool (or wire the approved file into Make.com).

Usage:
    python briefing.py                 # live run (needs internet access)
    python briefing.py --days 30       # first run: look back 30 days
    python briefing.py --sample        # offline demo using samples/govuk.json

Optional: set ANTHROPIC_API_KEY to have Claude write the plain-English
summaries. Without it, GOV.UK's own description is used.

Standard library only - no pip installs needed.
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "state.json"
OUT = HERE / "out"

# What to search GOV.UK for. Edit freely.
QUERIES = [
    "renters rights act",
    "private rented sector landlords",
    "houses in multiple occupation",
    "landlord database register rental property",
    "private rented sector ombudsman",
    "electrical safety private rented",
    "energy performance certificate landlords",
    "awaab's law private rented",
    "tenancy deposit",
    "letting agents",
]

# An item is kept if its TITLE is about private renting, or its description
# explicitly mentions landlords, tenants or letting. (Matching descriptions on
# broad words like "EPC" pulled in research papers.)
TITLE_TERMS = re.compile(
    r"landlord|tenan|renter|rented|rental|letting|HMO|multiple occupation|"
    r"deposit|eviction|possession|awaab|EPC|energy performance|electrical safety|"
    r"gas safety|smoke alarm|carbon monoxide|housing health|housing conditions",
    re.I,
)
DESC_TERMS = re.compile(r"landlord|tenan|letting|rented sector", re.I)
# Dropped: mainly about something else.
EXCLUDE = re.compile(
    r"regulator of social housing|\bRSH\b|registered provider|regulatory grad|holiday home|"
    r"universal credit|tribunal decision|UKUT|VAT notice",
    re.I,
)
# Social-housing-only items are dropped; items covering both sectors are kept.
SOCIAL = re.compile(r"social (landlord|tenant|housing|rented)", re.I)
PRIVATE = re.compile(r"private", re.I)
# Document types that are never sent (collections repeat their own documents).
SKIP_TYPES = {"document_collection", "research", "independent_report", "transparency"}
# Items worth an SMS: rules with a date, deadline or penalty.
URGENT = re.compile(r"deadline|comes into force|in force from|from \d+ \w+ 20\d\d|penalt|fines? of|consultation closes", re.I)


def is_relevant(r):
    title, desc = r.get("title", ""), r.get("description", "") or ""
    text = f"{title} {desc}"
    if r.get("content_store_document_type") in SKIP_TYPES:
        return False
    if EXCLUDE.search(text):
        return False
    if SOCIAL.search(text) and not PRIVATE.search(text):
        return False
    return bool(TITLE_TERMS.search(title) or DESC_TERMS.search(desc))


DOC_TYPES = {
    "news_story": "News", "press_release": "Announcement", "guidance": "Guidance",
    "detailed_guide": "Guidance", "open_consultation": "Consultation (open)",
    "closed_consultation": "Consultation (closed)", "consultation_outcome": "Consultation outcome",
    "statutory_guidance": "Statutory guidance", "official_statistics": "Statistics",
    "national_statistics": "Statistics",
}


def fetch_govuk(query, since):
    params = {
        "q": query,
        "count": "20",
        "filter_public_timestamp": f"from:{since.isoformat()}",
        "fields": "title,link,public_timestamp,description,content_store_document_type",
    }
    url = "https://www.gov.uk/api/search.json?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "MK-Landlord-Briefing/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("results", [])


def summarise_with_claude(item):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    prompt = (
        "You write a weekly update for private landlords in Milton Keynes, England.\n"
        "Summarise this GOV.UK item in at most 3 short plain-English sentences: "
        "what changed, who it affects, and what a landlord should do. "
        "Only use the information given; if it is unclear, say 'Read the full guidance.' "
        "No legal advice, no hype.\n\n"
        f"Title: {item['title']}\nType: {item['type']}\nDate: {item['date']}\n"
        f"Description: {item['description']}"
    )
    body = json.dumps({
        "model": "claude-haiku-5-5",
        "max_tokens": 200,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["content"][0]["text"].strip()
    except Exception as e:  # fall back quietly; the draft is reviewed anyway
        print(f"  Claude summary failed ({e}); using GOV.UK description.", file=sys.stderr)
        return None


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"seen": [], "last_run": None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7, help="look-back on first run (default 7)")
    ap.add_argument("--sample", action="store_true", help="use samples/govuk.json instead of the internet")
    args = ap.parse_args()

    state = load_state()
    today = dt.date.today()
    since = (dt.date.fromisoformat(state["last_run"]) if state["last_run"]
             else today - dt.timedelta(days=args.days))
    seen = set(state["seen"])

    raw = []
    if args.sample:
        raw = json.loads((HERE / "samples" / "govuk.json").read_text())
    else:
        for q in QUERIES:
            try:
                raw += fetch_govuk(q, since)
            except Exception as e:
                print(f"  '{q}' failed: {e}", file=sys.stderr)

    items, links = [], set()
    for r in raw:
        link = r.get("link", "")
        if not link or link in links or link in seen:
            continue
        if not is_relevant(r):
            continue
        links.add(link)
        items.append({
            "title": r.get("title", "").strip(),
            "url": "https://www.gov.uk" + link if link.startswith("/") else link,
            "link": link,
            "date": (r.get("public_timestamp") or "")[:10],
            "type": DOC_TYPES.get(r.get("content_store_document_type", ""), "Update"),
            "description": (r.get("description") or "").strip(),
        })
    items.sort(key=lambda i: i["date"], reverse=True)

    for it in items:
        it["summary"] = summarise_with_claude(it) or it["description"] or ""
        it["urgent"] = bool(URGENT.search(f"{it['title']} {it['summary']}")) or it["type"] == "Consultation (open)"

    OUT.mkdir(exist_ok=True)
    stamp = today.isoformat()
    nice = today.strftime("%-d %B %Y")
    footer = ("General information, not legal advice. Check the full guidance or take advice "
              "before acting. You're receiving this because you signed up to MK Landlord Briefing. "
              "Unsubscribe: [link]")

    # Markdown / plain text
    md = [f"# MK Landlord Briefing - {nice}", "", "DRAFT - check every item before sending.", ""]
    if not items:
        md.append("No new GOV.UK updates for landlords this week.")
    for it in items:
        flag = " (ACTION)" if it["urgent"] else ""
        md += [f"## {it['title']}{flag}", f"{it['type']} - {it['date']}", ""] + ([it["summary"], ""] if it["summary"] else []) + [
               f"Read more: {it['url']}", ""]
    md += ["---", footer]
    (OUT / f"digest-{stamp}.md").write_text("\n".join(md))

    # HTML email
    rows = "".join(
        f"""<tr><td style="padding:14px 0;border-bottom:1px solid #e5e5e5">
<div style="font-size:12px;color:#666">{html.escape(it['type'])} &middot; {it['date']}
{' &middot; <b style="color:#b45309">Action needed</b>' if it['urgent'] else ''}</div>
<div style="font-size:16px;font-weight:600;margin:4px 0">{html.escape(it['title'])}</div>
{'<div style="font-size:14px;line-height:1.5">' + html.escape(it['summary']) + '</div>' if it['summary'] else ''}
<div style="margin-top:6px"><a href="{html.escape(it['url'])}">Read the full guidance</a></div>
</td></tr>""" for it in items) or "<tr><td>No new GOV.UK updates for landlords this week.</td></tr>"
    page = f"""<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;max-width:600px;margin:auto;color:#222">
<p style="background:#fef3c7;padding:8px;font-size:12px">DRAFT - check every item before sending.</p>
<h1 style="font-size:22px">MK Landlord Briefing</h1>
<p style="color:#666;margin-top:-8px">What changed for Milton Keynes landlords this week &middot; {nice}</p>
<table width="100%" cellspacing="0">{rows}</table>
<p style="font-size:11px;color:#888;margin-top:24px">{html.escape(footer)}</p>
</body></html>"""
    (OUT / f"digest-{stamp}.html").write_text(page)

    # SMS: urgent items only, kept short
    sms = [f"MK Landlord Briefing: {it['title'][:90]} - {it['url']} Reply STOP to opt out"
           for it in items if it["urgent"]]
    (OUT / f"sms-{stamp}.txt").write_text("\n".join(sms) or "No urgent alerts this week.")

    # Remember what was included so it isn't repeated next week.
    # (In --sample mode state is left alone.)
    if not args.sample:
        state["seen"] = sorted(seen | links)[-2000:]
        state["last_run"] = stamp
        STATE.write_text(json.dumps(state, indent=1))

    print(f"{len(items)} new item(s), {len(sms)} urgent. Drafts in {OUT}/ (digest-{stamp}.html, .md, sms-{stamp}.txt)")


if __name__ == "__main__":
    main()
