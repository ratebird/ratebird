"""Build gas.html from index.html.

The Electric and Gas tabs run the same page code. index.html is the
Electric page; this script copies it to gas.html (after refreshing the shared header in index.html
and internet.html from scripts/header.html) with gas-specific
title, description, canonical link and starting tab, so each bill has
its own web address. Run it after any change to index.html:

    python scripts/build_pages.py
"""
import pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import site_header

ROOT = pathlib.Path(__file__).resolve().parent.parent
import site_url
BASE = site_url.base()  # pages pass through site_header.new_tabs(), which points them at this address first

SWAPS = [
    ('<h2 id="faqH">Common questions about Ohio electric and gas rates</h2>', '<h2 id="faqH">Common questions about Ohio natural gas rates</h2>'),
    ("<title>Ohio Electric Rates: Apples to Apples Comparison by ZIP Code | Ratebird</title>",
     # Search Console (Dec 2026): most gas searches say "apples to apples" / "price to compare".
     "<title>Ohio Natural Gas Prices: Apples to Apples Comparison | Ratebird</title>"),
    ('<meta name="description" content="Free Ohio electricity and natural gas rate checker. Compare your rate with the utility\'s Price to Compare and every supplier offer on PUCO\'s Apples to Apples chart, updated daily. Ohio Power (AEP Ohio), Ohio Edison, Duke, AES, Columbia Gas and more.">',
     '<meta name="description" content="Free Ohio natural gas rate checker. Compare your gas rate with your utility\'s standard price and every supplier offer on PUCO\'s Apples to Apples chart, updated daily. Columbia Gas, Enbridge Gas Ohio, Duke Energy and CenterPoint.">'),
    (f'<link rel="canonical" href="{BASE}">', f'<link rel="canonical" href="{BASE}gas.html">'),
    (f'<meta property="og:url" content="{BASE}">', f'<meta property="og:url" content="{BASE}gas.html">'),
    ('<meta property="og:title" content="Ohio Electric Rates: Apples to Apples Comparison by ZIP Code">',
     '<meta property="og:title" content="Are you overpaying for natural gas in Ohio?">'),
    ('<body data-cat="electric">', '<body data-cat="gas">'),
    # Gas-only heading. Names PUCO's chart as the source; Ratebird is not PUCO and not the official chart.
    ('<h1>Overpaying on your Ohio utility bills?</h1>\n<p class="sub">Check electric, gas and internet free. No signup.</p>',
     '<h1>Overpaying for natural gas in Ohio?</h1>\n<p class="sub">Every offer on PUCO\'s Apples to Apples chart, next to your '
     'utility\'s standard price. Free, no signup.</p>'),
    ('<a href="./" aria-current="page">', '<a href="./">'),
    ('<a href="gas.html">', '<a href="gas.html" aria-current="page">'),
]


ALERT_LABEL = "Get free rate alerts"
ALERT_BLURB = ("We check prices every day and send you a weekly or monthly update with offers that "
               "beat your rate, plus a reminder before your contract ends. Free, unsubscribe anytime.")


def same_alert_wording(s):
    """Every button that opens the alerts form says the same thing."""
    s = re.sub(r'(<button type="button" class="abtn[^"]*" data-alerts>(?:<svg.*?</svg>)?)[^<]*(</button>)',
               lambda m: m.group(1) + ALERT_LABEL + m.group(2), s, flags=re.S)
    s = re.sub(r'(<div class="acta"><p>)[^<]*(</p>)', lambda m: m.group(1) + ALERT_BLURB + m.group(2), s)
    s = re.sub(r'(<section class="acta abot"[^>]*><div><h2>)[^<]*(</h2><p>)[^<]*(</p>)',
               lambda m: m.group(1) + ALERT_LABEL + m.group(2) + ALERT_BLURB + m.group(3), s)
    return s


def main():
    # One shared header on the Electric and Internet pages (gas.html copies Electric).
    idx = ROOT / "index.html"
    s = site_header.inject(idx.read_text(), site_header.render(cur="electric", main_h1=True, alerts_here=True))
    s = site_header.inject_footer(s, site_header.footer(data="Prices from PUCO's Apples to Apples charts, checked every morning. <span id=\"upd\"></span>"))
    s = site_header.new_tabs(same_alert_wording(s))
    idx.write_text(s)
    net = ROOT / "internet.html"
    # Internet-only h1 so search engines see what the page is about (Ken approved 2027-01-01). Home and gas keep theirs.
    hdr = site_header.render(cur="internet", main_h1=True, alerts_hash="alerts-internet")
    assert '<h1>Overpaying on your Ohio utility bills?</h1>' in hdr
    hdr = hdr.replace('<h1>Overpaying on your Ohio utility bills?</h1>', '<h1>Compare Ohio internet providers by ZIP code</h1>')
    n = site_header.inject(net.read_text(), hdr)
    n = site_header.inject_footer(n, site_header.footer(data='Providers by ZIP from the FCC National Broadband Map (<span id="asof">updated twice a year</span>). Prices are advertised starting prices, <span id="chk"></span>. Availability can differ by street address.'))
    net.write_text(site_header.new_tabs(n))
    for name in ("terms.html", "privacy.html", "alerts-frequency.html", "about.html"):
        f = ROOT / name
        t = f.read_text()
        # Same header and bill tabs as every other page (Ken's rule), not just the wordmark.
        t = t.replace('<header><a class="wm" href="./">rate<b>bird</b></a></header>', site_header.START + site_header.END)
        if site_header.START in t:
            t = site_header.inject(t, site_header.render())
        t = site_header.inject_footer(t, site_header.footer())
        if 'href="site.css' not in t:
            t = t.replace('</head>', '<link rel="stylesheet" href="site.css">\n</head>', 1)
        if '--scar:' not in t:
            t = t.replace(':root{color-scheme:light dark;', ':root{color-scheme:light dark;--scar:#2B76BD;', 1)
        f.write_text(site_header.new_tabs(t))
    for old, new in SWAPS:
        if old not in s:
            sys.exit(f"build_pages: expected text not found in index.html:\n{old}")
        s = s.replace(old, new, 1)
    # Winter layout (Ken 2027-01-01): before a ZIP or utility is chosen, the gas price table fills the empty answer
    # spot; once one is chosen, ready() moves it back to #ptabHome below the offers. One table, always in the HTML.
    s = re.sub(r'<!-- season -->.*?<!-- /season -->\n?', '', s, flags=re.S)
    s = s.replace('Enter your ZIP code to see the best offer for your area.', 'Or tap your gas company:')
    s = s.replace('<p class="premsg" id="premsg">Or tap your gas company:</p>',
                  '<p class="premsg" id="premsg">Or tap your gas company:</p>\n<!-- price-table-top --><!-- /price-table-top -->', 1)
    (ROOT / "gas.html").write_text(s)
    print("wrote gas.html")


if __name__ == "__main__":
    main()
