# MK Landlord Briefing - GOV.UK monitor (prototype)

Weekly check of GOV.UK for new rules, guidance and consultations that affect
private landlords. Writes a DRAFT email digest and SMS lines for you to approve.
Nothing is sent automatically.

## Run it
    python briefing.py --days 30     # first run: look back 30 days
    python briefing.py               # each week after that (only new items)
    python briefing.py --sample      # offline demo

Optional: `export ANTHROPIC_API_KEY=...` and Claude writes the plain-English summaries.

Drafts land in `out/`. `state.json` remembers what was already included.

## Tune it
Edit QUERIES (what to search), INCLUDE / EXCLUDE (what counts as relevant)
and URGENT (what earns an SMS) at the top of briefing.py.

## Schedule it
Run weekly from GitHub Actions, a cron job, or a Make.com scenario that runs
the script and emails you the draft for approval.

## Next sources to add
- MK planning applications mentioning HMO / C4 (weekly list)
- MK City Council news and private sector housing pages (change detection)
- MK HMO register (monthly, report trends only, never names)
