"""Build isp_zips.json: Ohio ZIP code -> home internet providers, from the FCC National Broadband Map.

Source: FCC Broadband Data Collection (BDC) public data API, state "Fixed Broadband" location files
for Ohio (FIPS 39). Each row is one provider at one home/business location. We keep residential
locations, map each location's census block to a ZIP (Census 2020 ZCTA, oh_block_zip.csv.gz),
and record, per ZIP, which providers serve what share of locations and their fastest advertised speed.

The FCC publishes new data twice a year (June and December "as of" dates), so this exits early
when isp_zips.json already holds the latest date.

Needs a free FCC account and API token: secrets FCC_USERNAME and FCC_API_TOKEN.
Usage: python scripts/refresh_internet.py isp_zips.json
"""
import csv, collections, gzip, io, json, os, sys, zipfile, urllib.request

API = "https://broadbandmap.fcc.gov/api/public/map"
STATE_FIPS = "39"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else "isp_zips.json"
MIN_SHARE = 0.05  # list a provider in a ZIP only if it reaches at least 5% of homes there

# FCC technology codes -> what people call them
TECH = {"10": "DSL", "40": "Cable", "50": "Fiber", "60": "Satellite", "61": "Satellite",
        "70": "Fixed wireless", "71": "Fixed wireless", "72": "Fixed wireless", "0": "Other"}

HEAD = {"username": os.environ.get("FCC_USERNAME", ""), "hash_value": os.environ.get("FCC_API_TOKEN", ""),
        "User-Agent": "ratebird-refresh/1.0 (+https://github.com/ratebird/ratebird)"}


def get(path, timeout=120):
    req = urllib.request.Request(f"{API}/{path}", headers=HEAD)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def main():
    if not HEAD["username"] or not HEAD["hash_value"]:
        sys.exit("FCC_USERNAME and FCC_API_TOKEN must be set (free account at broadbandmap.fcc.gov).")
    dates = sorted(d["as_of_date"][:10] for d in json.loads(get("listAsOfDates"))["data"]
                   if d.get("data_type") == "availability")
    as_of = dates[-1]
    try:
        if json.load(open(OUT)).get("as_of") == as_of:
            print(f"Already have FCC data as of {as_of}; nothing to do."); return
    except (OSError, ValueError):
        pass
    listing = json.loads(get(f"downloads/listAvailabilityData/{as_of}"))["data"]
    ohio = [f for f in listing if str(f.get("state_fips") or "").zfill(2) == STATE_FIPS]
    def is_fixed_state_file(f):
        text = " ".join(str(f.get(k) or "") for k in ("category", "subcategory", "technology_type")).lower()
        return "fixed" in text and str(f.get("category") or "").lower() == "state" and f.get("technology_code") not in (None, "")
    files = [f for f in ohio if is_fixed_state_file(f)]
    if not files:
        print(f"{len(listing)} files listed, {len(ohio)} for Ohio. Field values seen:")
        for k in ("category", "subcategory", "technology_type", "data_type"):
            print(f"  {k}: {sorted({str(f.get(k)) for f in listing})[:20]}")
        for f in ohio[:5]:
            print("  sample:", {k: v for k, v in f.items() if k != "file_id"})
        sys.exit(f"No Ohio fixed broadband files matched for {as_of}.")
    print(f"FCC data as of {as_of}: {len(files)} Ohio files")

    block_zip = {}
    with gzip.open(os.path.join(HERE, "oh_block_zip.csv.gz"), "rt") as f:
        for row in csv.DictReader(f):
            block_zip[row["block"]] = row["zip"]

    homes = collections.defaultdict(set)                    # zip -> residential location ids
    served = collections.defaultdict(collections.Counter)  # zip -> (brand, tech) -> locations served
    speed = collections.defaultdict(int)                    # (zip, brand, tech) -> fastest download
    for f in files:
        print(f"  {f.get('technology_code_desc') or f.get('technology_code')}: {f.get('file_name')}")
        zf = zipfile.ZipFile(io.BytesIO(get(f"downloads/downloadFile/availability/{f['file_id']}", timeout=900)))
        for name in zf.namelist():
            if not name.lower().endswith(".csv"):
                continue
            with zf.open(name) as raw:
                for r in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8")):
                    if r.get("business_residential_code") not in ("R", "X"):
                        continue
                    z = block_zip.get(r["block_geoid"])
                    if not z:
                        continue
                    loc = int(r["location_id"])
                    key = (r["brand_name"].strip(), TECH.get(r["technology"], "Other"))
                    homes[z].add(loc)
                    served[z][key] += 1
                    k = (z,) + key
                    speed[k] = max(speed[k], int(float(r["max_advertised_download_speed"] or 0)))

    zips = {}
    for z in sorted(served):
        n = len(homes[z])
        rows = [[b, t, speed[(z, b, t)], min(1.0, round(c / n, 2))] for (b, t), c in served[z].items()
                if c / n >= MIN_SHARE]
        rows.sort(key=lambda x: (-x[3], -x[2]))
        zips[z] = {"homes": n, "p": rows}
    json.dump({"as_of": as_of, "source": "FCC National Broadband Map", "zips": zips},
              open(OUT, "w"), separators=(",", ":"))
    print(f"Wrote {OUT}: {len(zips)} ZIPs")


if __name__ == "__main__":
    main()
