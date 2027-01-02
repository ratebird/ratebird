"""Build the city and utility pages under ohio/.

Plain HTML pages that search engines can read, one per Ohio utility
that lets you shop and one per large Ohio city, plus a hub page.
They are rebuilt every morning after the offer refresh, so prices
on them match the rate checker.

Inputs: data.json, history.json, zips.json, isp_zips.json,
internet.json, scripts/oh_cities.json (city ZIPs from the Census
2020 ZCTA-to-place file).

    python scripts/build_local.py
"""
import datetime as _dt
import collections, html, json, pathlib, re, statistics, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import site_header

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / 'ohio'
import site_url
BASE = site_url.base()
E = html.escape


def load(name):
    return json.loads((ROOT / name).read_text())


DATA = load('data.json')
HIST = load('history.json') if (ROOT / 'history.json').exists() else {}
ZIPS = load('zips.json')
ISP = load('isp_zips.json')
NET = load('internet.json')
CITIES = load('scripts/oh_cities.json')
UPDATED = DATA['updated'][:10]


def nice(d):
    """'2026-12-31' -> 'December 31, 2026' for text people read; anything else is returned as is."""
    try:
        return f"{_dt.date.fromisoformat(str(d)[:10]):%B %-d, %Y}"
    except ValueError:
        return str(d)


DAY = nice(UPDATED)
try:
    from zoneinfo import ZoneInfo
    _ohio_today = _dt.datetime.now(ZoneInfo('America/New_York')).date()
except Exception:  # no tz data: fall back to the data date
    _ohio_today = _dt.date.fromisoformat(UPDATED)
TODAY = max(_dt.date.fromisoformat(UPDATED), _ohio_today)


def slug(s):
    s = re.sub(r'\(formerly [^)]*\)|\(FirstEnergy\)', '', s)
    s = s.replace('(gas)', 'gas').replace('The ', '')
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')


def short(name):
    return re.sub(r' \((FirstEnergy|formerly [^)]*|gas)\)', '', name)


def ulabel(u):
    n = short(u['name'])
    if u['name'].startswith(('National Fuel', 'Ohio Power')):
        return u['name']  # new names since Oct 2026; keep the old name visible because people still search it
    if n == 'Duke Energy Ohio':
        n += ' (electric)' if u['cat'] == 'electric' else ' (gas)'
    return n


for u in DATA['utilities']:
    base = ('centerpoint-energy-ohio' if u['name'].startswith('National Fuel') else 'aep-ohio' if u['name'].startswith('Ohio Power')
            else slug(u['name']))  # keep the address Google knows
    u['slug'] = base + ('-electricity-rates' if u['cat'] == 'electric' else '-rates')
    u['label'] = ulabel(u)
UBY = {u['name']: u for u in DATA['utilities']}


def fixed(o):
    return 'fixed' in o['t'].lower()


def safe(o):
    return fixed(o) and (o.get('term') or 0) >= 6 and not o.get('intro') and not o.get('fee') and not o.get('bundle')


def unit(u):
    return u['unit']


def price(p, u):
    if u['unit'] == 'kWh':
        c = f'{p * 100:.3f}'.rstrip('0').rstrip('.')
        if '.' in c and len(c.split('.')[1]) < 2:
            c += '0'
        return f'{c}¢/kWh'
    return f'${p:.3f}/{unit(u)}'


USAGE = {'electric': 900, 'gas': 70}  # typical Ohio home per month: 900 kWh, about 70 ccf averaged over a year


def yearly(diff, u):
    return round(diff * USAGE[u['cat']] * 12)


def best(u, base=None):
    """Same pick as the main page: 'Best for most people' (fixed 12+ months, no cancel fee) when one beats the
    standard price, else the lowest fixed offer of 6+ months."""
    base = base if base is not None else u.get('def')
    top = sorted((o for o in u['offers'] if safe(o) and o['term'] >= 12 and not o.get('etf') and base and o['p'] < base), key=lambda o: o['p'])
    if top:
        return top[0]
    # Ken's rule: a pick must always cost less than the standard price. When nothing does, there is no pick.
    s = sorted((o for o in u['offers'] if safe(o) and (not base or o['p'] < base)), key=lambda o: o['p'])
    return s[0] if s else None


def lowest(u, base=None):
    """The real lowest fixed offer of 6+ months (safe() rules) that costs less than the standard price. Anything
    labeled "Lowest fixed" must use this, not best(), which prefers 12+ month no-fee offers (coordinator 2027-01-01)."""
    base = base if base is not None else u.get('def')
    s = sorted((o for o in u['offers'] if safe(o) and (not base or o['p'] < base)), key=lambda o: o['p'])
    return s[0] if s else None


def alerts_url(u):
    return ('../' if u['cat'] == 'electric' else '../gas.html') + '#alerts'


def ended(u):
    """'December 31, 2026' when this standard price has ended and PUCO hasn't posted the new one, else ''.
    Search lead 2027-01-02: then no page says "Stay put", "cheapest right now" or "$X less" against the old price."""
    if not u.get('def'):
        return ''
    nxt, per, st = change_info(u)
    return f'{(nxt - _dt.timedelta(days=1)):%B %-d, %Y}' if st == 'late' and nxt else ''


def ended_line(u):
    lab = E(u["label"])
    return (f'{lab if lab.startswith("The ") else "The " + lab} standard price ({price(u["def"], u)}) ended {ended(u)}, and the new one is not posted yet, '
            'so we can\'t say yet whether a fixed offer beats it.')


def no_pick(u):
    """What we say when no fixed 6+ month offer beats the standard price."""
    if ended(u):
        return ended_line(u)
    return (f'No fixed offer of 6 months or more beats the {E(u["label"])} standard price today.')


def pick_label(o):
    return 'Best for most people (fixed 12+ months, no fees)' if o and o['term'] >= 12 and not o.get('etf') else 'Lowest fixed offer, 6+ months'


def savings(diff, o, u):
    """'$105 over 6 months' for short fixed terms, '$210 a year' for 12+ months: never present a 6-month price as yearly."""
    m = o['term'] if (o.get('term') or 0) < 12 else 12
    amt = round(diff * USAGE[u['cat']] * m)
    return f'${amt} less over {m} months' if m < 12 else f'${amt} less a year'


def money(x):
    """$75, $12.50 (never $12.5)."""
    return f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def term(o):
    return f"{o['term']} months" if (o.get('term') or 0) > 1 else 'Month to month'


# ---------- page shell ----------
ICON = {
    'electric': '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z" fill="currentColor"/></svg>',
    'gas': '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2s6 5.5 6 11a6 6 0 0 1-12 0c0-2.6 1.4-4.6 2.6-5.8.3 1.9 1.3 3.1 2.4 3.6C10.5 7.6 12 2 12 2Z" fill="currentColor"/></svg>',
    'internet': '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 18.5a1.75 1.75 0 1 1 0 3.5 1.75 1.75 0 0 1 0-3.5ZM2.3 9.4a14 14 0 0 1 19.4 0l-1.8 1.9a11.4 11.4 0 0 0-15.8 0L2.3 9.4Zm3.6 3.6a9 9 0 0 1 12.2 0l-1.8 1.9a6.4 6.4 0 0 0-8.6 0L5.9 13Z" fill="currentColor"/></svg>',
}


def first_mention(body):
    # Search lead 2027-01-01: first mention on a page is 'Ohio Power Company (formerly AEP Ohio)', then the short label.
    if 'formerly AEP Ohio' in body:
        return body
    parts = re.split(r'(<[^>]*>)', body)
    for i, t in enumerate(parts):
        if not t.startswith('<') and 'Ohio Power (AEP Ohio)' in t:
            parts[i] = t.replace('Ohio Power (AEP Ohio)', 'Ohio Power Company (formerly AEP Ohio)', 1)
            break
    return ''.join(parts)


def page(path, title, desc, h1, sub, body, cur=None, crumbs=(), faq=(), faq_shown=True):
    up = '../' * path.count('/')
    body = first_mention(body)
    ld = _jsonld(path, crumbs, faq)
    if faq and faq_shown:
        body += faq_html(faq)
    bc = ''
    if crumbs:
        items = [('Ratebird', up or './')] + list(crumbs)
        bc = '<nav class="bc" aria-label="Breadcrumb">' + ' › '.join(
            f'<a href="{h}">{E(t)}</a>' if h else f'<span>{E(t)}</span>' for t, h in items) + '</nav>'
    url = page_url(path)
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title>
<meta name="description" content="{E(desc)}">
<link rel="canonical" href="{url}">
<meta name="theme-color" content="#2C3A47">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Ratebird">
<meta property="og:title" content="{E(title)}">
<meta property="og:description" content="{E(desc)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{BASE}og-image-v2.png">
<meta name="twitter:card" content="summary_large_image">
{ld}<link rel="icon" type="image/png" href="{up}favicon-64.png">
<link rel="apple-touch-icon" href="{up}apple-touch-icon-180.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wght@600;800&family=Nunito:wght@900&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}ohio/local.css">
<link rel="stylesheet" href="{up}site.css">
<script data-goatcounter="https://ratebird.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>
</head>
<body>
{site_header.render(up=up, cur=cur)}
<main><div class="wrap">
{bc}
<h1>{h1}</h1>
<p class="lede">{sub}</p>
<p class="pshare">{site_header.share_button('page', 'Share this page')}</p>
{body}
</div></main>
{site_header.footer(up=up, data=f"Electric and gas prices from PUCO's Apples to Apples charts, updated {DAY}. Internet providers from the FCC National Broadband Map ({E(nice(ISP.get('as_of', '')))}); advertised prices checked {E(nice(NET.get('checked', '')))}.")}
</body>
</html>
'''



# ---------- common questions + search markup (FAQPage, BreadcrumbList) ----------
def _plain(h):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', h)).replace('&amp;', '&').strip()


def faq_html(faq):
    return ('<section class="faq" aria-labelledby="faqH"><h2 id="faqH">Common questions</h2>'
            + ''.join(f'<details><summary>{E(q)}</summary><p>{a}</p></details>' for q, a in faq) + '</section>')


def page_url(path):
    """Public URL of a built page: a folder's index.html is its folder URL, as the sitemap lists it."""
    return BASE + (path[:-len('index.html')] if path.endswith('index.html') else path)


def _jsonld(path, crumbs, faq):
    out = []
    if crumbs:
        items = [('Ratebird', BASE)] + [(t, BASE + ('ohio/' + h if h and h != './' else 'ohio/') if h else page_url(path)) for t, h in crumbs]
        out.append({'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': i + 1, 'name': t, 'item': u} for i, (t, u) in enumerate(items)]})
    if faq:
        out.append({'@context': 'https://schema.org', '@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': _plain(a)}} for q, a in faq]})
    return ''.join('<script type="application/ld+json">' + json.dumps(o, ensure_ascii=False).replace('</', '<\\/') + '</script>\n' for o in out)


def std_until(u):
    nxt, per, st = change_info(u)
    if st == 'posted':
        return f' It runs through {(nxt - _dt.timedelta(days=1)):%B %-d, %Y}.'
    if st == 'monthly':
        return ' It is reset every month.'
    if st == 'late' and nxt:
        return f' It ended {(nxt - _dt.timedelta(days=1)):%B %-d, %Y}, and the new price is not posted yet.'
    return ''


def beat_text(u):
    """'12 of 143 offers beat the Price to Compare today', or, once that price has ended, what they were below."""
    n, m = beat_count(u), len(u['offers'])
    if ended(u):
        return f"{n} of {m} offers are below the price that ended {ended(u)}. "
    return f"{n} of {m} offers beat the Price to Compare today. "


def beat_count(u):
    d = u.get('def')
    return sum(1 for o in u['offers'] if d and o['p'] + (o.get('fee') or 0) / USAGE[u['cat']] < d) if d else 0


def save_line(u):
    b, d = best(u), u.get('def')
    if ended(u):
        return ended_line(u) + f' <a href="{alerts_url(u)}">Get a free alert</a> when it is posted.'
    if not b:
        return no_pick(u) + ' Free alerts can let you know if one does.' if d else f'No fixed offer for 6 months or more is posted for {E(u["label"])} today.'
    t = f'{pick_label(b)}: {price(b["p"], u)} from {E(b["s"])}, {b["term"]} months'
    if d and b['p'] < d:
        return t + f', about {savings(d - b["p"], b, u)} than the standard price at {USAGE[u["cat"]]} {u["unit"]} a month.'
    return t + '. That is not below the standard price today.'

# ---------- chart (rate history) ----------
def chart(u):
    more = '<p class="note"><a href="gas-price-history.html">See prices since 2020</a></p>' if u['cat'] == 'gas' else ''
    return _chart(u).replace('</div>', more + '</div>', 1) if more else _chart(u)


def _chart(u):
    rows = [r for r in HIST.get(u['name'], []) if r[1] or r[2]]
    if len(rows) < 2:
        start = rows[0][0] if rows else UPDATED
        return (f'<div class="hist"><h2>Price history</h2><p class="note">We started saving {E(u["label"])} prices every morning on '
                f'{E(start)}. This chart fills in day by day: the standard price, the lowest fixed offer and the typical fixed offer.</p></div>')
    W, H, L, R, T, B = 640, 220, 56, 12, 14, 28
    vals = [v for r in rows for v in r[1:4] if v]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * .15 or hi * .05
    lo, hi = lo - pad, hi + pad
    n = len(rows)
    x = lambda i: L + (W - L - R) * i / (n - 1)
    y = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    def line(k, cls):
        pts = [(x(i), y(r[k])) for i, r in enumerate(rows) if r[k]]
        return f'<polyline class="{cls}" points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in pts)}"/>' if len(pts) > 1 else ''
    grid = ''.join(f'<line x1="{L}" x2="{W-R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/><text x="{L-6}" y="{y(v)+4:.1f}" text-anchor="end">{v*100:.1f}¢</text>'
                   for v in [lo + (hi - lo) * f for f in (.1, .5, .9)])
    xl = f'<text x="{L}" y="{H-8}">{E(rows[0][0])}</text><text x="{W-R}" y="{H-8}" text-anchor="end">{E(rows[-1][0])}</text>'
    tbl = ''.join(f'<tr><td>{E(r[0])}</td><td>{price(r[1], u) if r[1] else "–"}</td><td>{price(r[2], u) if r[2] else "–"}</td><td>{price(r[3], u) if r[3] else "–"}</td></tr>' for r in rows[-14:][::-1])
    return f'''<div class="hist"><h2>Price history</h2>
