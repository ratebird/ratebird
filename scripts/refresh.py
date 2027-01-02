"""Daily refresh of Ohio supplier offers from PUCO's Apples to Apples chart.

Writes data.json next to index.html. If any utility fails to load, the last
good copy of that utility is kept, so a PUCO outage never blanks the site.
Usage: python scripts/refresh.py [path/to/data.json]
"""
import csv, datetime, html, io, json, re, sys, time, urllib.parse, urllib.request
from http.cookiejar import CookieJar

OUT = sys.argv[1] if len(sys.argv) > 1 else "data.json"
BASE = "https://energychoice.ohio.gov/ApplesToApplesComparision.aspx?Category={cat}&TerritoryId={tid}&RateCode=1"
UTILS = [
    ("Electric", 2, "Ohio Power (AEP Ohio)", "Columbus, central & southern Ohio"),
    ("Electric", 7, "Ohio Edison (FirstEnergy)", "Akron, Youngstown, northeast & central Ohio"),
    ("Electric", 6, "The Illuminating Company (FirstEnergy)", "Cleveland area"),
    ("Electric", 3, "Toledo Edison (FirstEnergy)", "Toledo area"),
    ("Electric", 4, "Duke Energy Ohio", "Cincinnati area"),
    ("Electric", 9, "AES Ohio", "Dayton area"),
    ("NaturalGas", 8, "Columbia Gas of Ohio", "Columbus, Toledo, Mansfield & more"),
    ("NaturalGas", 1, "Enbridge Gas Ohio (formerly Dominion)", "Cleveland, Akron, Canton, Youngstown"),
    ("NaturalGas", 10, "Duke Energy Ohio (gas)", "Cincinnati area"),
    ("NaturalGas", 11, "National Fuel (formerly CenterPoint)", "Dayton area"),
]
DEFAULT_RE = re.compile(
    r"((?:Price to Compar ?e|Standard Choice Offer|SCO|SSO|Standard Service Offer)[^$]{0,260}?"
    r"\bi ?s:? *\$ ?([0-9]*\.[0-9]+|[0-9]+ ?\.[0-9]+) *(?:/|per) *(kWh|ccf|mcf))", re.I)
PERIOD_RE = re.compile(r"Effective ([A-Z][a-z]+ \d{1,2}, ?\d{4}),? (?:through|to|-) ([A-Z][a-z]+ \d{1,2}, ?\d{4})", re.I)
UA = {"User-Agent": "Mozilla/5.0 (compatible; RatebirdRefresh/1.0)"}


def num(x):
    try:
        return float(str(x).replace("$", "").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def fetch(cat, tid):
    url = BASE.format(cat=cat, tid=tid)
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    page = op.open(urllib.request.Request(url, headers=UA), timeout=60).read().decode("utf-8", "ignore")

    def field(name):
        m = (re.search(r'name="%s"[^>]*value="([^"]*)"' % re.escape(name), page)
             or re.search(r'value="([^"]*)"[^>]*name="%s"' % re.escape(name), page))
        return html.unescape(m.group(1)) if m else ""

    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)).replace("\xa0", " "))
    m = DEFAULT_RE.search(text)
    if not m:
        raise ValueError("default price not found")
    dprice, dunit = float(m.group(2).replace(" ", "")), m.group(3).lower()
    # Gas pages print the period right after the price ("- Effective November 25, 2026 through
    # December 29, 2026"); electric pages put it inside the Price to Compare sentence (defText).
    pm = PERIOD_RE.search(text, m.end(), m.end() + 200)
    body = urllib.parse.urlencode({
        "__EVENTTARGET": "ctl00$ContentPlaceHolder1$lnkExportToCSV", "__EVENTARGUMENT": "",
        "__VIEWSTATE": field("__VIEWSTATE"), "__VIEWSTATEGENERATOR": field("__VIEWSTATEGENERATOR"),
        "__EVENTVALIDATION": field("__EVENTVALIDATION")}).encode()
    req = urllib.request.Request(url, data=body, headers={**UA, "Content-Type": "application/x-www-form-urlencoded"})
    rows = list(csv.DictReader(io.StringIO(op.open(req, timeout=60).read().decode("utf-8-sig", "ignore"))))
    if not rows or "Price" not in rows[0]:
        raise ValueError("CSV export empty")
    scale = 0.1 if dunit == "mcf" else 1.0  # Enbridge quotes per Mcf; show per ccf
    offers = []
    for r in rows:
        p = num(r.get("Price")) * scale
        if p <= 0:
            continue
        offers.append({
            "s": " ".join((r.get("SupplierCompanyName") or "").split()), "p": round(p, 4),
            "t": r.get("RateType", ""), "term": int(num(r.get("TermLength"))),
            "etf": num(r.get("EarlyTerminationFee")), "fee": num(r.get("MonthlyFee")),
            "intro": r.get("IsIntroductoryOffer") == "Yes" or teaser_note(r.get("OfferDetails")),
            "bundle": bundle_only(r.get("OfferDetails")),
            "note": re.sub(r"\s+", " ", r.get("OfferDetails") or "").strip()[:220],
            "ph": r.get("SupplierPhone", ""),
            "url": fix_url(r.get("SignUpNowURL") or r.get("SupplierWebSiteUrl", "")),
        })
    return {"def": round(dprice * scale, 4), "unit": "kWh" if dunit == "kwh" else "ccf",
            "defText": m.group(1).strip(), "defPeriod": f"{pm.group(1)} through {pm.group(2)}" if pm else "",
            "offers": offers}


