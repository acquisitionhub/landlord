#!/usr/bin/env python3
"""
MK landlord finder: filters HM Land Registry's CCOD dataset
("UK companies that own property in England and Wales") down to the
companies that own property in Milton Keynes, and ranks them by how many
titles they hold.

Usage:
    pip install pandas openpyxl
    python mk_landlords.py CCOD_FULL_2026_12.zip            # or the .csv
    python mk_landlords.py CCOD_FULL_2026_12.csv --min 3 --max 500

Output (same folder):
    MK_landlord_targets.xlsx   Targets sheet + All companies sheet
    MK_landlord_targets.csv    the Targets sheet as CSV
"""
import argparse
import re
import sys
import zipfile

import pandas as pd

# Milton Keynes postcode districts (MK1-MK15, MK16 Newport Pagnell,
# MK17 and MK19 villages). MK18 (Buckingham) and MK40-46 (Bedford) excluded.
MK_DISTRICTS = {f"MK{i}" for i in list(range(1, 18)) + [19]}

# Kinds of owner to keep: private companies. Councils, housing
# associations and societies are left out (they self-manage).
KEEP_CATEGORIES = {
    "Limited Company or Public Limited Company",
    "Limited Liability Partnership (LLP)",
    "Unlimited Company",
}

# Words that suggest a title is not a home. Used to estimate how many of a
# company's titles are residential; nothing is removed on this basis.
COMMERCIAL = re.compile(
    r"\b(?:UNIT|UNITS|INDUSTRIAL|WAREHOUSE|DEPOT|OFFICE|OFFICES|CAR PARK|"
    r"PARKING|LAND|PLOT|RETAIL|SHOP|STORE|SUPERMARKET|PETROL|GARAGE|"
    r"BUSINESS PARK|TRADING ESTATE|HOTEL|PUB|PUBLIC HOUSE|SUBSTATION|"
    r"SCHOOL|SITE)\b",
    re.I,
)

# Big names that own property but will never use a letting agent.
EXCLUDE_NAMES = re.compile(
    r"(?:NETWORK RAIL|TESCO|SAINSBURY|ASDA|MORRISON|ALDI|LIDL|NATIONAL GRID|"
    r"ANGLIAN WATER|UK POWER NETWORKS|OPENREACH|BRITISH TELECOM|"
    r"MCDONALD|HOUSING ASSOCIATION|HOUSING GROUP|HOMES ENGLAND|"
    r"MILTON KEYNES DEVELOPMENT PARTNERSHIP|PARKS TRUST)",
    re.I,
)


def open_csv(path):
    if path.lower().endswith(".zip"):
        z = zipfile.ZipFile(path)
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        return z.open(name)
    return open(path, "rb")


def outward(postcode):
    if not isinstance(postcode, str):
        return ""
    return postcode.strip().upper().split(" ")[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ccod", help="CCOD FULL file (.zip or .csv)")
    ap.add_argument("--min", type=int, default=3, help="min MK titles for Targets (default 3)")
    ap.add_argument("--max", type=int, default=500, help="max MK titles for Targets (default 500)")
    args = ap.parse_args()

    cols = ["Title Number", "Tenure", "Property Address", "District", "Postcode", "Date Proprietor Added"]
    for n in range(1, 5):
        cols += [f"Proprietor Name ({n})", f"Company Registration No. ({n})",
                 f"Proprietorship Category ({n})", f"Proprietor ({n}) Address (1)"]

    rows = []
    with open_csv(args.ccod) as fh:
        reader = pd.read_csv(fh, dtype=str, chunksize=200_000, encoding="utf-8",
                             encoding_errors="replace", keep_default_na=False)
        for i, chunk in enumerate(reader):
            # Match headers case-insensitively (the published file's casing varies).
            lower = {c.lower(): c for c in chunk.columns}
            chunk = chunk.rename(columns={lower[c.lower()]: c for c in cols if c.lower() in lower})
            in_mk = (chunk["District"].str.upper().str.contains("MILTON KEYNES", na=False)
                     | chunk["Postcode"].map(outward).isin(MK_DISTRICTS))
            mk = chunk[in_mk]
            for n in range(1, 5):
                name_col = f"Proprietor Name ({n})"
                if name_col not in mk.columns:
                    continue
                part = mk[mk[name_col].str.strip() != ""]
                rows.append(pd.DataFrame({
                    "Company": part[name_col].str.strip(),
                    "Company no": part[f"Company Registration No. ({n})"].str.strip(),
                    "Category": part[f"Proprietorship Category ({n})"].str.strip(),
                    "Owner address": part[f"Proprietor ({n}) Address (1)"].str.strip(),
                    "Title": part["Title Number"],
                    "Tenure": part["Tenure"],
                    "Address": part["Property Address"],
                    "Postcode": part["Postcode"],
                    "Added": pd.to_datetime(part["Date Proprietor Added"], dayfirst=True, errors="coerce"),
                }))
            print(f"  read {(i + 1) * 200_000:,} rows...", file=sys.stderr)

    if not rows:
        sys.exit("No Milton Keynes titles found - check the file is the CCOD FULL file.")
    df = pd.concat(rows, ignore_index=True)
    df = df[df["Category"].isin(KEEP_CATEGORIES) & ~df["Company"].str.contains(EXCLUDE_NAMES)]
    df["Residential?"] = ~df["Address"].str.contains(COMMERCIAL, na=False)
    df["Area"] = df["Postcode"].map(outward)

    key = df["Company no"].where(df["Company no"] != "", df["Company"])
    g = df.groupby(key)
    out = pd.DataFrame({
        "Company": g["Company"].first(),
        "Company no": g["Company no"].first(),
        "Category": g["Category"].first(),
        "MK titles": g["Title"].nunique(),
        "Likely residential": g.apply(lambda x: x.loc[x["Residential?"], "Title"].nunique()),
        "Freehold": g.apply(lambda x: x.loc[x["Tenure"] == "Freehold", "Title"].nunique()),
        "Leasehold": g.apply(lambda x: x.loc[x["Tenure"] == "Leasehold", "Title"].nunique()),
        "Main areas": g["Area"].agg(lambda s: ", ".join(s.value_counts().index[:3])),
        "First added": g["Added"].min().dt.date,
        "Last added": g["Added"].max().dt.date,
        "Example addresses": g["Address"].agg(lambda s: " | ".join(s.dropna().unique()[:3])),
        "Owner address": g["Owner address"].first(),
    }).reset_index(drop=True)
    out["Companies House"] = out["Company no"].map(
        lambda n: f"https://find-and-update.company-information.service.gov.uk/company/{n.zfill(8)}"
        if n else "")
    out["Share residential"] = (out["Likely residential"] / out["MK titles"]).round(2)
    out = out.sort_values(["Likely residential", "MK titles"], ascending=False)

    targets = out[(out["Likely residential"] >= args.min)
                  & (out["Likely residential"] <= args.max)
                  & (out["Share residential"] >= 0.6)]

    with pd.ExcelWriter("MK_landlord_targets.xlsx") as xw:
        targets.to_excel(xw, sheet_name="Targets", index=False)
        out.to_excel(xw, sheet_name="All companies", index=False)
    targets.to_csv("MK_landlord_targets.csv", index=False)
    print(f"Done: {len(targets):,} target companies, {len(out):,} companies in total "
          f"own property in MK. Saved MK_landlord_targets.xlsx and .csv")


if __name__ == "__main__":
    main()