<svg viewBox="0 0 {W} {H}" role="img" aria-label="{E(u['label'])} prices from {E(rows[0][0])} to {E(rows[-1][0])}"><g class="grid">{grid}</g>{line(1, 'l-def')}{line(3, 'l-med')}{line(2, 'l-low')}<g class="xl">{xl}</g></svg>
<p class="key"><span class="k-def">Standard price</span><span class="k-low">Lowest fixed offer</span><span class="k-med">Typical fixed offer</span></p>
<details><summary>See the numbers</summary><table class="t"><thead><tr><th>Date</th><th>Standard</th><th>Lowest fixed</th><th>Typical fixed</th></tr></thead><tbody>{tbl}</tbody></table></details></div>'''


VERIFY = ("Prices can change. Before you switch, check your current rate on your bill, and confirm the price, "
          "contract length and fees on the supplier's website.")  # coordinator/Ken 2027-01-02: verify before switching


def offer_table(u, n=10):
    """Lowest fixed offers. Offers that cost more than the standard price are folded away, with a plain line
    saying nothing beats it, so nobody is shown a worse deal first (search lead UX pass, 2027-01-02).
    The sign-up link sits under the supplier's name, so it is on screen on phones."""
    rows = sorted((o for o in u['offers'] if safe(o)), key=lambda o: o['p'])
    if not rows:
        return '<p class="note">No fixed offers of 6 months or more today.</p>'
    d = u.get('def')
    beat = [o for o in rows if not d or o['p'] < d][:n]
    worse = [o for o in rows if d and o['p'] >= d][:n]

    def table(rs):
        tr = ''
        for o in rs:
            sv = (f'<span class="good">{(d - o["p"]) / d * 100:.0f}% less</span>' if d and o['p'] < d else
                  (f'<span class="bad">{(o["p"] - d) / d * 100:.0f}% more</span>' if d else ''))
            link = (f'<a class="go" href="{E(o["url"])}" target="_blank" rel="noopener nofollow">Switch →</a>' if o.get('url')
                    else E(o.get('ph') or ''))
            tr += (f'<tr><td><b>{E(o["s"])}</b><span class="sm">{link}</span></td><td class="n">{price(o["p"], u)}</td><td class="n">{sv}</td><td>{term(o)}</td>'
                   f'<td class="n">{money(o["etf"]) if o.get("etf") else "None"}</td></tr>')
        return ('<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr><th>Supplier</th>'
                f'<th class="n">Price</th><th class="n">vs standard</th><th>Term</th><th class="n">Cancel fee</th></tr></thead><tbody>{tr}</tbody></table></div>')

    if ended(u):
        return (f'<p class="note">{ended_line(u)} These are the lowest fixed offers today; the comparison is with the old price.</p>'
                + table(rows[:n]) + f'<p class="note">{VERIFY}</p>')
    out = table(beat) + f'<p class="note">{VERIFY}</p>' if beat else (f'<p><b>None of them costs less than the {E(u["label"])} standard price today.</b> '
                                     f'<a href="{alerts_url(u)}">Get a free alert</a> when one does.</p>')
    if worse and beat:
        return out
    if worse:
        out += f'<details class="ofold"><summary>See {len(worse)} fixed offers that cost more</summary>{table(worse)}</details>'
    return out


def cities_for(u):
    out = []
    for c in CITIES:
        zs = [z for z in c['zips'] if z in ZIPS]
        k = 'e' if u['cat'] == 'electric' else 'g'
        if zs and sum(1 for z in zs if u['name'] in ZIPS[z].get(k, [])) / len(zs) >= .3:
            out.append(c)
    return out


def price_change_faq(u):
    """'Did the X price go up?' from our own gas price history (search lead, 2027-01-01).
    Gas only: electric waits until PUCO posts the January prices. Left out when we have no earlier price,
    or when the history's latest row isn't today's standard price."""
    if u['cat'] != 'gas' or not u.get('def'):
        return None
    rows = [r for r in gas_rows() if r['utility'] == GAS_KEY.get(u['name'])]
    if len(rows) < 2 or abs(float(rows[-1]['price_per_ccf']) - u['def']) > 1e-9:
        return None
    prev, cur = rows[-2], rows[-1]
    a, b = float(prev['price_per_ccf']), float(cur['price_per_ccf'])
    lab = E(u['label'].replace(' (gas)', ''))  # 'Duke Energy Ohio (gas)' reads as 'Duke Energy Ohio's standard gas price'
    if abs(b - a) < 1e-9:
        what = f"{lab}'s standard gas price stayed at {price(b, u)} when its new period started on {nice(cur['period_start'])}."
    else:
        pct = abs(b - a) / a * 100
        what = (f"{'Yes' if b > a else 'No, it went down'}. {lab}'s standard gas price {'went up' if b > a else 'went down'} "
                f"from {price(a, u)} to {price(b, u)} on {nice(cur['period_start'])}, about {pct:.0f}% {'higher' if b > a else 'lower'}.")
    end = f" It runs through {nice(cur['period_end'])}." if cur.get('period_end') else ''
    return (f"Did the {u['label'].replace(' (gas)', '')} gas price go up?" if '(gas)' in u['label'] else f"Did the {u['label']} price go up?",
            f"{what}{end} Delivery charges are separate and change on their own schedule. "
            '<a href="gas-price-history.html">Ohio gas prices since 2020</a>.')


OHIO_POWER_NOTE = ('<p class="note">AEP Ohio has been called Ohio Power Company on bills since October 2026, and you don\'t need to do anything '
                   '(<a href="https://puco.ohio.gov/news/aep-ohio-is-now-ohio-power-company">PUCO</a>); the company says rates, account information and phone numbers '
                   'stay the same (<a href="https://www.aepohio.com/company/news/view?releaseID=12277">Ohio Power</a>).</p>\n')


def utility_page(u):
    b = best(u)
    d = u.get('def')
    n_all = len(u['offers'])
    n_beat = sum(1 for o in u['offers'] if d and o['p'] + (o.get('fee') or 0) / USAGE[u['cat']] < d)
    kind = 'electricity' if u['cat'] == 'electric' else 'natural gas'
    tool = '../' if u['cat'] == 'electric' else '../gas.html'
    q = f'?u={E(u["name"])}'
    stdname = 'Price to Compare' if u['cat'] == 'electric' else f'{std_name(u)} (the gas "price to compare")'
    boxes = f'''<div class="boxes">
<div class="box"><h2>Standard price</h2><div class="big">{price(d, u) if d else 'Not posted'}</div><p>What {E(u['label'])} charges if you haven't picked a supplier and aren't in a town program. Your bill calls it the {stdname}.{f' <b>This price ended {ended(u)}</b>, and the new one is not posted yet.' if ended(u) else ''}</p></div>
<div class="box best"><h2>{pick_label(b) if b and not ended(u) else 'Our pick'}</h2>{f'<div class="big">New price coming</div><p>Until the new standard price is posted, we can\'t say whether a fixed offer beats it. <a href="{alerts_url(u)}">Get a free alert</a> when it is posted, or check the rate on your bill below.</p>' if ended(u) else f'<div class="big">{price(b["p"], u)}</div><p>{E(b["s"])}, fixed for {b["term"]} months{", " + money(b["etf"]) + " to cancel" if b.get("etf") else ", no cancel fee"}.' + (f' About {savings(d - b["p"], b, u)} than the standard price, at {USAGE[u["cat"]]} {u["unit"]}/mo.' if d and b["p"] < d else ' Not below the standard price today.') + '</p>' if b else (f'<div class="big">Nothing fixed beats it</div><p>{no_pick(u)} <a href="{alerts_url(u)}">Get a free alert</a> when that changes.</p>' if d else '<p>None today.</p>')}</div>
<div class="box"><h2>Offers today</h2><div class="big">{n_all}</div><p>{n_beat} {"are below the standard price that ended " + ended(u) if ended(u) else "beat the standard price today"}, counting monthly fees.</p></div>
</div>
<p class="cta"><a class="btn" href="{tool}{q}">Check with the rate on your bill</a></p>'''
    cs = cities_for(u)
    chips = lambda cc: '<p class="chips">' + ''.join(f'<a href="{slug(c["name"])}.html">{E(c["name"])}</a>' for c in cc) + '</p>'
    if u['cat'] == 'gas':
        # Gas service is matched by county, so where two gas companies share a county we can't say which one is
        # the main one (Columbia Gas was listed first for Cleveland and Akron, where Enbridge serves most homes).
        sole = [c for c in cs if not shared_gas(c, u)]
        both = [c for c in cs if shared_gas(c, u)]
        clinks = (('<h2>Cities served</h2>' + chips(sole)) if sole else '') + (
            ('<h2>' + ('Also serves parts of' if sole else 'Serves parts of') + '</h2><p class="note">Another gas company serves these cities too. Check the company name on your gas bill.</p>' + chips(both)) if both else '')
    else:
        clinks = ('<h2>Cities served</h2>' + chips(cs)) if cs else ''
    body = f'''{boxes}
<h2>Lowest fixed {kind} offers today</h2>
<p class="note">Fixed price for 6 months or more, no teaser price, no monthly fee, and open to anyone (no gas + electric bundle required), lowest price first. <a href="{tool}{q}">See every offer, including variable and teaser prices</a>.</p>
{offer_table(u)}
{chart(u)}
{clinks}
<h2>How to switch</h2>
<p>Switching changes only who supplies your {kind}. {E(u['label'])} still delivers it, reads your meter and handles outages, and it sets the delivery charges, not the supplier. You may get one bill from the utility or a separate one from the supplier. Before you sign up, check the price, whether it's fixed, the term, any cancel or monthly fee, and what you pay after the term ends. <a href="../bill.html">Where to find your rate on your bill</a>.</p>'''
    # Search lead 2027-01-01: titles about 60 characters, no daily offer count; people search "price to compare",
    # also for gas. No "(electric)"/"(gas)" tag after the name.
    name = re.sub(r'\s*\((electric|gas)\)$', '', u['label'])
    if u['cat'] == 'electric':
        title = f"{name} Price to Compare & Electric Supplier Rates"
    else:
        title = f"{name}{'' if 'Gas' in name else ' Gas'} Price to Compare & Supplier Rates"
    if u['name'].startswith('Ohio Power'):
        title = 'Ohio Power (AEP Ohio) Price to Compare & Supplier Rates'  # Search lead 2027-01-01 (name correction)
    if len(title) <= 60 or u['name'].startswith('Ohio Power'):
        title += ' | Ratebird'
    _n, _p, _st = change_info(u)
    std_txt = (f"{price(d, u)} through {(_n - _dt.timedelta(days=1)):%b %-d}; new price not posted yet" if d and _st == 'late' and _n
               else price(d, u) if d else 'not posted')
    desc = (f"{name} {kind} {std_name(u)}: {std_txt}. Compare it with every supplier offer on PUCO's Apples to Apples chart"
            + (f", lowest fixed {price(lo['p'], u)}" if (lo := lowest(u)) else '') + ". Updated daily.")
    h1 = f"{E(name)} {kind} rates today"
    if u['name'].startswith('Ohio Power'):
        h1 = 'Ohio Power Company (AEP Ohio) electricity rates today'
        body = body.replace('<p class="cta">', OHIO_POWER_NOTE + '<p class="cta">', 1)  # below the price card (search lead)
    sub = f"{E(u['area'])}. Every supplier offer on PUCO's Apples to Apples chart, checked every day. Updated {DAY}."
    sn = std_name(u)
    faq = [
        (f"What is {u['label']}'s {sn} right now?",
         f"{price(d, u) if d else 'Not posted today'} for {kind} supply. It's what {E(u['label'])} charges if you haven't picked a supplier and aren't in a town program.{std_until(u) if d else ''} "
         f'See <a href="price-changes.html">when Ohio prices change next</a>.'),
        (f"Can I pay less than {u['label']}'s standard price?",
         (f"{save_line(u)} " if ended(u) else f"{n_beat} of the {n_all} supplier offers on PUCO's chart beat it today, counting monthly fees. {save_line(u)} ")
         + 'Always check the term, any cancel fee and what you pay after the term ends. ' + VERIFY),
        (f"Will {u['label']} still deliver my {kind} if I switch?",
         f"Yes. {E(u['label'])} still delivers it, reads your meter and handles outages. You may get one bill from the utility or a separate one from the supplier. Only the supply price changes."),
    ]
    if cs:
        faq.append((f"Which Ohio cities does {u['label']} serve?",
                    ', '.join(f'<a href="{slug(c["name"])}.html">{E(c["name"])}</a>' for c in cs[:12])
                    + (f' and {len(cs) - 12} more of the cities we cover' if len(cs) > 12 else '') + '. Service can depend on your street, so check your ZIP.'))
    pc = price_change_faq(u)
    if pc:
        faq.append(pc)
    if u['cat'] == 'electric':
        faq.append(('Is my town already buying my electricity?',
                    'Many Ohio towns buy power for residents as a group. In most of these programs, eligible homes are signed up automatically unless they opt out. '
                    '<a href="aggregation.html">See the town programs we have checked</a>.'))
    return page(f"ohio/{u['slug']}.html", title, desc, h1, sub, body, cur=u['cat'],
                crumbs=[('Ohio rates', './'), (u['label'], None)], faq=faq)


def isp_city(zs):
    tot = {}
    homes = 0
    for z in zs:
        r = ISP['zips'].get(z)
        if not r:
            continue
        h = r.get('homes') or 0
        homes += h
        best_by = {}
        for name, kind, down, cov in r['p']:
            key = (name, kind)
            if key not in best_by or cov > best_by[key][1]:
                best_by[key] = (down, cov)
        for key, (down, cov) in best_by.items():
            t = tot.setdefault(key, [0, 0])
            t[0] += h * cov
            t[1] = max(t[1], down)
    if not homes:
        return []
    out = [(n, k, down, w / homes) for (n, k), (w, down) in tot.items()]
    return sorted([o for o in out if o[3] >= .05 and o[1] != 'Satellite'], key=lambda o: -o[3])


def price_from(name, tech):
    """Lowest advertised starting price for this provider and connection type,
    and whether it is a first-year (teaser) price."""
    nl = name.lower()
    for p in NET['providers']:
        if any(m in nl for m in p['match']):
            pk = 'Fixed wireless' if p['kind'] == '5G home' else p['kind']
            ok = [x for x in p.get('plans', []) if x.get('price') and (x.get('kind') or pk) == tech]
            if not ok:
                return None
            x = min(ok, key=lambda x: x['price'])
            w = x.get('warn') or ''
            yrs = re.search(r'after (\d+) years', w)
            teaser = (f'price for {yrs.group(1)} years' if yrs else
                      '1st-year price' if re.match(r'(?i)first (year|12 months)', x.get('note') or '') or re.search(r'(?i)rises|goes up|increase', w) else '')
            return x['price'], teaser, x['down']
    return None


# ---------- City local detail (Search lead spec 2027-01-01; data in scripts/city_detail.json) ----------
DETAIL = load('scripts/city_detail.json')
CONTACT_DAYS = 120  # hide contacts not confirmed within this many days


def _tel(p):
    d = re.sub(r'\D', '', p)
    return d if len(d) <= 3 else '+1' + d[-10:]


def city_contacts(c):
    """'Who to call' box. Hidden when the contacts have not been confirmed recently.
    Each name links to its official page. On phones only Emergencies starts open."""
    d = DETAIL.get(c['name'])
    if not d or not d.get('contacts'):
        return ''
    ck = _dt.date.fromisoformat(d['checked'])
    if (TODAY - ck).days > CONTACT_DAYS:
        return ''
    n = E(c['name'])
    leak = 'Leave first, then call 911'
    out = f'<h2 id="contacts">Who to call in {n}</h2><div class="calls">'
    groups = []
    for x in d['contacts']:
        if x['group'] not in groups:
            groups.append(x['group'])
    for i, g in enumerate(groups):
        rows = [x for x in d['contacts'] if x['group'] == g]
        gas = [x for x in rows if (x.get('note') or '').startswith(leak)]
        out += f'<details class="callg{"" if i == 0 else " fold"}" open><summary><h3>{E(g)}</h3></summary>'
        if gas:
            h24 = (' The gas lines below are open 24 hours.' if len(gas) > 1 else ' The gas line below is open 24 hours.') if all('24 hours' in x['note'] for x in gas) else ''
            out += f'<p class="leak"><b>Smell gas?</b> Leave first, then call 911 and your gas company from a safe place.{h24}</p>'
        out += '<ul>'
        for x in rows:
            note = '' if x in gas else (x.get('note') or '')
            alt = f' or <a class="tel" href="tel:{_tel(x["alt_phone"])}">{E(x["alt_phone"])}</a>' if x.get('alt_phone') else ''
            out += (f'<li><a class="cw" href="{E(x["url"])}">{E(x["who"])}</a> <a class="tel" href="tel:{_tel(x["phone"])}">{E(x["phone"])}</a>{alt}'
                    + (f'<span class="cn">{E(note)}</span>' if note else '') + '</li>')
        out += '</ul></details>'
    return out + ('</div><script>if(matchMedia("(max-width:600px)").matches)document.querySelectorAll("details.callg.fold").forEach(d=>d.open=false)</script>'
                  f'<p class="note small">Tap a name for its official site. Checked {nice(d["checked"])} against each official site. '
                  f'Ratebird is not part of the City of {n} or any utility.</p>')


def city_figures(c, side=''):
    """Locator map (inline SVG, Census data) and, when we host one, a city hall photo."""
    mp = pathlib.Path(f'scripts/city_maps/{slug(c["name"])}.svg')
    if not mp.exists():
        return ''
    n = E(c['name'])
    out = ('<div class="cityfig"><figure class="cmap">' + mp.read_text().strip()
           + f'<figcaption>{n}, in {E(((DETAIL.get(c['name']) or {}).get("region", "") + " Ohio").strip())}. Map data: U.S. Census Bureau.</figcaption></figure>')
    ph = (DETAIL.get(c['name']) or {}).get('photo')
    img = pathlib.Path('ohio/img/' + ((ph or {}).get('local') or f'{slug(c["name"])}-city-hall.webp'))
    if ph and img.exists():
        out += (f'<figure class="cphoto"><img src="img/{img.name}" width="{ph.get("w", 800)}" height="{ph.get("h", 533)}" loading="lazy" decoding="async" alt="{E(ph["alt"])}">'
                f'<figcaption><a href="{E(ph["page"])}">{E(ph["credit"])}</a> (<a href="{E(ph["license_url"])}">license</a>)</figcaption></figure>')
    if side:
        out += f'<div class="cfside">{side}</div>'
    return out + '</div>'


