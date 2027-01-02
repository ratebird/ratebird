"""Weekly internet price watch (Ken 2027-01-02: weekly, not monthly).

Reads the public price pages of Spectrum, AT&T Fiber, Breezeline and Viasat and checks that every
price we show for them in internet.json still appears there. It NEVER changes internet.json or the
site: it only reports. Research reviews the report and the site is updated by hand in a PR.

Flags:
  MISSING        an amount Research saw on the page (or one we show) is gone: the price may have changed
  CHANGED        a watched text (Spectrum's disclosure "Rev." date) is gone
  COULDN'T READ  a page failed to load, was blocked, or had no readable prices. Never treated as "no change".
Other dollar amounts on a page are listed for reference only.
Flags go to the Research thread (they confirm on the provider's page; runners are out of state, so a
change may be regional). Only Spectrum, AT&T Fiber, Breezeline and Viasat; the rest stay on Research's monthly hand check.

Writes watch-internet.md (also the GitHub job summary). Exit code stays 0 so a blocked page doesn't
email anyone as a failed build; the summary line "FLAGS: n" says whether anything needs a look.
Usage: python scripts/watch_internet.py [internet.json] [out.md]
"""
import html, json, re, sys, urllib.request, datetime as dt, os

# What each page showed when Research checked it by hand (Jan 1-2, 2027). Any difference is flagged.
# Update these together with internet.json whenever a flagged change is confirmed.
PAGES = {
    "Spectrum": {
        "https://www.spectrum.com/internet": {"prices": [30, 40, 60]},
        "https://www.spectrum.com/policies/spectrum-broadband-disclosure": {"prices": [50, 85, 105, 20, 50, 10],
                                                                             "text": ["11/19/26"]},
    },
    # AT&T's "Was $60/$75/$90/$135" listed prices aren't in the plain page HTML (drawn later or regional; Research 2027-01-02):
    # soft checks, reported but not flagged.
    "AT&T": {"https://www.att.com/internet/fiber/": {"prices": [35, 50, 60, 100, 10], "soft": [60, 75, 90, 135]}},
    "Breezeline": {"https://www.breezeline.com/internet": {"prices": [20, 55, 30, 65, 40, 75, 40, 85]}},
    "Viasat": {"https://www.viasatinternet.com/satellite-internet/": {"prices": [39.99, 69.99, 69.99, 99.99, 109.99, 179.99, 30]}},
}
UA = "Mozilla/5.0 (compatible; ratebird-price-watch/1.0; +https://getratebird.com/how-we-rank.html)"
MONEY = re.compile(r"\$\s?(\d{1,3}(?:\.\d{2})?)(?!\d)")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def text_of(page):
    page = re.sub(r"(?is)<(style|noscript)\b.*?</\1>", " ", page)
    # keep script text: some sites put prices in JSON inside <script>
    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def norm(x):
    return f"{float(x):.2f}"


def ours(p):
    """Prices we show for this provider: plan prices plus '$X after' / 'listed price $X' in the notes."""
    want = set()
    for pl in p.get("plans", []):
        want.add(norm(pl["price"]))
        for m in re.finditer(r"\$(\d+(?:\.\d{2})?)\s+after|listed price \$(\d+(?:\.\d{2})?)", pl.get("note", "")):
            want.add(norm(m.group(1) or m.group(2)))
    return want


def check(net, get=fetch):
    rows, flags = [], 0
    provs = {p["name"]: p for p in net["providers"]}
    for name, pages in PAGES.items():
        p = provs.get(name, {})
        seen, bad, missing, gone_text = set(), [], set(), []
        for u, exp in pages.items():
            try:
                t = text_of(get(u))
            except Exception as e:  # blocked, timeout, 403, 404...
                bad.append(f"{u} ({type(e).__name__}: {str(e)[:80]})")
                continue
            found = {norm(m) for m in MONEY.findall(t)}
            if not found:
                bad.append(f"{u} (loaded, but no prices in the page text; it may need a browser)")
                continue
            seen |= found
            missing |= {norm(x) for x in exp.get("prices", [])} - found
            gone_text += [f'"{x}" on {u}' for x in exp.get("text", []) if x not in t]
        # our own notes ("$X after", "listed price $X") must be on the pages too
        soft = {norm(x) for e in pages.values() for x in e.get("soft", [])}
        if seen and not bad:  # with a page unread, its amounts can't be judged missing
            missing |= ours(p) - seen
        soft_gone = sorted((soft - seen) | (missing & soft), key=float)
        missing -= soft
        want = {norm(x) for e in pages.values() for x in e.get("prices", []) + e.get("soft", [])} | ours(p)
        new = sorted(seen - want, key=float)
        line = f"- **{name}** (we last confirmed it {p.get('checked', net.get('checked'))}):"
        if bad:
            flags += 1
            line += " COULDN'T READ " + "; ".join(bad) + ". Not the same as no change."
        if missing:
            flags += 1
            line += " MISSING from their page (changed or removed?): " + ", ".join("$" + m for m in sorted(missing, key=float)) + "."
        if gone_text:
            flags += 1
            line += " CHANGED: no longer shows " + "; ".join(gone_text) + "."
        if soft_gone:
            line += " Not in the page HTML (often normal; check by hand now and then): " + ", ".join("$" + m for m in soft_gone) + "."
        if new:
            line += " Other amounts on the page, for reference: " + ", ".join("$" + n for n in new[:25]) + "."
        if seen and not (bad or missing or gone_text):
            line += " no change: every price we expect is still there."
        rows.append(line)
    return flags, rows


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "internet.json"
    out = sys.argv[2] if len(sys.argv) > 2 else "watch-internet.md"
    net = json.load(open(src))
    flags, rows = check(net)
    md = (f"# Internet price watch, {dt.date.today():%Y-%m-%d}\n\nFLAGS: {flags}\n\n" + "\n".join(rows) +
          "\n\nThis report never changes the site. Research reviews any flag and the fix goes in a PR.\n")
    open(out, "w").write(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(md)
    if flags:
        print(f"::warning title=Internet price watch::{flags} flag(s); see the job summary")
    print(md)


if __name__ == "__main__":
    main()