TEASER_RE = re.compile(
    r"\b(promo(?:tion(?:al)?)?|intro(?:ductory)?|teaser)\b(?!\s*code)"
    r"|\bfirst\s+(?:(?:one|1|two|2|three|3)\s+)?(?:month|bill|billing cycle)s?\b"
    r"|\bfor\s+(?:one|1|two|2|three|3)\s+(?:month|billing cycle)s?\b"
    r"|\bthen\s+(?:defaults?|reverts?|switch\w*|convert\w*|(?:monthly\s+)?variable)", re.I)


def teaser_note(note):
    """True when the offer note describes a short promo price (e.g. "Promo offer of $1.59/mcf for one month",
    "for two months then defaults to a variable rate") even if PUCO's IsIntroductoryOffer flag says No.
    A "promo code" alone is not a teaser. Such offers never count as picks and are never annualized."""
    return bool(TEASER_RE.search(note or ""))


BUNDLE_RE = re.compile(r"\b(only|must|requires?|required)\b[^.]{0,80}\bbundl", re.I)


def bundle_only(note):
    """True when PUCO's offer note says you must also buy the other fuel from the supplier
    (e.g. "ONLY AVAILABLE TO NEW CUSTOMERS WHO BUNDLE GAS & ELECTRIC"). Ken, 2026-12-21:
    such offers stay in the full list but never count as a pick or the lowest offer."""
    return bool(BUNDLE_RE.search(note or ""))


def fix_url(u):
    """PUCO lists some sign-up links without https:// (e.g. www.ngande.com),
    which browsers treat as a page on our own site. Add the scheme."""
    u = (u or "").strip()
    if u and not re.match(r"(?i)^https?://", u):
        u = "https://" + u.lstrip("/")
    return u


def main():
    try:
        old = {(u["cat"], u["name"]): u for u in json.load(open(OUT))["utilities"]}
    except Exception:
        old = {}
    out, failed = [], []
    for cat, tid, name, area in UTILS:
        c = "electric" if cat == "Electric" else "gas"
        try:
            for attempt in range(3):
                try:
                    got = fetch(cat, tid)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(10)
            out.append({"cat": c, "name": name, "area": area, **got})
            print(f"ok   {name}: {len(got['offers'])} offers, default {got['def']}/{got['unit']}")
        except Exception as e:
            failed.append(name)
            print(f"FAIL {name}: {e}; keeping last good copy")
            if (c, name) in old:
                out.append(old[(c, name)])
    if len(failed) == len(UTILS):
        sys.exit("Every utility failed; data.json left unchanged.")
    json.dump({"updated": datetime.date.today().isoformat(), "utilities": out},
              open(OUT, "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