def city_page(c):
    zs = [z for z in c['zips'] if z in ZIPS]
    body = ''
    lines = []
    for cat, k, word, tool in [('electric', 'e', 'Electricity', '../'), ('gas', 'g', 'Natural gas', '../gas.html')]:
        cnt = {}
        for z in zs:
            for n in ZIPS[z].get(k, []):
                cnt[n] = cnt.get(n, 0) + 1
        us = [UBY[n] for n, v in sorted(cnt.items(), key=lambda x: -x[1]) if n in UBY and v / len(zs) >= .1]
        if not us:
            continue
        cards = ''
        for u in us:
            b = best(u)
            d = u.get('def')
            sv = f' That is about {savings(d - b["p"], b, u)}, at {USAGE[cat]} {u["unit"]}/mo.' if b and d and b['p'] < d else ''
            if ended(u):
                b, sv = None, ''
            cards += (f'<div class="box"><h3>{E(u["label"])}</h3><p>Standard price <b>{price(d, u) if d else "not posted"}</b>.'
                      + (f' {pick_label(b)}: <b>{price(b["p"], u)}</b> from {E(b["s"])}, {b["term"]} months.{sv}' if b else (f' {no_pick(u)} <a href="{alerts_url(u)}">Get a free alert</a> when {"it is posted" if ended(u) else "that changes"}.' if d else ''))
                      + f'</p><p><a href="{u["slug"]}.html">All {E(u["label"])} offers</a> · <a href="{tool}?u={E(u["name"])}">Check my rate</a></p></div>')
            lines.append(u)
        split = len(us) > 1 and any(not all(u['name'] in ZIPS[z].get(k, []) for u in us) for z in zs)
        multi = '' if len(us) < 2 else (' Which one serves you depends on your street, so check your ZIP.' if split else
                                         f' Which one serves you depends on your street, and every {E(c["name"])} ZIP code has both, so check your {"electric" if cat == "electric" else "gas"} bill.')
        ln = [E(u['label']) for u in us]
        lead = f'{E(c["name"])} homes are served by {", ".join(ln[:-1]) + " and " + ln[-1] if len(ln) > 1 else ln[0]}.{multi}'
        mu = (AGG_TOWNS.get(c['name']) or {}).get('muni_' + cat)
        if mu and mu.get('first'):
            # City-run utility first: its customers can't shop, so the offers below are for the others only.
            who = ', '.join(ln[:-1]) + ' or ' + ln[-1] if len(ln) > 1 else ln[0]
            both = ', '.join(ln[:-1]) + ' and ' + ln[-1] if len(ln) > 1 else ln[0]
            # Only ZIP data shows the utility here, and the ZIPs cross the city line, so say no more than that.
            lead = (f'{E(c["name"])} runs its own {"electric" if cat == "electric" else "gas"} utility. {both} '
                    f'{"serve" if len(ln) > 1 else "serves"} homes in some of the same ZIP codes. Check the name at the top of your bill. '
                    f'The offers and savings below are only for homes billed by {who}.')
        elif mu:
            names = [E(u['label']) for u in us] + [f'the city-owned {E(mu["name"])}']
            lead = (f'{E(c["name"])} has {["one", "two", "three", "four"][len(names) - 1]} electric companies: {", ".join(names[:-1])} and {names[-1]}. '
                    'Check the name at the top of your bill.')
        if mu:
            txt = E(mu['text']) if mu.get('text') else (
                f'If your bill comes from {E(mu["name"])}, you can\'t choose a supplier, '
                'so the offers and standard prices on this page don\'t apply to you. You also can\'t join the city\'s group electric program. '
                f'Your rates are set by the city. {E(c["name"])} residents can ask to switch to {E(mu["name"])}; the utility reviews each request.')
            lk = mu.get('links') or [['Rates', mu['rates']], ['Ask to switch', mu['switch']]]
            box = (f'<div class="box"><h3>{E(mu["name"])} (city-owned)</h3><p>{txt}</p>'
                   f'<p>{" · ".join(f"<a href=\"{E(u)}\">{E(t)}</a>" for t, u in lk)}</p></div>')
            cards = box + cards if mu.get('first') else cards + box
        more = ('<a href="price-changes.html">When the standard price changes next</a>'
                + (' · <a href="gas-price-history.html">Ohio gas prices since 2020</a>' if cat == 'gas' else ''))
        body += f'<h2 id="{"electric" if word.startswith("Elec") else "gas"}">{word} in {E(c["name"])}</h2><p class="note">{lead}</p><div class="boxes">{cards}</div><p class="note small">{more}</p>'
    zl = ', '.join(zs)
    zipn = f'<p class="note small">ZIP codes counted for {E(c["name"])}: {zl}. From the Census 2020 ZIP-to-city file; some cross the city line.</p>'
    figs = city_figures(c, zipn)
    isps = isp_city(zs)
    if isps:
        tr = ''
        for n, k, down, cov in isps[:10]:
            pf = price_from(n, k)
            down = max(down, pf[2]) if pf else down
            sp = f'{down:,} Mbps ({down/1000:g} Gig)' if down >= 1000 else f'{down} Mbps'
            tr += f'<tr><td><b>{E(n)}</b></td><td>{E(k)}</td><td class="n">{sp}</td><td class="n">{cov*100:.0f}%</td><td class="n">{("$" + format(pf[0], "g") + f" for {pf[2]:,} Mbps" + (f' <span class="tz">{pf[1]}</span>' if pf[1] else '')) if pf else "–"}</td></tr>'
        fiber = [n for n, k, _, cov in isps if k == 'Fiber' and cov >= .1]
        body += (f'<h2 id="internet">Internet providers in {E(c["name"])}</h2><p class="note">'
                 + (f'Fiber reaches a good share of homes here from {", ".join(E(x) for x in fiber[:3])}. ' if fiber else '')
                 + 'Satellite is available everywhere and left out below. Coverage is the share of homes in the city\'s ZIP codes the FCC says each provider serves. Prices are the lowest advertised starting price; "1st-year price" means it goes up after the first year.</p>'
                 f'<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr><th>Provider</th><th>Type</th><th class="n">Up to</th><th class="n">Homes covered</th><th class="n">Starting price /mo</th></tr></thead><tbody>{tr}</tbody></table></div>'
                 f'<p class="cta"><a class="btn" href="../internet.html?zip={max(zs, key=lambda z: (ISP["zips"].get(z) or {}).get("homes", 0))}">See internet plans by ZIP</a></p>')
    if not figs:
        body += zipn
    body += town_block(c['name'])
    body += city_contacts(c) + figs
    ue = [u for u in lines if u['cat'] == 'electric']
    ug = [u for u in lines if u['cat'] == 'gas']
    if ue:
        near = [o for o in cities_for(ue[0]) if o is not c]
        if near:
            body += (f'<h2>Other cities served by {E(ue[0]["label"])}</h2><p class="chips">'
                     + ''.join(f'<a href="{slug(o["name"])}.html">{E(o["name"])}</a>' for o in near) + '</p>')
    body += '<p><a href="./">All Ohio cities and utilities</a></p>'
    n = E(c['name'])
    faq = []
    mu = (AGG_TOWNS.get(c['name']) or {}).get('muni_electric')
    mg = (AGG_TOWNS.get(c['name']) or {}).get('muni_gas')
    if ue and mu:
        faq.append((f"Which electric company serves {c['name']}, Ohio?",
                    (f"The City of {n} runs its own electric utility. {' and '.join(E(u['label']) for u in ue)} "
                     f"{'serve' if len(ue) > 1 else 'serves'} homes in some of the same ZIP codes. " if mu.get('first') else
                     f"{' and '.join(E(u['label']) for u in ue)} and the city-owned {E(mu['name'])} deliver electricity in {n}. ") +
                    f"{' and '.join(E(u['label']) for u in ue)} customers can buy the supply part from any certified supplier, or stay on the standard price; "
                    'their utility still delivers the power, reads the meter and handles outages. '
                    f"{E(mu['name'])} customers can't choose a supplier."))
        faq.append((f"Can {mu['name']} customers choose a supplier?",
                    "No. Ohio's energy choice program does not cover customers of city-owned power systems. "
                    f'Source: <a href="https://energychoice.ohio.gov/Pages/FAQs.aspx">PUCO Energy Choice Ohio</a>.'))
    elif ue:
        faq.append((f"Which electric company serves {c['name']}, Ohio?",
                    f"{' and '.join(E(u['label']) for u in ue)} {'deliver' if len(ue) > 1 else 'delivers'} electricity in {n}. Ohio lets you buy the supply part from any certified supplier, "
                    'or stay on the standard price. Your utility still delivers your power, reads your meter and handles outages.'))
    if ue:
        faq.append((f"What is the electric Price to Compare in {c['name']}?",
                    ' '.join(f"{E(u['label'])}: {price(u['def'], u)}.{std_until(u)}" for u in ue if u.get('def')) or 'Not posted today.'))
        faq.append((f"Are there offers below the standard price in {c['name']}?",
                    ' '.join((f"For {E(u['label'])} customers, {beat_text(u)}" if mu else f"{E(u['label'])}: {beat_text(u)}") + save_line(u) for u in ue) + ' ' + VERIFY))
    if ug:
        faq.append((f"Who supplies natural gas in {c['name']}?",
                    ((f"The City of {n} runs its own gas utility. {' and '.join(E(u['label']) for u in ug)} "
                      f"{'serve' if len(ug) > 1 else 'serves'} homes in some of the same ZIP codes. " if mg.get('first') else
                      f"The city-owned {E(mg['name'])} and {' and '.join(E(u['label']) for u in ug)} deliver natural gas in {n}. ") +
                     f"{E(mg['name'])} customers can't choose a supplier. " if mg else
                     f"{' and '.join(E(u['label']) for u in ug)} {'deliver' if len(ug) > 1 else 'delivers'} natural gas in {n}. ")
                    + ' '.join(f"{E(u['label'])} standard price: {price(u['def'], u)}.{std_until(u)}" for u in ug if u.get('def'))))
    if isps:
        wired = [x for x in isps if x[1] in ('Fiber', 'Cable') and x[3] >= .1]
        faq.append((f"What home internet is available in {c['name']}?",
                    f"{len(isps)} providers serve at least some homes in {n}'s ZIP codes, besides satellite"
                    + (f", including {', '.join(E(x[0]) + ' ' + x[1].lower() for x in wired[:3])}" if wired else '')
                    + '. What you can get depends on your street address. <a href="../internet.html">Check plans by ZIP</a>.'))
    title = f"{c['name']}, Ohio Electric, Gas & Internet Rates: Compare Offers | Ratebird"
    desc = (f"Compare electricity, natural gas and internet in {c['name']}, Ohio. "
            + (f"{ue[0]['label']} standard price {price(ue[0]['def'], ue[0])}, " if ue and ue[0].get('def') else '')
            + f"every supplier offer from PUCO, updated {DAY}.")
    h1 = f'{E(c["name"])}, Ohio electricity, gas and internet rates'
    sub = f'Who serves {E(c["name"])}, the standard prices, and the lowest fixed offers today. Updated {DAY}.'
    # Jump links to each section that is on the page (search lead UX pass, 2027-01-02): phone numbers start several screens down.
    jl = [(i, t) for i, t in (('electric', 'Electric'), ('gas', 'Gas'), ('internet', 'Internet'), ('aggregation', 'Town program'), ('contacts', 'Who to call'))
          if f'id="{i}"' in body]
    if jl:
        body = '<nav class="jump" aria-label="On this page">' + ''.join(f'<a href="#{i}">{t}</a>' for i, t in jl) + '</nav>' + body
    return page(f"ohio/{slug(c['name'])}.html", title, desc, h1, sub, body, crumbs=[('Ohio rates', './'), (c['name'], None)], faq=faq)


def hub():
    rows = ''
    for u in DATA['utilities']:
        b = best(u)
        d = u.get('def')
        rows += (f'<tr><td><a href="{u["slug"]}.html"><b>{E(u["label"])}</b></a><span class="sm">{"Electric" if u["cat"]=="electric" else "Gas"}</span></td>'
                 f'<td class="n">{price(d, u) if d else "–"}</td><td class="n">{"New price not posted yet" if ended(u) else price(b["p"], u) if b else ("None below standard" if d else "–")}</td><td class="n">{len(u["offers"])}</td></tr>')
    body = (f'<p class="cta"><a class="btn" href="price-changes.html">When does my price change next?</a> <a class="btn" href="aggregation.html">Is my town buying my electricity?</a> <a class="btn" href="gas-price-history.html">Ohio gas prices since 2020</a> <a class="btn" href="../questions.html">Utility bill questions, answered</a> <a class="btn" href="rate-increases.html">Are rates going up in 2027?</a> <a class="btn" href="why-is-my-bill-so-high.html">Why is my bill so high?</a></p>'
            f'<h2>By utility</h2><div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr><th>Utility</th><th class="n">Standard price</th><th class="n">Best fixed offer below standard</th><th class="n">Offers</th></tr></thead><tbody>{rows}</tbody></table></div>'
            '<h2>By city</h2><p class="chips">' + ''.join(f'<a href="{slug(c["name"])}.html">{E(c["name"])}</a>' for c in CITIES) + '</p>')
    return page('ohio/index.html', 'Ohio Electric, Gas & Internet Rates by City and Utility | Ratebird',
                f'Standard prices and the lowest fixed electric and gas offers for every Ohio utility that lets you shop, plus internet providers for {len(CITIES)} Ohio cities. Updated {DAY}.',
                'Ohio rates by city and utility', f'Every Ohio utility that lets you shop, and the {len(CITIES)} largest cities. Updated {DAY}.', body,
                crumbs=[('Ohio rates', None)])


# ---------- Town aggregation (hand-kept scripts/aggregation.json; Ken 2026-12-21 approved the lookup) ----------
AGG = load('scripts/aggregation.json')
AGG_TOWNS = {t['town']: t for t in AGG['towns']}


def _vs_std(val, uname, gas=False):
    """Plain comparison against today's standard price. Never calls a price good or bad.
    val is cents/kWh for electric, $/ccf for gas."""
    u = UBY.get(uname)
    d = u and u.get('def')
    if not d:
        return ''
    diff = (val if gas else val / 100) - d
    if abs(diff) < 0.00005:
        return f"the same as {E(u['label'])}'s standard price today"
    word = 'below' if diff < 0 else 'above'
    amt = f"${abs(diff):.3f}/ccf" if gas else f"{abs(diff) * 100:.2f}¢"
    return f"{amt} {word} {E(u['label'])}'s standard price today ({price(d, u)})"


def _nopec_lines(town=None, utility=None):
    out = []
    for p in AGG['councils']['NOPEC']['electric']:
        if p.get('towns_only') and town not in p['towns_only']:
            continue
        for un, c in p['prices'].items():
            if utility and un != utility:
                continue
            u = UBY.get(un)
            t = f", {E(p['term'])}" if p.get('term') else ''
            out.append(f"<li><b>{E(p['plan'])}</b> ({E(u['label'] if u else un)}): {c:.3f}¢/kWh, {p['type']}{t}. That is {_vs_std(c, un)}.</li>")
    return out


def _gas_line(t):
    g = t.get('gas')
    if not g:
        return ''
    if g.get('nopec'):
        here = town_gas_utils(t['town']) or [g['utility']]
        out = ''
        for n in AGG['councils']['NOPEC']['gas']:
            if n['utility'] not in here:
                continue
            src = f' Source: <a href="{E(n["url"])}">NOPEC gas prices</a>.' if n.get('url') else ''
            out += (f"<p>Gas: {E(t['town'])} is also in NOPEC's gas program for {E(UBY[n['utility']]['label'])} customers, "
                    f"${n['price']:.3f}/ccf ({E(n['term'])}). That is {_vs_std(n['price'], n['utility'], True)}.{src}</p>")
        return out
    pr = f"{g['price']:.4f}".rstrip('0') if round(g['price'], 3) != g['price'] else f"{g['price']:.3f}"
    u = UBY.get(g['utility'])
    src = ''.join(f' <a href="{E(g[k])}">Source</a>.' for k in ('source', 'source2') if g.get(k))
    return (f"<p>Gas: {E(g['program'])}, ${pr}/ccf ({E(g['term'])}){' for ' + E(u['label']) + ' customers' if u else ''}. "
            f"That is {_vs_std(g['price'], g['utility'], True)}.{' ' + E(g['note']) if g.get('note') else ''}{src}</p>")


def town_gas_utils(name):
    """Gas utilities serving at least 10% of a city's ZIP codes (same rule as the city page)."""
    c = next((c for c in CITIES if c['name'] == name), None)
    zs = [z for z in (c or {}).get('zips', []) if z in ZIPS]
    if not zs:
        return []
    cnt = collections.Counter(n for z in zs for n in ZIPS[z].get('g', []))
    return [n for n, v in cnt.items() if v / len(zs) >= .1]


def _src(t):
    return f' Source: <a href="{E(t["source"])}">{E(t["program"] or "program")} page</a>, checked {nice(t["checked"])}.' if t.get('source') else f' Checked {nice(t["checked"])}.'


def town_status(t):
    """One paragraph (HTML) describing a town's program. Used on city pages."""
    name = E(t['town'])
    st = t['status']
    note = f" {E(t['note'])}" if t.get('note') else ''
    if st == 'municipal':
        g = ' and gas' if t.get('gas_municipal') else ''
        return (f"<p><b>{name} runs its own electric{g} utility.</b> If your bill comes from the City of {name}, "
                f"you can't choose a supplier, and the offers and standard prices on this page don't apply to you. "
                f"Homes in the area served by {E(UBY[t['utility']]['label'])} can shop as usual.{_src(t)}</p>")
    if st == 'none':
        return f'<p>We found no town program for {name} when we last checked ({nice(t["checked"])}).</p>'
    if st == 'paused':
        return f"<p><b>Paused.</b> {name}'s town electric program is paused.{note}{_src(t)}</p>"
    if st == 'ended':
        return f"<p><b>Ended.</b> {name}'s town electric program has ended.{note}{_src(t)}</p>"
    if st == 'unconfirmed':
        return (f"<p>{name} has had a town program ({E(t['program'])}), but we can't confirm its current price or term.{note} "
                f"Check the supplier name and price on your bill.{_src(t)}</p>")
    if t['program'] == 'NOPEC' and not t.get('cents'):
        return (f"<p>Yes. {name} is a NOPEC member town.{note} NOPEC prices for {E(UBY[t['utility']]['label'])} customers:</p>"
                f"<ul>{''.join(_nopec_lines(t['town'], t['utility']))}</ul>"
                f"<p class=\"note small\">Source: <a href=\"{AGG['councils']['NOPEC']['url']}\">NOPEC prices</a>, checked {nice(t['checked'])}.</p>")
    if not t.get('cents'):
        return f"<p>Yes. {name} has a {E(t['program'])} program.{note}{_src(t)}</p>"
    lead = '<b>Ending soon.</b>' if st == 'ending' else 'Yes.'
    return (f"<p>{lead} {name} has a {E(t['program'])} program: {t['cents']:g}¢/kWh, {E(t['type'])}, {E(t['term'])}. "
            f"That is {_vs_std(t['cents'], t['utility'])}.{note}{_src(t)}</p>")


def town_block(name):
    """Short section for a city page."""
    t = AGG_TOWNS.get(name)
    h = f'<h2 id="aggregation">Does {E(name)} have a group electric program?</h2>'
    how = ('<p class="note">To see if you are in one, look at the supplier name in the electric supply section of your bill. '
           'If it names your city, NOPEC, SOPEC or a supplier you never picked, you are probably in your town\'s program. '
           'You can leave a town program and choose any offer; programs usually have no fee to leave, but check the letter your town sent.</p>')
    more = '<p><a href="aggregation.html">All town programs we have checked</a></p>'
    if not t:
        return (h + f'<p>We have not checked {E(name)} yet. Many Ohio towns have a program, and residents are signed up '
                'automatically unless they picked their own supplier.</p>' + how + more)
    if t.get('program') == 'NOPEC':
        more = '<p><a href="nopec.html">Is NOPEC cheaper? NOPEC vs your utility</a> · <a href="aggregation.html">All town programs we have checked</a></p>'
    return h + town_status(t) + _gas_line(t) + ('' if t['status'] in ('municipal', 'paused', 'ended') else how) + more


# ---------- ohio/nopec.html (search lead spec, 2027-01-01) ----------
# NOPEC's four options next to today's standard price and the lowest fixed supplier offer. Plain comparison:
# no price is called good or bad. NOPEC prices are hand-kept in aggregation.json (no auto-fetching nopec.org).
NOPEC_FAQ = [
    ('How do I opt out of NOPEC?',
     'Return the opt-out form in your enrollment letter, or call NOPEC at <a href="tel:+18556673201">855-667-3201</a>. '
     'NOPEC says there is no fee to opt out. If you opt out and stay on your utility\'s standard price, you need to opt out again '
     'every 2 years for gas and every 3 years for electric. For electric, you can also ask PUCO to put you on its "Do Not Aggregate" list; '
     'for gas, call NOPEC. <a href="{optout}">Source: NOPEC opt-out questions</a>.'),
    ('Was I signed up for NOPEC automatically?',
     'If your town is a NOPEC member and you never picked your own supplier, you were probably put in NOPEC\'s standard program automatically (NOPEC lists some exceptions). '
     'Your bill names the supplier in the supply section. <a href="aggregation.html">See which towns we have checked</a>.'),
    ('Does NOPEC charge a fee to leave?',
     'NOPEC lists no early termination fee on its standard, monthly variable, 12-month and 24-month options. '
     'A supplier you pick on your own may have one, so check before you switch.'),
]


def _std_cell(u):
    if not u.get('def'):
        return 'Not posted'
    nxt, per, st = change_info(u)
    end = f'{(nxt - _dt.timedelta(days=1)):%b %-d, %Y}' if nxt else ''
    return price(u['def'], u) + (f'<span class="sm">through {end}</span>' if st == 'posted' and nxt else
                                 f'<span class="sm">ended {end}, new price not posted yet</span>' if st == 'late' and nxt else '')


def _nopec_answer(u, vals, gas):
    """One short line per utility (search lead): the verdict in bold, linking to that utility's row. Details stay in the table."""
    d = u.get('def')
    lab = E(u['label'])
    if not d:
        return f'<li><a href="#n-{u["slug"]}">{lab}</a>: no standard price posted today to compare.</li>'
    nxt, per, st = change_info(u)
    late = st == 'late' and nxt
    v = [x if gas else x / 100 for x in vals]
    below = [c for c, x in zip(NOPEC_CMP['cols'], v) if x < d - 1e-9]
    if not below:
        verdict = 'none of the four is lower'
    elif len(below) == 4:
        verdict = 'all four are lower'
    else:
        verdict = f'{len(below)} of 4 {"is" if len(below) == 1 else "are"} lower ({", ".join(b.lower() for b in below)})'
    ref = 'than the last posted standard price, which ended ' + f'{(nxt - _dt.timedelta(days=1)):%b %-d}' if late else 'than the standard price today'
    return f'<li><a href="#n-{u["slug"]}">{lab}</a>: <b>{verdict}</b> {ref} ({price(d, u)}).</li>'


NOPEC_CMP = AGG['councils']['NOPEC']['compare']


def nopec_page():
    c = NOPEC_CMP
    tbl = '<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr>'
    heads = ''.join(f'<th class="n">NOPEC {E(x.lower())}</th>' for x in c['cols'])

    def rows(group, gas):
        out, ans = '', ''
        for un, vals in c[group].items():
            u = UBY.get(un)
            if not u:
                continue
            lo = lowest(u)
            cells = [_std_cell(u)] + [price(x if gas else x / 100, u) for x in vals] + [
                f"{price(lo['p'], u)}<span class=\"sm\">{E(lo['s'])}, {lo['term']} months</span>" if lo else 'None below the standard price']
            out += (f'<tr id="n-{u["slug"]}"><td><b><a href="{u["slug"]}.html">{E(u["label"])}</a></b></td>'
                    + ''.join(f'<td class="n">{x}</td>' for x in cells) + '</tr>')
            ans += _nopec_answer(u, vals, gas)
        return out, ans

    erows, eans = rows('electric', False)
    grows, gans = rows('gas', True)
    cols = f'<th>Utility</th><th class="n">Utility standard price today</th>{heads}<th class="n">Lowest fixed supplier offer, 6+ months</th></tr></thead><tbody>'
    optout = c['src_optout']
    body = f'''<h2>The short answer</h2>
<p>How many of NOPEC's four options cost less than your utility's standard price, from today's prices:</p>
<ul>{eans}{gans}</ul>
<p class="note">NOPEC's monthly variable option is set 6% below the electric Price to Compare, or $0.002/ccf below the gas standard price, so it moves when those do. NOPEC says enrollment in it is limited. Members join the standard program automatically.</p>
<h2 id="electric">NOPEC electric prices vs your utility</h2>
<p class="note small swipe">Swipe the tables to see all four NOPEC options.</p>
{tbl}{cols}{erows}</tbody></table></div>
<h2 id="gas">NOPEC gas prices vs your utility</h2>
{tbl}{cols}{grows}</tbody></table></div>
<p class="note small">Utility standard prices and supplier offers are today's, from PUCO's Apples to Apples charts, and change on their own schedule. NOPEC prices checked {nice(c['checked'])}. NOPEC's standard program is variable. Check the term and any fee before you switch.</p>
<h2 id="opt-out">How to opt out of NOPEC</h2>
<p>Return the opt-out form in your enrollment letter, or call NOPEC at <a href="tel:+18556673201">855-667-3201</a>. NOPEC says there is no fee. After you leave, you can pick another supplier or stay on your utility's standard price. If you stay with the utility, you need to opt out again every 2 years for gas and every 3 years for electric.</p>
<p class="cta"><a class="btn" href="../">Compare electric offers</a> <a class="btn" href="../gas.html">Compare gas offers</a> <a class="btn" href="aggregation.html">Other town programs</a></p>
<p class="note small">Sources: <a href="{c['src_electric']}">NOPEC electric prices</a>, <a href="{c['src_gas']}">NOPEC gas prices</a>, <a href="{optout}">NOPEC opt-out questions</a>.</p>'''
    faq = [(q, a.replace('{optout}', optout)) for q, a in NOPEC_FAQ]
    return page('ohio/nopec.html', 'Is NOPEC Cheaper? NOPEC Rates vs Ohio Edison and The Illuminating Company | Ratebird',
                "NOPEC's standard, monthly, 12-month and 24-month prices next to today's standard price from Ohio Edison, "
                'The Illuminating Company, Ohio Power (AEP Ohio), Columbia Gas and Enbridge, plus how to opt out.',
                'Is NOPEC cheaper than your utility?',
                f"NOPEC's four electric and gas options next to your utility's standard price and the lowest fixed supplier offer. Updated {DAY}.",
                body, crumbs=[('Ohio rates', './'), ('Town programs', 'aggregation.html'), ('NOPEC', None)], faq=faq)


def aggregation_page():
    rows = ''
    for t in sorted(AGG['towns'], key=lambda x: x['town']):
        u = UBY.get(t['utility'])
        st = t['status']
        if st == 'municipal':
            pr = 'City-owned utility: no supplier choice'
        elif st == 'none':
            pr = 'No program found'
        elif st == 'paused':
            pr = 'Paused: back on the standard price'
        elif st == 'ended':
            pr = 'Ended: back on the standard price'
        elif st == 'unconfirmed':
            pr = 'Not confirmed: check your bill'
        elif t.get('cents'):
            pr = f"{t['cents']:g}¢/kWh<span class=\"sm\">{E(t['term'])}{' (ending)' if st == 'ending' else ''}</span>"
        elif t['program'] == 'NOPEC':
            pr = 'NOPEC prices below'
        else:
            pr = 'Price not confirmed: check your bill'
        cp = f'<a href="{slug(t["town"])}.html#aggregation">{E(t["town"])}</a>' if any(c['name'] == t['town'] for c in CITIES) else E(t['town'])
        rows += f'<tr data-town="{E(t["town"].lower())}"><td><b>{cp}</b></td><td>{E(t["program"] or "–")}<span class="sm">{E(u["label"] if u else t["utility"])}</span></td><td>{pr}</td></tr>'
    n = AGG['councils']['NOPEC']
    # Search box first (search lead UX pass, 2027-01-02): people come here to look up their town.
    body = ('<label for="aggq"><b>Find your town</b></label><br>'
            '<input id="aggq" type="search" autocomplete="off" placeholder="e.g. Lakewood" style="font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;max-width:260px">'
            '<p id="aggnone" class="note" hidden>We have not checked that town yet. Look at the supplier name on your bill, or search your town\'s website for "electric aggregation". '
            f'Towns in Northeast Ohio are often in NOPEC: see the <a href="{n["members_url"]}">NOPEC member map</a>.</p>'
            '<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t ag" id="aggt"><thead><tr><th>Town</th><th>Program and utility</th><th>Price</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>'
            '<h2>What is a town program?</h2><p>Many Ohio cities and townships buy electricity (and sometimes gas) for all their residents as a group. It is called '
            '<b>aggregation</b>. If your town has a program, you were probably signed up automatically unless you had already picked a supplier, '
            'and you can leave it to take any other offer.</p>'
            '<p class="note">The quickest check is your bill: the electric supply section names your supplier. If it names your city, NOPEC, '
            'SOPEC or a company you never picked, you are probably in a town program.</p>'
            f'<h2>NOPEC prices</h2><p>{E(n["full"])}. {E(n["note"])}</p><ul>{"".join(_nopec_lines())}</ul>'
            '<p><a class="btn" href="nopec.html">Is NOPEC cheaper? All four NOPEC options vs your utility, and how to opt out</a></p>'
            + ''.join(f'<p>NOPEC gas ({E(UBY[g["utility"]]["label"])}): ${g["price"]:.3f}/ccf, {E(g["term"])}. That is {_vs_std(g["price"], g["utility"], True)}. <a href="{E(g["url"])}">Source</a>.</p>' for g in n["gas"]) +
            '<p class="note small">Green Community Choice is offered only in Cleveland Heights, Lakewood, Olmsted Township, Richmond Heights and South Euclid.</p>'
            f'<p class="note small">Sources: <a href="{n["url"]}">NOPEC prices</a>, <a href="{AGG["councils"]["Dynegy"]["url"]}">Dynegy\'s Ohio town list</a> and the program pages linked on each city page. Checked {nice(AGG["checked"])}. '
            'Standard prices are today\'s from PUCO and change on their own schedule; see <a href="price-changes.html">when prices change</a>. '
            'A town price is one more offer to compare. Compare it with your own rate on the <a href="../">Electric</a> tab.</p>'
            '<script>(()=>{const q=document.getElementById("aggq"),rs=[...document.querySelectorAll("#aggt tbody tr")],no=document.getElementById("aggnone");'
            'q.addEventListener("input",()=>{const v=q.value.trim().toLowerCase();let n=0;rs.forEach(r=>{const m=!v||r.dataset.town.includes(v);r.hidden=!m;n+=m});no.hidden=!v||n>0})})()</script>')
    return page('ohio/aggregation.html', 'Ohio Town Electric Aggregation Programs: NOPEC, SOPEC and City Prices | Ratebird',
                'Is your Ohio town in an electric aggregation program? NOPEC, SOPEC and city program prices compared with today\'s standard price.',
                'Is your town buying your electricity?', f'Ohio town aggregation programs we have checked, compared with today\'s standard prices. Checked {nice(AGG["checked"])}.',
                body, crumbs=[('Ohio rates', './'), ('Town programs', None)])



# ---------- "Why is my bill so high?" guide (search lead spec C, 2027-01-01) ----------
WRO_END = _dt.date(2027, 4, 16)  # PUCO Special Reconnect Order, 2026-27 heating season


def high_bill_page():
    occ_w = 'https://occ.ohio.gov/factsheet/watts-driving-your-electric-bill'
    occ_g = 'https://www.occ.ohio.gov/factsheet/natural-gas-bill-made-easy'
    col = 'https://columbiagasohio.com/help/help-center/understanding-your-bill'
    eia = 'https://www.eia.gov/electricity/sales_revenue_price/pdf/table_5A.pdf'
    wro = 'https://content.govdelivery.com/accounts/OHPUC/bulletins/42d4610'
    use = [('Electric furnace', '1,500 to 3,000 or more'), ('Heat pump with electric heat strips', '800 to 1,500'),
           ('Electric water heater', '400 to 500'), ('Space heater', '180 to 300')]
    tr = ''.join(f'<tr><td>{a}</td><td class="n">{b}</td></tr>' for a, b in use)
    body = f'''<p>A higher bill usually comes from one of three things: you used more, you pay a higher price for the supply, or the bill used an estimated meter reading. Check them in this order.</p>
<nav class="jump" aria-label="On this page"><a href="#used-more">Used more?</a><a href="#price">Higher price?</a><a href="#estimated">Estimated reading?</a></nav>
<h2 id="used-more">1. Did you use more?</h2>
<p>Compare this bill's usage (kWh for electricity, ccf or Mcf for gas) with the same month last year. Most bills show a 12-month usage chart. Columbia Gas lists the usual reasons a bill goes up: colder weather, more days in the billing period, a past-due balance carried over, more people at home, and appliances that aren't working well. <a href="{col}">Source: Columbia Gas</a>.</p>
<p>Ohio's consumer advocate estimates how much electricity some of the biggest users in a home take each month:</p>
<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr><th>Appliance</th><th class="n">kWh a month</th></tr></thead><tbody>{tr}</tbody></table></div>
<p class="note small">Source: <a href="{occ_w}">Ohio Consumers' Counsel, "Watts driving your electric bill"</a>. Estimates; your home can differ.</p>
<h2 id="price">2. What price are you paying for the supply?</h2>
<p>The supply price is the only part of the bill you can shop for. <a href="../bill.html">Find your supply rate on your bill</a>, then compare it with every offer for your utility: <a href="../">electric</a> or <a href="../gas.html">gas</a>. If you haven't picked a supplier and aren't in a town program, you pay your utility's standard price, which changes on its own schedule: see <a href="price-changes.html">when prices change</a>. If your town buys power for residents, <a href="aggregation.html">see the town programs</a>.</p>
<h2 id="estimated">3. Was the meter read, or estimated?</h2>
<p>Utilities sometimes estimate a reading, then correct it at the next actual reading, so a low bill can be followed by a high one. Ohio gas utilities must read your meter at least once every 12 months. <a href="{occ_g}">Source: Ohio Consumers' Counsel</a>.</p>
<h2>Delivery charges</h2>
<p>Delivery charges pay the utility to bring power or gas to your home. Your utility sets them, not the supplier, so they can't be shopped. They change on their own schedule.</p>
<h2>What is the average electric bill in Ohio?</h2>
<p>In 2024, the average Ohio home used 846 kWh of electricity a month and paid $135.16 a month, about 15.99¢ per kWh counting supply and delivery together. <a href="{eia}">Source: U.S. Energy Information Administration, 2024</a>.</p>'''
    if TODAY <= WRO_END:
        body += f'''
<h2>Help paying a winter bill</h2>
<p>If your electric or gas service is off, or you have a shutoff notice, call your utility and ask to use PUCO's Special Reconnect Order. From October 12, 2026 to April 16, 2027, it lets you keep or restore service by paying no more than $175, plus a reconnection charge of up to $36. Any reconnection charge above $36 goes on your next bill. It can be used once per heating season, and there is no income limit. Questions: PUCO at <a href="tel:+18006867826">800-686-7826</a>. <a href="{wro}">Source: PUCO</a>.</p>'''
    return page('ohio/why-is-my-bill-so-high.html', 'Why Is My Electric or Gas Bill So High in Ohio? 3 Things to Check | Ratebird',
                'A high Ohio electric or gas bill usually comes from more usage, a higher supply price or an estimated meter reading. How to check each, plus the average Ohio electric bill.',
                'Why is my electric or gas bill so high?', 'Three things to check on an Ohio bill, in order.',
                body, crumbs=[('Ohio rates', './'), ('Why is my bill so high?', None)])


# ---------- ohio/rate-increases.html (search lead spec, questions-hub-spec.md section 2) ----------
# Delivery rate cases, checked 2027-01-01 by the search lead. Recheck monthly. Say "requested" for pending cases, never "will".
RATE_CASES_CHECKED = 'January 2, 2027'
_FE = [('OCC', 'https://occ.ohio.gov/factsheet/firstenergy-rate-increase-26-0347-el-air'), ('PUCO', 'https://puco.ohio.gov/news/firstenergy-rate-case-hearings-scheduled-2026')]
# (category, name, page, status, when, change, sources). Fact-checked by the search lead 2027-01-02
# (project file ratebird/search/rate-increases-fact-check-2027-01-02.md).
RATE_CASES = [
    ('electric', 'AES Ohio', 'aes-ohio-electricity-rates.html', 'Approved', 'December 16, 2026',
     'At 1,000 kWh a month: +$2.43 in 2027, +$3.12 in 2028 and +$2.05 in 2029.',
     [('PUCO', 'https://puco.ohio.gov/news/aes-ohio-rate-case-new-standard-service-offer-process')]),
    ('electric', 'Ohio Power (AEP Ohio)', 'aep-ohio-electricity-rates.html', 'Approved', 'April 1, 2026',
     'Overall delivery revenue down about $58.7 million a year: base rates rose $11 million, and about $105 million in tax credits goes back to customers over 18 months. '
     'The OCC says higher transmission charges mean most homes still pay more overall.',
     [('PUCO', 'https://puco.ohio.gov/news/aep-rate-case-2026'), ('OCC', 'https://occ.ohio.gov/factsheet/aep-ohio-rate-increase-25-0392-el-air')]),
    ('electric', 'Ohio Edison', 'ohio-edison-electricity-rates.html', 'Pending', 'PUCO hearing March 1, 2027',
     'Requested, at 1,000 kWh a month: +$12.78 by year 3, an average of $4.26 a year. Most of it would come in year 1.', _FE),
    ('electric', 'The Illuminating Company', 'illuminating-company-electricity-rates.html', 'Pending', 'Same case as Ohio Edison',
     'Requested, at 1,000 kWh a month: +$15.45 by year 3, an average of $5.15 a year. Most of it would come in year 1.', _FE),
    ('electric', 'Toledo Edison', 'toledo-edison-electricity-rates.html', 'Pending', 'Same case as Ohio Edison',
     'Requested, at 1,000 kWh a month: +$15.90 by year 3, an average of $5.30 a year. Most of it would come in year 1.', _FE),
    ('electric', 'Duke Energy Ohio (electric)', 'duke-energy-ohio-electricity-rates.html', 'Pending', 'Settlement December 18, 2026; hearing January 20, 2027',
     'Settlement, at 1,000 kWh a month: +$6.16. The first request was +$8.32.',
     [('Duke Energy', 'https://news.duke-energy.com/releases/duke-energy-ohio-reaches-agreement-to-deliver-a-lower-cost-path-to-reliably-power-communities'),
      ('OCC', 'https://occ.ohio.gov/factsheet/duke-energy-electric-rate-increase-26-0132-el-air')]),
    ('gas', 'Columbia Gas of Ohio', 'columbia-gas-of-ohio-rates.html', 'Pending', 'New rates would start January 2028',
     'Columbia says: no more than 7-8% above what an average home would otherwise pay in 2028, then about 4.6% and 3.8% in the next two years.',
     [('Columbia Gas', 'https://www.columbiagasohio.com/our-company/about-us/rate-case')]),
    ('gas', 'Duke Energy Ohio (gas)', 'duke-energy-ohio-gas-rates.html', 'Pending', 'Hearings not announced yet',
     'Requested: more than $24 a month at 10 Mcf a month.',
     [('OCC', 'https://www.occ.ohio.gov/factsheet/duke-energy-natural-gas-rate-increase-26-0635-ga-air')]),
    ('gas', 'Enbridge Gas Ohio', 'enbridge-gas-ohio-rates.html', 'Pending', 'Settlement filed September 2026; OCC opposes it',
     'Requested: +$7.60 a month on a typical bill (8 Mcf). We have not confirmed the settlement amount.',
     [('OCC', 'https://occ.ohio.gov/factsheet/enbridge-gas-ohio-rate-increase-25-1097-ga-air'), ('Enbridge', 'https://www.enbridgegas.com/ohio/rate-case-2025')]),
    ('gas', 'National Fuel (formerly CenterPoint)', 'centerpoint-energy-ohio-rates.html', 'Approved', 'January 7, 2026',
     'Yearly revenue up about $51.3 million (the company asked for about $99 million). PUCO\'s announcement gives no figure for a typical home.',
     [('PUCO', 'https://puco.ohio.gov/news/puco-adopts-settlement-agreement-in-centerpoint-distribution-rate-case')]),
]
# Electric supply prices wait for PUCO's January 2027 Prices to Compare (coordinator 2027-01-02): no unofficial figures.
ELECTRIC_SUPPLY_READY = False


def _prev_std(u):
    """The standard price before today's, from our own daily copy (history.json), or None."""
    rows = HIST.get(u['name']) or []
    cur = u.get('def')
    for r in reversed(rows):
        if r[1] is not None and abs(r[1] - cur) > 1e-6:
            return r[1]
    return None


def rate_page():
    by = {u['name']: u for u in DATA['utilities']}
    util_slugs = {u['slug'] + '.html' for u in DATA['utilities']}
    def supply_rows(cat):
        out = ''
        for u in DATA['utilities']:
            if u['cat'] != cat or not u.get('def'):
                continue
            prev = _prev_std(u)
            nxt, per, st = change_info(u)
            nx = ('Set each month' if st == 'monthly' else f'{nxt:%B %-d, %Y}' if st == 'posted' and nxt else 'New price not posted yet' if st == 'late' else 'Not posted')
            out += (f'<tr><td><a href="{u["slug"]}.html"><b>{E(re.sub(r" [(](electric|gas)[)]$", "", u["label"]))}</b></a></td>'
                    f'<td class="n">{price(u["def"], u)}</td><td class="n">{price(prev, u) if prev else "–"}</td><td class="n">{nx}</td></tr>')
        return out
    head = '<thead><tr><th>Utility</th><th class="n">Standard price today</th><th class="n">Before that</th><th class="n">Next change</th></tr></thead>'
    if ELECTRIC_SUPPLY_READY:
        el = f'<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t">{head}<tbody>{supply_rows("electric")}</tbody></table></div>'
    else:
        el = ('<p class="note"><b>Waiting on PUCO.</b> The January 2027 standard electric prices for Ohio Power, Ohio Edison, The Illuminating Company, '
              'Toledo Edison and Duke Energy Ohio are not posted yet. This table fills in when PUCO posts them. AES Ohio\'s price runs through May 31, 2027.</p>')
    gas = f'<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t">{head}<tbody>{supply_rows("gas")}</tbody></table></div>'
    rows = {'electric': '', 'gas': ''}
    for cat, name, pg, status, when, change, src in RATE_CASES:
        assert pg in util_slugs, pg
        links = ' · '.join('<a href="%s">%s</a>' % (h, E(t)) for t, h in src)
        rows[cat] += (f'<div class="rcase"><h3><a href="{pg}">{E(name)}</a></h3><p class="rst"><b>{status}.</b> {E(when)}</p>'
                      f'<p>{E(change)}</p><p class="small">Source: {links}</p></div>')
    faq = [
        ('Did my utility\'s price go up?',
         'Look up your utility: each utility page shows today\'s standard price, when it changes next and every supplier offer. '
         'Electric: <a href="aep-ohio-electricity-rates.html">Ohio Power</a>, <a href="ohio-edison-electricity-rates.html">Ohio Edison</a>, '
         '<a href="illuminating-company-electricity-rates.html">The Illuminating Company</a>, <a href="toledo-edison-electricity-rates.html">Toledo Edison</a>, '
         '<a href="duke-energy-ohio-electricity-rates.html">Duke Energy Ohio</a>, <a href="aes-ohio-electricity-rates.html">AES Ohio</a>.'),
        ('Can I avoid a delivery increase?',
         'No. Your utility sets the delivery charges, not the supplier, so they are the same whichever supplier you use. The supply price is the part you can shop for.'),
        ('How do I comment on a rate case?',
         'PUCO takes public comments on each case online and at local public hearings. Use the case number from the sources above, for example 26-0347-EL-AIR for FirstEnergy\'s three utilities.'),
    ]
    body = (f'<p>Your bill has two parts that change separately. The <b>supply</b> price is what you pay for the power or gas itself, and you can shop for it. '
            f'<b>Delivery</b> charges pay your utility to bring it to your home. PUCO approves them, mostly in rate cases, and you can\'t shop for them. Electric bills also include transmission charges, which change separately.</p>'
            f'<h2 id="supply">Supply prices: the part you can shop for</h2>'
            f'<h3>Electric</h3>{el}<h3>Natural gas</h3>{gas}'
            f'<p class="note small">Standard prices from PUCO\'s Apples to Apples charts, updated {DAY}. "Before that" is the last different price in our daily copy, which starts December 20, 2026. '
            f'See <a href="price-changes.html">when each price changes</a> and <a href="gas-price-history.html">gas prices since 2020</a>.</p>'
            f'<h2 id="delivery">Delivery rate cases</h2>'
            f'<p>What each utility asked for or was approved for, on the delivery part of the bill. OCC is the Ohio Consumers\' Counsel, the state\'s advocate for residential customers.</p>'
            f'<h3>Electric</h3><div class="rcases">{rows["electric"]}</div><h3>Natural gas</h3><div class="rcases">{rows["gas"]}</div>'
            f'<p class="note small">Checked {RATE_CASES_CHECKED}. Pending amounts are what the utility requested or agreed to in a settlement; PUCO can change them.</p>'
            f'<p class="note small">{E(VERIFY)}</p>')
    return page('ohio/rate-increases.html', 'Ohio Electric and Gas Rate Increases in 2027, by Utility | Ratebird',
                'Which Ohio electric and gas utilities are raising rates in 2027: approved and pending delivery rate cases, and today\'s standard supply prices.',
                'Are Ohio electric and gas rates going up in 2027?', 'Some are. AES Ohio has an approved delivery increase for 2027. FirstEnergy\'s three utilities, Duke Energy Ohio and Enbridge Gas Ohio have asked for increases that PUCO has not decided.',
                body, crumbs=[('Ohio rates', './'), ('Rate increases', None)], faq=faq)


def main():
    OUT.mkdir(exist_ok=True)
    pages = {'index.html': hub(), 'price-changes.html': changes_page(calendar_files()), 'aggregation.html': aggregation_page(),
             'gas-price-history.html': gas_history_page(), 'why-is-my-bill-so-high.html': high_bill_page(), 'nopec.html': nopec_page(), 'rate-increases.html': rate_page()}
    for u in DATA['utilities']:
        pages[u['slug'] + '.html'] = utility_page(u)
    for c in CITIES:
        pages[slug(c['name']) + '.html'] = city_page(c)
    for f in OUT.glob('*.html'):
        if f.name not in pages:
            f.unlink()
    for name, s in pages.items():
        (OUT / name).write_text(site_header.new_tabs(s))
    sm = [BASE, 'gas.html', 'internet.html', 'questions.html', 'bill.html', 'how-we-rank.html', 'ohio/'] + \
         ['ohio/' + n for n in sorted(pages) if n != 'index.html']
    urls = ''.join(f'  <url><loc>{u if u.startswith("http") else BASE + u}</loc><lastmod>{UPDATED}</lastmod></url>\n' for u in sm)
    urls += f'  <url><loc>{BASE}about.html</loc></url>\n  <url><loc>{BASE}privacy.html</loc></url>\n  <url><loc>{BASE}terms.html</loc></url>\n'
    (ROOT / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + '</urlset>\n')
    print(f'wrote {len(pages)} pages')



# ---------- "When does my price change?" page + calendar files ----------

MONTHS = {m: i for i, m in enumerate(['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
                                      'September', 'October', 'November', 'December'], 1)}
CAL = ROOT / 'calendar'


def _date(txt):
    m = re.match(r'([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})', txt.strip())
    return _dt.date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2))) if m and m.group(1) in MONTHS else None


def change_info(u, today=None):
    """When this utility's standard price changes next, from the period PUCO prints with it.

    Electric Prices to Compare carry a period ("October 1, 2026 through December 31, 2026") in defText;
    gas prices carry one in defPeriod (refresh.py). The new price starts the day after it ends. With no
    period, gas falls back to "about the 1st of next month" since gas prices are set monthly. Returns (next date, period text, 'posted' | 'monthly' | 'late' | None)."""
    today = today or TODAY
    t = re.sub(r'\s+', ' ', u.get('defText', ''))
    m = (re.match(r'([A-Z][a-z]+ \d{1,2}, ?\d{4}) through ([A-Z][a-z]+ \d{1,2}, ?\d{4})', u.get('defPeriod') or '')
         or re.search(r'period(?: of)? ([A-Z][a-z]+ \d{1,2}, ?\d{4}) (?:through|to|-) ([A-Z][a-z]+ \d{1,2}, ?\d{4})', t))
    if m:
        a, b = _date(m.group(1)), _date(m.group(2))
        if b:
            nxt = b + _dt.timedelta(days=1)
            per = f'{a:%b %-d, %Y} to {b:%b %-d, %Y}' if a else f'until {b:%b %-d, %Y}'
            return nxt, per, ('late' if nxt <= today else 'posted')
    if u['cat'] == 'gas' or 'monthly' in t.lower():
        nxt = (today.replace(day=1) + _dt.timedelta(days=32)).replace(day=1)
        return nxt, 'Set each month', 'monthly'
    return None, 'Not posted', None


GAS_MAIN = {'Cleveland': 'Enbridge Gas Ohio (formerly Dominion)', 'Akron': 'Enbridge Gas Ohio (formerly Dominion)'}


def shared_gas(c, u):
    """True when another gas company also serves a good share of the city's ZIP codes."""
    if GAS_MAIN.get(c['name']) == u['name']:
        return False
    zs = [z for z in c['zips'] if z in ZIPS]
    others = collections.Counter(n for z in zs for n in ZIPS[z].get('g', []) if n != u['name'])
    return bool(zs) and any(v / len(zs) >= .3 for v in others.values())


def price_table(cat, up=''):
    """Static price table for the top of index.html (electric) and gas.html (gas), written at build time so the
    prices and utility links are in the page itself, not only after a ZIP is typed (search lead 2027-01-01)."""
    us = [u for u in DATA['utilities'] if u['cat'] == cat]
    word = 'electric' if cat == 'electric' else 'natural gas'
    rows = ''
    for u in us:
        d, b = u.get('def'), lowest(u)
        nxt, per, st = change_info(u)
        end = f'{(nxt - _dt.timedelta(days=1)):%b %-d, %Y}' if nxt else ''
        until = (f'<span class="sm">through {end}</span>' if st == 'posted' and nxt else
                 f'<span class="sm">ended {end}, new price not posted yet</span>' if st == 'late' and nxt else '')
        pl = '<span class="pl">Lowest fixed </span>'
        low = (pl + price(b['p'], u) + f'<span class="pl">, {b["term"]} months</span>' + f'<span class="sm">{E(b["s"])}, {b["term"]} months</span>') if b else (
            ('<span class="pl">New price not posted yet</span><span class="wl">Waiting on new price</span>' if ended(u) else
             '<span class="pl">Nothing fixed beats it today</span><span class="wl">None below standard</span>') if d else '–')
        if ended(u):  # phone cards hide the .sm date, so say it in the card's own line (search lead 2027-01-02)
            low = f'<span class="pl">Standard price ended {(nxt - _dt.timedelta(days=1)):%b %-d}. </span>' + low
        pick = f' data-un="{E(u["name"])}"'
        rows += (f'<tr{pick}><td><a href="{up}ohio/{u["slug"]}.html"><b>{E(re.sub(r" [(](electric|gas)[)]$", "", u["label"]))}</b></a></td>'
                 f'<td class="n">{price(d, u) if d else "Not posted"}{until}</td><td class="n">{low}</td><td class="n">{beat_count(u)} of {len(u["offers"])}</td></tr>')
    std = 'Price to Compare' if cat == 'electric' else 'Standard price'
    return (f'<section class="ptab" aria-labelledby="ptabH"><h2 id="ptabH">Ohio {word} prices today</h2>'
            f'<div class="tscroll" tabindex="0" role="region" aria-label="Scrollable table"><table class="t"><thead><tr><th>Utility</th><th class="n">{std}</th>'
            f'<th class="n">Lowest fixed offer, 6+ months</th><th class="n">Offers that beat it</th></tr></thead><tbody>{rows}</tbody></table></div>'
            f'<p class="note small">From PUCO\'s Apples to Apples chart, updated {DAY}. "Offers that beat it" counts monthly fees. '
            f'The lowest fixed offer is shown only when it costs less than the standard price. Tap a utility to see its offers, or enter your ZIP above to compare with the rate on your bill.</p>'
            + (f'<p class="note small"><a href="{up}ohio/gas-price-history.html">See prices since 2020</a></p>' if cat == 'gas' else '') + '</section>')


PT_START, PT_END = '<!-- price-table -->', '<!-- /price-table -->'


def check_lowest_labels(pages):
    """Fail the build if a "Lowest fixed" price on a built page is not the real lowest fixed 6+ month offer."""
    bad = []
    for name, html in pages.items():
        for u in DATA['utilities']:
            lo = lowest(u)
            if not lo:
                continue
            real = price(lo['p'], u)
            # table rows: utility link, standard price cell, then the lowest-fixed cell
            for m in re.finditer(r'ohio/' + re.escape(u['slug']) + r'\.html"[^>]*><b>[^<]*</b></a></td><td class="n">.*?</td><td class="n">(?:<span class="pl">[^<]*</span>)*([^<]+)', html):
                if m.group(1) not in (real, 'None below standard', 'Waiting on new price'):
                    bad.append(f'{name}: {u["label"]} table shows {m.group(1)}, lowest is {real}')
        m = re.search(r'lowest fixed ([0-9.]+¢/kWh|\$[0-9.]+/ccf)', html)
        if name.startswith('ohio/') and m:
            u = next((x for x in DATA['utilities'] if name == 'ohio/' + x['slug'] + '.html'), None)
            if u and lowest(u) and m.group(1) != price(lowest(u)['p'], u):
                bad.append(f'{name}: description says lowest fixed {m.group(1)}, lowest is {price(lowest(u)["p"], u)}')
    if bad:
        sys.exit('Lowest-fixed label check failed:\n' + '\n'.join(bad))


def inject_price_tables():
    for f, cat in (('index.html', 'electric'), ('gas.html', 'gas')):
        path = pathlib.Path(f)
        t = path.read_text()
        table = price_table(cat)
        top = '<!-- price-table-top -->', '<!-- /price-table-top -->'
        if top[0] in t:  # gas: table at the top until a utility is chosen, then moved to #ptabHome
            a, z = t.index(top[0]) + len(top[0]), t.index(top[1])
            t = t[:a] + table + t[z:]
            table = '<div id="ptabHome" hidden></div>'
        a, z = t.index(PT_START) + len(PT_START), t.index(PT_END)
        path.write_text(t[:a] + table + t[z:])


def std_name(u):
    if u['cat'] == 'electric':
        return 'Price to Compare'
    return 'Standard Service Offer' if 'Duke' in u['name'] else 'Standard Choice Offer'


def _ics_text(s):
    return s.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')


def ics(events, name):
    """A small iCalendar file. Stable UIDs, so a subscribed calendar updates in place."""
    stamp = f'{UPDATED.replace("-", "")}T000000Z'
    out = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Ratebird//Price changes//EN', 'CALSCALE:GREGORIAN',
           'METHOD:PUBLISH', f'X-WR-CALNAME:{_ics_text(name)}', 'X-PUBLISHED-TTL:P1D',
           'REFRESH-INTERVAL;VALUE=DURATION:P1D']
    for uid, day, summary, desc, url in events:
        out += ['BEGIN:VEVENT', f'UID:{uid}@ratebird', f'DTSTAMP:{stamp}', f'DTSTART;VALUE=DATE:{day:%Y%m%d}',
                f'DTEND;VALUE=DATE:{day + _dt.timedelta(days=1):%Y%m%d}', f'SUMMARY:{_ics_text(summary)}',
                f'DESCRIPTION:{_ics_text(desc)}', f'URL:{url}', 'TRANSP:TRANSPARENT',
                'BEGIN:VALARM', 'ACTION:DISPLAY', f'DESCRIPTION:{_ics_text(summary)}', 'TRIGGER:-P7D', 'END:VALARM',
                'END:VEVENT']
    out.append('END:VCALENDAR')
    folded = []  # RFC 5545: CRLF line ends, lines folded at 75 octets
    for line in out:
        b = line.encode()
        while len(b) > 75:
            cut = 75
            while (b[cut] & 0xC0) == 0x80:
                cut -= 1
            folded.append(b[:cut].decode())
            b = b' ' + b[cut:]
        folded.append(b.decode())
    return '\r\n'.join(folded) + '\r\n'


def calendar_files():
    """calendar/<utility>.ics and calendar/ohio-all.ics, rebuilt every morning."""
    CAL.mkdir(exist_ok=True)
    files, allev = {}, []
    for u in DATA['utilities']:
        nxt, per, how = change_info(u)
        if not nxt or how == 'late':
            continue
        sn = std_name(u)
        word = 'about ' if how == 'monthly' else ''
        summary = f'{u["label"]}: new {sn}'
        desc = (f'{u["label"]} starts a new {sn} {word}today ({nxt:%B %-d, %Y}). On {DAY} it was {price(u["def"], u)}. '
                f'If you pay the standard price, compare fixed offers before and after it changes. '
                f'Prices from PUCO Apples to Apples. Ratebird: {BASE}ohio/{u["slug"]}.html')
        ev = (f'{u["slug"]}-{nxt:%Y%m%d}', nxt, summary, desc, f'{BASE}ohio/{u["slug"]}.html')
        allev.append(ev)
        files[f'{u["slug"]}.ics'] = ics([ev], f'Ratebird: {u["label"]} price changes')
    files['ohio-all.ics'] = ics(sorted(allev, key=lambda e: e[1]), 'Ratebird: Ohio price changes')
    for f in CAL.glob('*.ics'):
        if f.name not in files:
            f.unlink()
    for n, t in files.items():
        (CAL / n).write_bytes(t.encode())
    return files


CONTRACT_JS = r"""<script>
document.getElementById('cendb').addEventListener('click',function(){
 var v=document.getElementById('cend').value,n=document.getElementById('cendn');
 if(!/^\d{4}-\d{2}$/.test(v)){n.textContent='Pick the month your contract ends first.';return}
 var y=+v.slice(0,4),m=+v.slice(5,7),last=new Date(Date.UTC(y,m,0)).getUTCDate(),d=v.replace('-','')+String(last).padStart(2,'0');
 var e=new Date(Date.UTC(y,m-1,last+1)).toISOString().slice(0,10).replace(/-/g,''),st=new Date().toISOString().replace(/[-:]/g,'').slice(0,15)+'Z';
 var L=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Ratebird//Contract end//EN','BEGIN:VEVENT','UID:contract-'+d+'-'+Math.random().toString(36).slice(2)+'@ratebird','DTSTAMP:'+st,
  'DTSTART;VALUE=DATE:'+d,'DTEND;VALUE=DATE:'+e,'SUMMARY:My energy contract ends','DESCRIPTION:Your energy contract ends this month. Compare fixed offers before it rolls onto a variable price: __BASE__','URL:__BASE__','TRANSP:TRANSPARENT',
  'BEGIN:VALARM','ACTION:DISPLAY','DESCRIPTION:Energy contract ends in 45 days. Time to compare offers.','TRIGGER:-P45D','END:VALARM',
  'BEGIN:VALARM','ACTION:DISPLAY','DESCRIPTION:Energy contract ends in 10 days. Compare offers now.','TRIGGER:-P10D','END:VALARM','END:VEVENT','END:VCALENDAR'];
 var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([L.join('\r\n')+'\r\n'],{type:'text/calendar'}));a.download='ratebird-contract-end.ics';
 document.body.appendChild(a);a.click();a.remove();n.textContent='Saved. Open the file to add it to your calendar. Your date stays on your device.';
 if(window.goatcounter&&goatcounter.count)goatcounter.count({path:'contract-ics',event:true});
});
</script>""".replace('__BASE__', BASE)


def changes_page(files):
    today = _dt.date.fromisoformat(UPDATED)
    rows, rows_by = '', {}
    for cat in ('electric', 'gas'):
        for u in sorted((x for x in DATA['utilities'] if x['cat'] == cat), key=lambda x: change_info(x)[0] or _dt.date.max):
            nxt, per, how = change_info(u)
            d = u.get('def')
            if how == 'late':
                when = "<b>Any day now</b><span class=\"sm\">New price not posted yet</span>"
            elif nxt:
                days = (nxt - today).days
                when = (f'<b>{"About " if how == "monthly" else ""}{nxt:%b %-d}</b><span class="sm">{nxt:%Y} · in {days} day{"s" if days != 1 else ""}</span>')
            else:
                when = '<b>Not posted</b>'
            now = f'{price(d, u)} now' if d else 'No standard price posted'
            if how in ('posted', 'late') and nxt:
                now += f', through {nxt - _dt.timedelta(days=1):%b %-d}'
            cal = (f'<a href="../calendar/{u["slug"]}.ics" download aria-label="Add {E(u["label"])} price change to calendar">Add</a>' if f'{u["slug"]}.ics' in files else '–')
            rows += (f'<tr><td><a href="{u["slug"]}.html"><b>{E(u["label"])}</b></a>{'<span class="sm">' + E(std_name(u)) + ', changes monthly</span>' if cat == 'gas' else ''}<span class="sm">{E(now)}</span></td>'
                     f'<td class="nw">{when}</td><td>{cal}</td></tr>')
        rows_by[cat] = rows
        rows = ''
    sub_url = f'{BASE}calendar/ohio-all.ics'
    body = f'''<p class="cta"><a class="btn" href="../calendar/ohio-all.ics" download>Add every Ohio price change to my calendar</a></p>
<p class="note">Each event comes with a reminder a week before. A download is a one-time copy. To have your calendar update itself, add this address as a subscribed calendar (Google Calendar: Other calendars, then From URL. iPhone: Settings, Calendar, Accounts, Add Subscribed Calendar): <code>{E(sub_url)}</code></p>
<h2>Electric: Price to Compare</h2>
<div class="tscroll" tabindex="0" role="region" aria-label="Electric: Price to Compare"><table class="t pc"><thead><tr><th>Utility and price now</th><th>Next change</th><th>Calendar</th></tr></thead><tbody>{rows_by['electric']}</tbody></table></div>
<h2>Natural gas: standard price</h2>
<div class="tscroll" tabindex="0" role="region" aria-label="Natural gas: standard price"><table class="t pc"><thead><tr><th>Utility and price now</th><th>Next change</th><th>Calendar</th></tr></thead><tbody>{rows_by['gas']}</tbody></table></div>
<p class="note"><a href="gas-price-history.html">See gas prices since 2020</a></p>
<p class="note">Dates come from the period each utility prints with its standard price on PUCO's Apples to Apples chart. Gas standard prices are set monthly, so the exact day can differ by a few days. Updated {DAY}.</p>
<h2>Why the date matters</h2>
<ul>
<li><b>If you pay the standard price</b> (you haven't picked a supplier and aren't in a town program), your price changes on these dates whether you do anything or not. The new price can be higher or lower. Comparing fixed offers before the date tells you whether locking in a price makes sense.</li>
<li><b>If you're on a fixed contract</b>, these dates don't change your price, but they change what you should compare against when your contract ends.</li>
<li><b>If you're on a variable supplier price</b>, the supplier can change it any month. Check the rate on your latest bill against today's offers.</li>
</ul>
<h2>When does my own contract end?</h2>
<p>Most fixed contracts roll onto a month-to-month variable price when they end, and that price is often higher. Put the date in your calendar with reminders 45 and 10 days before, so you have time to compare.</p>
<form class="cend" onsubmit="return false"><label for="cend">My contract ends</label> <input id="cend" type="month" required> <button type="button" class="btn" id="cendb">Download reminder</button></form>
<p class="note small" id="cendn" aria-live="polite">Your date stays on your device. Nothing is sent to us.</p>
<p>Want an email instead? <a href="../#alerts">Get free rate alerts</a> and we'll remind you before your contract ends, along with a weekly or monthly price update.</p>
{CONTRACT_JS}
<p class="cta"><a class="btn" href="../">Check my electric rate</a> <a class="btn" href="../gas.html">Check my gas rate</a></p>'''
    return page('ohio/price-changes.html', 'When Does My Electric or Gas Price Change? Ohio Price to Compare Dates | Ratebird',
                "The date each Ohio utility's Price to Compare or Standard Choice Offer changes next, today's price, and a free calendar download with reminders. Ohio Power (AEP Ohio), FirstEnergy, Duke, AES, Columbia Gas, Enbridge, National Fuel (formerly CenterPoint).",
                'When does my price change next?', f"The date each Ohio utility's standard electric or gas price changes, with a calendar reminder for each. Updated {DAY}.",
                body, crumbs=[('Ohio rates', './'), ('Price changes', None)])


# ---------- bill guide and methodology pages ----------
def tips():
    s = (ROOT / 'index.html').read_text()
    m = re.search(r'TIPS=\{(.*?)\n\};?', s, re.S) or re.search(r'TIPS=\{(.*?)\}', s, re.S)
    out = {}
    for k, v in re.findall(r"'((?:\\'|[^'])*)':'((?:\\'|[^'])*)'", m.group(1) if m else ''):
        out[k.replace("\\'", "'")] = v.replace("\\'", "'")
    return out


def mock_bill(cat):
    el = cat == 'electric'
    u, rate, ptc = ('kWh', '$0.0950 per kWh', 'Price to Compare: $0.1019 per kWh') if el else ('ccf', '$0.4890 per ccf', 'Standard Choice Offer: $0.5519 per ccf')
    use = '900 kWh used this month' if el else '82 ccf used this month'
    sup = 'Generation: Example Energy LLC' if el else 'Gas supply: Example Gas LLC'
    dl = 'Delivery charges (set by your utility)'
    return f'''<svg class="bill" viewBox="0 0 360 300" role="img" aria-label="Sample {'electric' if el else 'gas'} bill with the usage, supplier rate and standard price marked">
<rect x="1" y="1" width="358" height="298" rx="10" fill="var(--bg)" stroke="var(--line)" stroke-width="2"/>
<rect x="1" y="1" width="358" height="40" rx="10" fill="var(--panel)"/><text x="16" y="27" class="bt">YOUR {'ELECTRIC' if el else 'GAS'} UTILITY · Account summary</text>
<rect x="14" y="56" width="332" height="44" rx="6" class="hl"/><text x="24" y="76" class="bb">Meter reading</text><text x="24" y="92" class="bs">{use}</text><circle cx="330" cy="78" r="12" class="num"/><text x="330" y="83" class="nt">1</text>
<text x="24" y="124" class="bs">{dl} ........ $58.12</text>
<rect x="14" y="138" width="332" height="58" rx="6" class="hl"/><text x="24" y="158" class="bb">{sup}</text><text x="24" y="176" class="bs">{rate} × usage ........ {'$85.50' if el else '$40.10'}</text><circle cx="330" cy="167" r="12" class="num"/><text x="330" y="172" class="nt">2</text>
<rect x="14" y="214" width="332" height="44" rx="6" class="hl"/><text x="24" y="234" class="bb">Message about shopping</text><text x="24" y="250" class="bs">{ptc}</text><circle cx="330" cy="236" r="12" class="num"/><text x="330" y="241" class="nt">3</text>
<text x="24" y="284" class="bs">Total due ........ {'$143.62' if el else '$98.22'}</text></svg>'''


def bill_page():
    T = tips()
    cards = ''
    for u in DATA['utilities']:
        d = u.get('def')
        t = T.get(u['name'], '')
        unit_note = ('Bills gas in Mcf. 1 Mcf = 10 ccf, so divide a price per Mcf by 10 for the price per ccf.' if 'Enbridge' in u['name'] else '')
        cards += (f'<div class="box"><h3>{E(u["label"])}</h3><p>{E(t)}</p>'
                  + (f'<p class="note">{E(unit_note)}</p>' if unit_note else '')
                  + f'<p>Standard price today: <b>{price(d, u) if d else "not posted"}</b>. <a href="ohio/{u["slug"]}.html">See offers</a></p></div>')
    body = f'''<p class="cta"><a class="btn" href="./">Check my electric rate</a> <a class="btn" href="gas.html">Check my gas rate</a></p>
<h2>The three things to look for</h2>
<div class="boxes">
<div class="box"><h3>1 · Your usage</h3><p>How much you used this month, in kWh for electricity or ccf (some gas bills use Mcf). Most bills also chart the last 12 months, so you can use your average.</p></div>
<div class="box"><h3>2 · Your supply rate</h3><p>The price per kWh or ccf for the power or gas itself. If you picked a supplier, its name and price are in their own section. If you never shopped, this is the utility's standard price.</p></div>
<div class="box"><h3>3 · The standard price</h3><p>Ohio electric bills print the utility's <b>Price to Compare</b>. Gas utilities call theirs the Standard Choice Offer (SCO) or, at Duke, the Standard Service Offer (SSO). An offer costs less only if its price, plus any monthly fee, is lower than what you pay now.</p></div>
</div>
<h2>Where they usually are</h2>
<p class="note">Sample layouts, not real bills. Your utility's bill looks different but has these same parts.</p>
<div class="bills">{mock_bill('electric')}{mock_bill('gas')}</div>
<h2>Only see dollars, not a rate?</h2>
<p>Divide the supply charge by your usage. For example, $85.50 of supply charges for 900 kWh is $85.50 ÷ 900 = <b>$0.095 per kWh</b>. Use only the supply or generation charges, not delivery charges or taxes.</p>
<p>Bill higher than usual? <a href="ohio/why-is-my-bill-so-high.html">See why your electric or gas bill may be high</a>. More answers: <a href="questions.html">Ohio utility bill questions</a>.</p>
<h2>By utility</h2>
<div class="boxes">{cards}</div>'''
    return page('bill.html', 'Where to Find Your Electric or Gas Rate on Your Ohio Bill | Ratebird',
                'How to find your usage, your supply rate and the Price to Compare on an Ohio electric or natural gas bill, with notes for Ohio Power (AEP Ohio), FirstEnergy, Duke, AES, Columbia Gas, Enbridge and National Fuel (formerly CenterPoint).',
                'Where to find your rate on your bill', 'Three numbers on your bill tell you if you are overpaying. Here is where to find them.', body)


def rank_page():
    body = f'''<h2>Where the numbers come from</h2>
<ul>
<li><b>Electric and gas offers:</b> the Public Utilities Commission of Ohio's public <a href="https://energychoice.ohio.gov/" target="_blank" rel="noopener">Apples to Apples</a> charts, for all 10 utilities that let you shop. We copy them every day. Last update {DAY}.</li>
<li><b>Standard prices:</b> the Price to Compare or Standard Choice Offer each utility posts on the same charts.</li>
<li><b>Internet providers:</b> the FCC's <a href="https://broadbandmap.fcc.gov/" target="_blank" rel="noopener">National Broadband Map</a> (data as of {E(nice(ISP.get('as_of', '')))}), which lists every provider for every Ohio address. We count them by ZIP code.</li>
<li><b>Internet prices:</b> advertised prices from each provider's own website, checked {E(nice(NET.get('checked', '')))} or later (each provider shows its own date). Where a provider only shows prices for a street address, we show none. Prices often rise after a promo period, and our notes say when.</li>
</ul>
<h2>How we sort offers</h2>
<ul>
<li>Offers are sorted by what they cost you: the price per kWh or ccf, plus any monthly fee spread over your usage. Nothing else moves an offer up or down.</li>
<li>We compare against the rate on your bill if you type it in, or the utility's standard price if you don't.</li>
<li><b>The green box</b> shows our "Best for most people" pick (a fixed price for 12 months or more, no cancel fee and no monthly fee) when one beats your rate, otherwise the lowest fixed offer of 6 months or more. Savings for contracts shorter than a year are shown over the contract, not per year. <b>Our picks</b> only count offers with a fixed price for 6 months or more, no teaser price and no monthly fee, and that anyone can sign up for. Teaser prices usually last a month or a few bills before they change, so they aren't a fair comparison. Offers a supplier only gives to customers who buy both gas and electric from it are left out too. You can still see and compare them.</li>
<li>Variable prices, short terms, cancel fees and monthly fees get a plain-language tag on every offer.</li>
<li>Internet providers are sorted by the cheapest plan that meets the speed you ask for. Satellite goes last because it's slower and costs more almost everywhere.</li>
</ul>
<h2>Why it's free</h2>
<p>Ratebird is free to use, and right now it earns nothing. It takes no commissions, referral fees or advertising money, and every offer on the chart is shown whether or not the supplier works with us. If that ever changes, we'll say so on this page and next to any offer it affects before it starts, and it will never change how offers are ranked. <a href="terms.html#money">Read the full policy</a>.</p>
<h2>What we don't do</h2>
<ul>
<li>We don't sign you up or call you. Sign-up links go straight to the supplier's own page.</li>
<li>We don't sell or share what you type. The rate check runs in your browser. See our <a href="privacy.html">privacy policy</a>.</li>
<li>We don't guarantee savings. Prices change, so always confirm the price and contract on the supplier's site.</li>
</ul>
<p class="cta"><a class="btn" href="./">Check my rates</a></p>'''
    return page('how-we-rank.html', "How Ratebird Ranks Offers and Why It's Free | Ratebird",
                'Where Ratebird gets its Ohio electric, gas and internet data, how offers are sorted, why teaser prices are left out of our picks, and why Ratebird is free.',
                'How we rank offers', "Where our data comes from, how we sort it, and why it's free. No hidden pay-to-rank.", body)


# ---------- Questions hub: questions.html (search lead spec + landing-pages-by-searcher.md, Ken 2027-01-01) ----------
PUCO_SWITCH = 'https://energychoice.ohio.gov/Pages/Steps%20to%20Switching.aspx'
OP_PUCO = 'https://puco.ohio.gov/news/aep-ohio-is-now-ohio-power-company'
OP_CO = 'https://www.aepohio.com/company/news/view?releaseID=12277'
NOPEC_OPT = 'https://nopec.org/frequently-asked-questions/general-opt-out-faqs'


def questions_page():
    """One hub of short answers, grouped by what someone is trying to do. Each answer: first sentence answers,
    one next step, a "Back to all questions" link. Answers are open (not folded) so a #link lands on text.
    No rate-increases link until that page is live (coordinator 2027-01-02)."""
    gone = [u for u in DATA['utilities'] if ended(u)]
    def gone_txt(first=False):
        if not gone:
            return ''
        names = [re.sub(r' [(](electric|gas)[)]$', '', u['label']) for u in gone]
        if first:  # same words in the page and the FAQ data (first_mention would change only the page)
            names = [n.replace('Ohio Power (AEP Ohio)', 'Ohio Power Company (formerly AEP Ohio)') for n in names]
        lst = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
        return f"On {DAY}, the standard electric prices of {E(lst)} had ended, and PUCO had not posted the new ones yet. "
    groups = [
        ('bill', 'My bill is high', [
            ('high-bill', 'Why is my electric or gas bill so high?',
             'Usually one of three things: you used more (cold weather, more days in the billing period), you pay a higher supply price, '
             'or the bill used an estimated meter reading. Check them in that order.',
             ('ohio/why-is-my-bill-so-high.html', 'Check the three causes')),
            ('average-bill', 'What is the average electric bill in Ohio?',
             'In 2024 the average Ohio home used 846 kWh of electricity a month and paid $135.16 a month, supply and delivery together, '
             'according to the U.S. Energy Information Administration. Your bill depends on your home, your heat and your supply price.',
             ('ohio/why-is-my-bill-so-high.html#used-more', 'See what uses the most power')),
            ('find-rate', 'Where do I find my rate on my bill?',
             'Look in the supply or generation section. Electric rates are per kWh; gas rates are per ccf or Mcf. If you have a supplier, '
             'its name and price are there too. You can also upload your bill and we read it on your device.',
             ('bill.html', 'See where it is on each bill')),
            ('estimated-reading', 'Why does my bill say "estimated"?',
             "The utility didn't read your meter that month and guessed your usage. The next actual reading corrects it, so a low bill can be "
             "followed by a high one. Ohio gas utilities must read your meter at least once every 12 months (Ohio Consumers' Counsel).",
             ('ohio/why-is-my-bill-so-high.html#estimated', 'How estimated readings add up')),
        ] + ([('help-paying', 'Where can I get help paying my bill?',
               "If your service is off or you have a shutoff notice, call your utility and ask about PUCO's Special Reconnect Order. "
               'Until April 16, 2027, it lets you keep or restore service by paying no more than $175, plus a reconnection charge of up to $36, once per heating season.',
               ('ohio/why-is-my-bill-so-high.html', 'Details and PUCO\'s number'))] if TODAY <= WRO_END else [])),
        ('prices', 'What should I pay?', [
            ('price-to-compare', 'What is the Price to Compare?',
             "It's your utility's standard supply price: what you pay if you haven't picked a supplier and aren't in a town program. "
             "Gas utilities call it the Standard Choice Offer (SCO) or, at Duke, the Standard Service Offer (SSO). "
             'An offer costs less only if its price, plus any monthly fee, is lower than what you pay now.',
             ('./', "See today's prices")),
            ('apples-to-apples', "What is Ohio's Apples to Apples chart?",
             "It's the Public Utilities Commission of Ohio (PUCO) chart of electric and natural gas supplier offers for each utility, with the price, "
             'contract length, cancel fee and monthly fee. Ratebird reads those charts every day and sorts the offers against your rate.',
             ('how-we-rank.html', 'How we sort the offers')),
            ('price-change-date', 'When does my standard price change next?',
             'Electric standard prices change on set dates that differ by utility; most gas standard prices change every month. '
             + gone_txt(True) + 'Each utility\'s next date is listed with a free calendar reminder.',
             ('ohio/price-changes.html', 'See the dates')),
            ('rate-increase', 'Are Ohio electric rates going up in 2027?',
             'Some are. PUCO approved a delivery increase for AES Ohio in December 2026 (<a href="https://puco.ohio.gov/news/aes-ohio-rate-case-new-standard-service-offer-process">PUCO</a>). '
             'As of January 1, 2027, requests from FirstEnergy\'s three Ohio utilities and Duke Energy Ohio were still pending. '
             'Your utility sets the delivery charges, not the supplier; the supply price is the part you can shop for. '
             + gone_txt(),
             ('ohio/rate-increases.html', 'Rate increases by utility')),
            ('gas-prices', 'Why do gas prices change every month?',
             'Most Ohio gas standard prices are set from wholesale natural gas prices and reset each month. '
             'They can swing a lot between winters: see how each utility\'s price has moved since 2020.',
             ('ohio/gas-price-history.html', 'Ohio gas prices since 2020')),
            ('internet-providers', 'What internet providers are at my address?',
             "Enter your ZIP and we list the providers the FCC's National Broadband Map shows there, with advertised prices. "
             'What you can get depends on your street address, so confirm with the provider.',
             ('internet.html', 'Check internet by ZIP')),
        ]),
        ('switching', 'Should I switch?', [
            ('how-to-switch', 'How do I switch electric or gas suppliers in Ohio?',
             "Pick an offer, then sign up on the supplier's site or by phone with your utility account number. Your utility mails a "
             "confirmation letter, and the new price starts with a later meter reading. You have 7 days from the letter's postmark to cancel "
             f'(<a href="{PUCO_SWITCH}">PUCO</a>).',
             ('./', 'Compare offers for your utility')),
            ('guarantee', 'Am I guaranteed to save if I switch?',
             "No. Prices change, and a supplier's price can end up higher than your utility's standard price. "
             'Compare the price, term and fees before you sign up, and check what the price becomes when the term ends.',
             ('#fixed-variable', 'Fixed or variable?')),
            ('service', 'Will switching change my service?',
             'No. Your utility still delivers your power or gas, reads your meter and handles outages. You may get one bill from your utility '
             'or a separate one from the supplier. Only the supply price changes; your utility sets the delivery charges.',
             ('./', 'See offers for your utility')),
            ('fixed-variable', 'Is a fixed or variable rate better?',
             "A fixed price stays the same for the contract term, and may charge a fee to leave early. A variable price can change, often monthly. "
             "Many are month to month, but some run for a set term. Which suits you depends on how much change you're comfortable with. Check what the price becomes when a term ends.",
             ('./', 'Filter offers by type')),
            ('cancel-fee', 'Is there a fee to leave my supplier?',
             'It depends on your contract. Some offers charge an early termination fee and others don\'t. Check your contract before you switch, '
             'and our offer lists show each offer\'s cancel fee.',
             ('./', 'See cancel fees by offer')),
            ('who-cant-switch', 'Who can\'t choose a supplier?',
             'Homes on PIPP, electric co-op members, and customers of city-owned power systems, such as Cleveland Public Power, the '
             'Columbus Division of Power, Cuyahoga Falls and Hamilton, can\'t choose a supplier through Ohio\'s choice program. '
             'If you\'re not sure, your bill names your utility.',
             ('ohio/', 'Find your city')),
        ]),
        ('towns', 'My town signed me up', [
            ('my-town', 'Is my town already buying my electricity?',
             'Maybe. Many Ohio towns buy power for residents as a group, called aggregation. In most of these programs, eligible homes are signed up '
             'automatically unless they opt out. Look at the supply section of your bill: a town, NOPEC or SOPEC there means a program.',
             ('ohio/aggregation.html', 'Search your town')),
            ('nopec', 'Is NOPEC cheaper than my utility?',
             "It depends on your utility and NOPEC's option, and it changes when either price changes. We compare NOPEC's four options with "
             'each utility\'s standard price, one line per utility.',
             ('ohio/nopec.html', 'See the NOPEC comparison')),
            ('nopec-opt-out', 'How do I opt out of NOPEC?',
             'Return the opt-out form in your enrollment letter, or call NOPEC at <a href="tel:+18556673201">855-667-3201</a>. '
             f'NOPEC says there is no fee (<a href="{NOPEC_OPT}">NOPEC</a>). If you stay on your utility\'s standard price, you need to opt out again every 2 years for gas and every 3 years for electric.',
             ('ohio/nopec.html#opt-out', 'Opt-out details')),
            ('do-not-aggregate', 'How do I stay out of town programs?',
             'For electric, you can ask PUCO to put you on its "Do Not Aggregate" list. If you\'re already in an electric program, you come off at its next opt-out period '
             '(<a href="https://codes.ohio.gov/ohio-revised-code/section-4928.21">Ohio law</a>). For gas programs, opt out with the program '
             f'(<a href="{NOPEC_OPT}">NOPEC</a>). PUCO: <a href="tel:+18006867826">800-686-7826</a>.',
             ('ohio/aggregation.html', 'See the town programs')),
        ]),
        ('companies', 'Who do I call?', [
            ('ohio-power', 'Is AEP Ohio now Ohio Power Company?',
             f'Yes. Since October 1, 2026, AEP Ohio goes by Ohio Power Company. It\'s the same utility, and you don\'t need to do anything (<a href="{OP_PUCO}">PUCO</a>). '
             f'The company says rates, account information and phone numbers stay the same (<a href="{OP_CO}">Ohio Power</a>).',
             ('ohio/aep-ohio-electricity-rates.html', 'Ohio Power prices today')),
            ('aep-energy', 'Is AEP Energy the same as AEP Ohio?',
             'No. AEP Energy is a retail supplier, an affiliate of Ohio Power that sells supply offers like other suppliers. Ohio Power (AEP Ohio) '
             'is the utility that delivers your power. In Columbus, AEP Energy supplies the city program.',
             ('ohio/aep-ohio-electricity-rates.html', 'Compare offers for Ohio Power')),
            ('national-fuel', 'What happened to CenterPoint in Ohio?',
             "CenterPoint Energy Ohio's gas utility is now National Fuel, since October 1, 2026. Prices and offers are listed under National Fuel "
             '(formerly CenterPoint).',
             ('ohio/centerpoint-energy-ohio-rates.html', 'National Fuel prices today')),
        ]),
        ('ratebird', 'About Ratebird', [
            ('free', 'Is Ratebird free?',
             'Yes. The rate check is free and needs no signup. It runs in your browser, and what you type in the rate check stays on your device.',
             ('terms.html#money', "Why it's free")),
            ('privacy', 'Do you save my bill or my information?',
             "Your bill: no. It's read by software in your own browser and never sent or saved. What you type stays in your browser until you tap "
             '"Forget it". Alert sign-ups are stored by our email service. Visits are counted with no cookies.',
             ('privacy.html', 'Our privacy policy')),
        ]),
    ]
    toc = ''.join(f'<h2 class="qg">{E(g)}</h2><ul class="qlist">' + ''.join(f'<li><a href="#{i}">{E(q)}</a></li>' for i, q, a, n in qs) + '</ul>'
                  for gid, g, qs in groups)
    secs = ''
    faq = []
    for gid, g, qs in groups:
        secs += f'<section class="qsec" aria-labelledby="g-{gid}"><h2 id="g-{gid}">{E(g)}</h2>'
        for i, q, a, (href, label) in qs:
            secs += (f'<div class="qa" id="{i}"><h3>{E(q)}</h3><p>{a}</p>'
                     f'<p class="qnext"><a href="{href}">{E(label)} →</a><a class="qback" href="#all">Back to all questions</a></p></div>')
            faq.append((q, a))
        secs += '</section>'
    back = ('<p id="qres" class="qres" hidden><a href="./">← Back to my results</a></p>'
            '<script>(()=>{try{const g=sessionStorage.getItem("rbViewgas"),e=sessionStorage.getItem("rbViewelectric"),'
            'z=localStorage.getItem("rbZip"),st=localStorage.getItem("rbState");if(!(z||st||g||e))return;'
            'const r=document.getElementById("qres"),a=r.querySelector("a"),l=sessionStorage.getItem("rbLast");if(l==="gas"||(g&&!e&&l!=="electric"))a.href="gas.html";a.addEventListener("click",()=>{try{sessionStorage.setItem("rbBack","1")}catch(_){}});r.hidden=false}catch(_){}})()</script>')
    body = (back + f'<nav id="all" class="qtoc" aria-label="All questions">{toc}</nav>' + secs
            + '<div class="box qalert"><h2>Want to know when your price changes?</h2><p>Free alerts, weekly or monthly. No account.</p>'
              '<p><a class="btn" href="./#alerts">Get free alerts</a></p></div>'
            + f'<p class="note small">{E(VERIFY)} Answers are general information, not legal or financial advice.</p>')
    return page('questions.html', 'Ohio Electric, Gas and Internet Questions Answered | Ratebird',
                'Short answers to common Ohio utility bill questions: high bills, the Price to Compare, switching suppliers, town programs like NOPEC, and who to call.',
                'Ohio utility bill questions, answered', 'Short answers, grouped by what you are trying to do. Each one links to the next step.',
                body, crumbs=[('Questions', None)], faq=faq, faq_shown=False)


def extra():
    (ROOT / 'bill.html').write_text(site_header.new_tabs(bill_page()))
    (ROOT / 'how-we-rank.html').write_text(site_header.new_tabs(rank_page()))
    (ROOT / 'questions.html').write_text(site_header.new_tabs(questions_page()))



# ---------- Ohio gas price history page (search lead spec, 2027-01-01) ----------
# ohio/gas-price-history.csv: Columbia, Enbridge and Duke since 2020 from PUCO's historical SCO/SSO charts (checked by the
# search lead), CenterPoint from our own daily copy. Each build adds a row when a utility's PUCO period is new.
import csv as _csv

GAS_CSV = ROOT / 'ohio' / 'gas-price-history.csv'
GAS_FIELDS = ['utility', 'period_start', 'period_end', 'price_per_ccf', 'source']
GAS_KEY = {'Columbia Gas of Ohio': 'Columbia Gas of Ohio', 'Enbridge Gas Ohio (formerly Dominion)': 'Enbridge Gas Ohio',
           'Duke Energy Ohio (gas)': 'Duke Energy Ohio', 'National Fuel (formerly CenterPoint)': 'National Fuel (formerly CenterPoint)'}
GAS_SHORT = {'Columbia Gas of Ohio': 'Columbia', 'Enbridge Gas Ohio': 'Enbridge', 'Duke Energy Ohio': 'Duke', 'National Fuel (formerly CenterPoint)': 'National Fuel'}
GAS_COLOR = {'Columbia Gas of Ohio': '#2B76BD', 'Enbridge Gas Ohio': '#D9822B', 'Duke Energy Ohio': '#7B4FA6', 'National Fuel (formerly CenterPoint)': '#17907F'}
DUKE_CHANGE = _dt.date(2026, 4, 1)  # Duke moved from gas cost recovery to a standard service offer
GAS_SOURCES = [('Columbia Gas SCO historical charts', 'https://puco.ohio.gov/utilities/gas/resources/columbia-gas-sco-historical-charts'),
               ('Enbridge Gas Ohio SCO historical chart', 'https://puco.ohio.gov/utilities/gas/resources/enbridge-gas-ohio-sco-historical-chart'),
               ('Duke Energy natural gas SSO historical chart', 'https://puco.ohio.gov/utilities/gas/resources/duke-energy-natural-gas-sso-historical-chart')]


def gas_rows():
    with open(GAS_CSV, newline='') as f:
        return list(_csv.DictReader(f))


def update_gas_csv():
    """Add (or correct) the current period of each gas utility from today's PUCO data. Writes only on a change."""
    rows = gas_rows()
    before = [dict(r) for r in rows]
    for u in DATA['utilities']:
        key, d = GAS_KEY.get(u['name']), u.get('def')
        m = re.match(r'([A-Z][a-z]+ \d{1,2}, ?\d{4}) through ([A-Z][a-z]+ \d{1,2}, ?\d{4})', u.get('defPeriod') or '')
        if not key or not d or not m:
            continue
        a, b = _date(m.group(1)), _date(m.group(2))
        if not a:
            continue
        mine = [r for r in rows if r['utility'] == key]
        last = mine[-1] if mine else None
        if last and last['period_start'] == a.isoformat():
            if abs(float(last['price_per_ccf']) - d) > 1e-9 or (b and last['period_end'] != b.isoformat()):
                last.update(price_per_ccf=f'{d:g}', period_end=b.isoformat() if b else '', source='PUCO Apples to Apples chart')
        elif not last or a > _dt.date.fromisoformat(last['period_start']):
            if last and not last['period_end']:
                last['period_end'] = (a - _dt.timedelta(days=1)).isoformat()
            rows.append({'utility': key, 'period_start': a.isoformat(), 'period_end': b.isoformat() if b else '',
                         'price_per_ccf': f'{d:g}', 'source': 'PUCO Apples to Apples chart'})
    if rows != before:
        order = list(GAS_SHORT)
        rows.sort(key=lambda r: (order.index(r['utility']) if r['utility'] in order else 99, r['period_start']))
        with open(GAS_CSV, 'w', newline='') as f:
            w = _csv.DictWriter(f, GAS_FIELDS, lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
    return rows


def gas_series(rows):
    """{utility: [(start, end, price)]}; a blank end runs to the day before the next start (or the month's end)."""
    out = collections.defaultdict(list)
    for r in rows:
        out[r['utility']].append(r)
    ser = {}
    for k, rs in out.items():
        rs.sort(key=lambda r: r['period_start'])
        lst = []
        for i, r in enumerate(rs):
            a = _dt.date.fromisoformat(r['period_start'])
            if r['period_end']:
                b = _dt.date.fromisoformat(r['period_end'])
            elif i + 1 < len(rs):
                b = _dt.date.fromisoformat(rs[i + 1]['period_start']) - _dt.timedelta(days=1)
            else:
                b = (a.replace(day=28) + _dt.timedelta(days=4)).replace(day=1) - _dt.timedelta(days=1)
            lst.append((a, b, float(r['price_per_ccf'])))
        ser[k] = lst
    return {k: ser[k] for k in GAS_SHORT if k in ser}


def _at(lst, day):
    for a, b, p in lst:
        if a <= day <= b:
            return a, b, p
    return None


def _usd(p):
    return f'${p:.3f}'


def gas_chart_svg(ser):
    W, H, L, R, T, B = 480, 360, 52, 100, 20, 34
    x0 = min(s[0][0] for s in ser.values())
    x1 = max(max(b for _, b, _ in s) for s in ser.values())
    top = max(p for s in ser.values() for *_, p in s)
    ymax = (int(top * 5) + 1) / 5  # next $0.20 step
    span = (x1 - x0).days or 1
    X = lambda d: L + (W - L - R) * (d - x0).days / span
    Y = lambda v: T + (H - T - B) * (1 - v / ymax)
    fnt = 'font-family="Inter,Arial,sans-serif"'
    g = [f'<rect width="{W}" height="{H}" fill="#fff"/>']
    v = 0.0
    while v <= ymax + 1e-9:
        g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#e3e3e3"/>'
                 f'<text x="{L - 6}" y="{Y(v) + 4:.1f}" text-anchor="end" font-size="16" fill="#555" {fnt}>${v:.2f}</text>')
        v += 0.2
    for yr in range(x0.year, x1.year + 1):
        d = _dt.date(yr, 1, 1)
        if x0 < d < x1:
            g.append(f'<line x1="{X(d):.1f}" x2="{X(d):.1f}" y1="{T}" y2="{H - B}" stroke="#e3e3e3"/>')
        mid = _dt.date(yr, 7, 1)
        if x0 <= mid <= x1:
            g.append(f'<text x="{X(mid):.1f}" y="{H - B + 22}" text-anchor="middle" font-size="16" fill="#555" {fnt}>{yr}</text>')
    dx = X(DUKE_CHANGE)
    g.append(f'<line x1="{dx:.1f}" x2="{dx:.1f}" y1="{T}" y2="{H - B}" stroke="#7B4FA6" stroke-dasharray="4 4"/>'
             f'<text x="{dx - 5:.1f}" y="{T + 14}" text-anchor="end" font-size="15" fill="#5b3a80" {fnt}>Apr 2026: Duke</text>'
             f'<text x="{dx - 5:.1f}" y="{T + 32}" text-anchor="end" font-size="15" fill="#5b3a80" {fnt}>changes method</text>')
    labels = []
    for k, lst in ser.items():
        pts, prev = [], None
        for a, b, p in lst:
            if prev and (a - prev).days > 3:  # a gap in the record: break the line
                g.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{GAS_COLOR[k]}" stroke-width="2.5" stroke-linejoin="round"/>')
                pts = []
            pts += [f'{X(a):.1f},{Y(p):.1f}', f'{X(b + _dt.timedelta(days=1)):.1f},{Y(p):.1f}']
            prev = b
        g.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{GAS_COLOR[k]}" stroke-width="2.5" stroke-linejoin="round"/>')
        labels.append([Y(lst[-1][2]), k, lst[-1][2]])
    labels.sort()
    for i in range(1, len(labels)):  # keep end labels from overlapping
        labels[i][0] = max(labels[i][0], labels[i - 1][0] + 36)
    for y, k, p in labels:
        g.append(f'<text x="{W - R + 6}" y="{y:.1f}" font-size="16" font-weight="700" fill="{GAS_COLOR[k]}" {fnt}>{GAS_SHORT[k]}</text>'
                 f'<text x="{W - R + 6}" y="{y + 17:.1f}" font-size="15" fill="#444" {fnt}>{_usd(p)}</text>')
    return (f'<svg id="gasChart" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="Step chart of Ohio natural gas standard prices per ccf, {x0:%B %Y} to {x1:%B %Y}, for '
            + ', '.join(GAS_SHORT[k] for k in ser) + '">' + ''.join(g) + '</svg>')


def _year_stats(lst, a, b):
    """Day-weighted average, low and high of the periods between a and b (inclusive), and the days covered."""
    days = tot = 0
    lo = hi = None
    for s, e, p in lst:
        s2, e2 = max(s, a), min(e, b)
        if s2 > e2:
            continue
        n = (e2 - s2).days + 1
        days += n
        tot += n * p
        lo = p if lo is None else min(lo, p)
        hi = p if hi is None else max(hi, p)
    return (tot / days, lo, hi, days) if days else None


def gas_year_table(ser, today):
    head = ''.join(f'<th class="n">{GAS_SHORT[k]}</th>' for k in ser)
    body = ''
    for yr in range(min(s[0][0].year for s in ser.values()), today.year + 1):
        a, b = _dt.date(yr, 1, 1), min(_dt.date(yr, 12, 31), today)
        cells, any_ = '', False
        for k, lst in ser.items():
            if k == 'Duke Energy Ohio' and a < DUKE_CHANGE <= b:
                parts = [('Jan–Mar', _year_stats(lst, a, DUKE_CHANGE - _dt.timedelta(days=1))), (f'Apr–{b:%b}', _year_stats(lst, DUKE_CHANGE, b))]
                txt = ''.join(f'<span class="blk">{lab}: <b>{_usd(s[0])}</b></span><span class="sm">{_usd(s[1])} to {_usd(s[2])}</span>'
                              for lab, s in parts if s and s[3] >= 28)
                cells += f'<td class="n">{txt or "–"}</td>'
                any_ = any_ or bool(txt)
                continue
            s = _year_stats(lst, a, b)
            if s and s[3] >= 28:
                any_ = True
                cells += f'<td class="n"><b>{_usd(s[0])}</b><span class="sm">{_usd(s[1])} to {_usd(s[2])}</span></td>'
            else:
                cells += '<td class="n">–</td>'
        if any_:
            body += f'<tr><th scope="row">{yr}{" so far" if b < _dt.date(yr, 12, 31) else ""}</th>{cells}</tr>'
    return (f'<div class="tscroll" tabindex="0" role="region" aria-label="Yearly gas prices"><table class="t gy"><thead><tr><th>Year</th>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


GAS_PNG_JS = '''<script>
document.getElementById('gasPng').addEventListener('click',function(){
var s=document.getElementById('gasChart'),x=new XMLSerializer().serializeToString(s),i=new Image(),v=s.viewBox.baseVal;
i.onload=function(){var c=document.createElement('canvas');c.width=v.width*2;c.height=v.height*2;var g=c.getContext('2d');g.scale(2,2);g.drawImage(i,0,0,v.width,v.height);
c.toBlob(function(b){var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='ohio-gas-prices-ratebird.png';document.body.appendChild(a);a.click();a.remove();});};
i.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(x);
if(window.goatcounter&&goatcounter.count)goatcounter.count({path:'download/gas-chart-png',title:'Gas chart PNG',event:true});});
</script>'''


def gas_history_page():
    rows = update_gas_csv()
    ser = gas_series(rows)
    today = TODAY
    gas_us = {GAS_KEY[u['name']]: u for u in DATA['utilities'] if u['name'] in GAS_KEY}
    lines = ''
    for k, lst in ser.items():
        u = gas_us.get(k)
        now = _at(lst, today) or lst[-1]
        ago_day = today.replace(year=today.year - 1)
        ago = _at(lst, ago_day)
        hi = max(lst, key=lambda r: r[2])
        nm = E(re.sub(r' \((electric|gas)\)$', '', u['label']) if u else k)
        link = f'<a href="{u["slug"]}.html">{nm}</a>' if u else nm
        t = f'<li><b>{link}:</b> {_usd(now[2])} per ccf now ({now[0]:%b %-d, %Y} to {now[1]:%b %-d, %Y}).'
        if ago:
            t += f' A year ago: {_usd(ago[2])}'
            t += ', under its old pricing method.' if k == 'Duke Energy Ohio' and ago_day < DUKE_CHANGE else '.'
            t += f' Highest since {lst[0][0]:%B %Y}: {_usd(hi[2])}, from {hi[0]:%b %-d} to {hi[1]:%b %-d, %Y}.'
        else:
            t += f" We started saving this price on {lst[0][0]:%B %-d, %Y}. We didn't find a state price history for it, so its line starts there."
        if k == 'Duke Energy Ohio':
            t += (f' Duke changed how it sets this price on {DUKE_CHANGE:%B %-d, %Y}, from "gas cost recovery" to a "standard service offer", '
                  'so prices before and after that date are not a like-for-like comparison.')
        lines += t + '</li>'
    comp = ''.join(f'<li><a href="{gas_us[k]["slug"]}.html">Compare {E(GAS_SHORT[k] if k != "Columbia Gas of Ohio" else "Columbia Gas")} offers today</a></li>'
                   for k in ser if k in gas_us)
    src = ''.join(f'<li><a href="{h}">{E(t)}</a> (Public Utilities Commission of Ohio)</li>' for t, h in GAS_SOURCES)
    faq = [('Why do gas prices change every month?',
            "Each utility's standard price follows the wholesale price of natural gas, and a new one is set about once a month. "
            'That is why the lines on the chart move in steps. Cold weather, storage and supply can all move it.'),
           ('Is the standard price the whole bill?',
            'No. These are supply prices per ccf only. Your bill also has delivery charges from your gas utility (it sets them, not the '
            'supplier you pick), plus taxes. So the supply price is only part of what you pay each month.'),
           ('Will prices go up?',
            "We don't predict prices. Past prices don't tell you what the next month's will be. A fixed offer locks in a supply price for its "
            'term, and you can <a href="../gas.html">compare fixed offers against today\'s standard price</a>.')]
    body = f'''<ul class="gsum">{lines}</ul>
<p class="note">These are supply prices per ccf (100 cubic feet), not whole bills. Delivery charges and taxes are extra.</p>
<h2>Standard gas prices since 2020</h2>
<div class="gchart">{gas_chart_svg(ser)}</div>
<p class="note small">Each step is one price period, as PUCO lists it. The dashed line marks Duke's April 1, 2026 change in how it sets its price. National Fuel's line (CenterPoint until October 2026) starts when we began saving its price, because we didn't find a state price history for it.</p>
<h2>Prices by year</h2>
<p>Average standard price per ccf, weighted by the days each price was in effect, with the lowest and highest price that year.</p>
<p class="note small swipe">Swipe the table to see Duke and National Fuel.</p>
{gas_year_table(ser, today)}
<p class="note small">Duke's 2026 is split at April 1, when its pricing method changed. A dash means fewer than 28 days of prices that year.</p>
<h2>Compare offers today</h2>
<p>This page shows past standard prices. To see which supplier offers beat today's price, use the gas comparison.</p>
<ul>{comp}<li><a href="../gas.html">Compare all Ohio natural gas offers</a></li></ul>
<h2>Download the data</h2>
<p class="cta"><a class="btn" href="gas-price-history.csv" download>Download the prices (CSV)</a> <button type="button" class="btn" id="gasPng">Download the chart (PNG)</button></p>
<p class="note">Free to use. Please credit Ratebird with a link to this page.</p>
{GAS_PNG_JS}
<h2>Sources</h2>
<ul>{src}<li>Current prices and National Fuel: PUCO's <a href="https://energychoice.ohio.gov/">Apples to Apples</a> chart, which we copy every day. Updated {DAY}.</li></ul>'''
    return page('ohio/gas-price-history.html', 'Ohio Natural Gas Prices Chart, 2020 to Today | Ratebird',
                'See what Columbia Gas, Enbridge and Duke have charged for natural gas supply since 2020, from state records. Free chart and download.',
                'Ohio natural gas prices by month, 2020 to today',
                f"The standard supply price each Ohio gas utility has charged since January 2020, from the state's own records. Updated {DAY}.",
                body, crumbs=[('Ohio rates', './'), ('Gas price history', None)], faq=faq)


_main = main


def main():  # noqa: F811
    _main()
    extra()
    inject_price_tables()
    check_lowest_labels({f: pathlib.Path(f).read_text() for f in ('index.html', 'gas.html')}
                        | {'ohio/' + u['slug'] + '.html': (OUT / (u['slug'] + '.html')).read_text() for u in DATA['utilities']})
    print('wrote bill.html, how-we-rank.html')


if __name__ == '__main__':
    main()
