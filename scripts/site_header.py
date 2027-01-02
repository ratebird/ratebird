"""Render the one shared header (scripts/header.html) for any page.

Every page gets the same header and bill tabs; only the links' depth,
which tab is current, and whether the alerts button opens the form
on this page or links to it, change.
"""
import datetime as _dt, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
TPL = (ROOT / 'scripts' / 'header.html').read_text().split('\n', 1)[1].rstrip('\n')
START, END = '<!-- site-header -->', '<!-- /site-header -->'


def _city_links(up):
    import json
    cities = sorted(c['name'] for c in json.loads((ROOT / 'scripts' / 'oh_cities.json').read_text()))
    slug = lambda n: re.sub(r'[^a-z0-9]+', '-', n.lower()).strip('-')
    return ''.join(f'<li><a href="{up}ohio/{slug(n)}.html">{n}</a></li>' for n in cities)


def render(up='', cur=None, main_h1=False, alerts_here=False, alerts_hash='alerts'):
    home = up or './'
    s = TPL
    s = s.replace('{{ALERTS_OPEN}}', '<button type="button" class="abtn hbtn" data-alerts>' if alerts_here else f'<a class="abtn hbtn" href="{home}#{alerts_hash}"' + (' target="_self"' if alerts_hash != "alerts" else "") + ">")
    s = s.replace('{{ALERTS_CLOSE}}', '</button>' if alerts_here else '</a>')
    s = s.replace('{{HTAG}}', 'h1' if main_h1 else 'p').replace(' class="{{HCLASS}}"', '' if main_h1 else ' class="hh"')
    s = s.replace('{{CITY_LINKS}}', _city_links(up))
    s = s.replace('{{HOME}}', home).replace('{{UP}}', up)
    for k in ('electric', 'gas', 'internet'):
        s = s.replace('{{CUR_%s}}' % k, ' aria-current="page"' if k == cur else '')
    assert '{{' not in s, 'unfilled placeholder in header.html'
    return f'{START}\n{s}\n{END}'


def inject(html, block):
    """Replace the header between the markers (or the first <header>…tabs </nav>)."""
    if START in html:
        a = html.index(START); b = html.index(END) + len(END)
    else:
        a = html.index('<header class="hA">'); b = html.index('</nav>', html.index('<nav class="tabs"')) + len('</nav>')
    return html[:a] + block + html[b:]


# ---------- every link opens in a new tab ----------
# Ken's rule (2026-12-21): all links open in a new tab. Exceptions, because a
# new tab there would break moving around the site: the Electric | Gas |
# Internet tab bar, the Ratebird logo (home) link, and same-page #jump links.
_TABS = re.compile(r'<nav class="tabs".*?</nav>', re.S)
_A = re.compile(r'<a\b([^>]*)>')


def link_is_exempt(attrs):
    href = re.search(r'href=\\?"([^"\\]*)', attrs)
    href = href.group(1) if href else ''
    # data-nx: "Check your other bills" links between Ratebird's own tabs stay in the
    # same tab, like the Electric|Gas|Internet tab bar (Ken 2026-12-21).
    # tel: links dial the phone; a new tab would only leave a blank page behind.
    return (not href or href.startswith(('#', 'tel:')) or 'data-nx' in attrs
            or re.search(r'class=\\?"(wml|wm)\b', attrs) is not None)


# ---------- cache busting ----------
# GitHub Pages lets browsers keep CSS/JS for 10 minutes, so a style change could show on some
# pages and not others (Ken saw the new Ohio outline but the old "bird" color, 2026-12-21).
# Every page passes through new_tabs(), so it also stamps these files with a hash of their content.
import hashlib
import site_url
_BUST = re.compile(r'((?:site|local)\.css|billscan\.js)(?:\?v=[0-9a-f]+)?(?=["\'])')


def _ver(name):
    f = ROOT / ('ohio/local.css' if name == 'local.css' else name)
    return hashlib.md5(f.read_bytes()).hexdigest()[:8] if f.exists() else ''


def bust(html):
    return _BUST.sub(lambda m: m.group(1) + (f'?v={_ver(m.group(1))}' if _ver(m.group(1)) else ''), html)


def is_own(attrs):
    """A link to one of our own pages. Ken 2027-01-02: these open in the same tab so Back works;
    supplier, utility, PUCO and every other outside link still opens a new tab."""
    href = re.search(r'href=\\?"([^"\\]*)', attrs)
    href = href.group(1) if href else ''
    if href.startswith('${'):
        return href.startswith('${up}')  # JS template: only our own ${up}... paths; ${o.url} etc. are suppliers
    return bool(href) and (href.startswith('https://getratebird.com') or not re.match(r'(?i)[a-z][a-z0-9+.-]*:|//', href))


def new_tabs(html):
    """Own-site links open in the same tab; every outside link gets target="_blank" rel="noopener"
    (and stamp CSS/JS versions)."""
    keep = {}

    def mask(m):
        keep[f'\0TABS{len(keep)}\0'] = m.group(0)
        return f'\0TABS{len(keep) - 1}\0'

    s = _TABS.sub(mask, html)

    def fix(m):
        attrs = m.group(1)
        if is_own(attrs):
            attrs = re.sub(r'\s+target=(\\?)"_blank\1"', '', attrs)
            attrs = re.sub(r'\s+rel=(\\?)"noopener\1"', '', attrs)
            return f'<a{attrs}>'
        if 'target=' in attrs or link_is_exempt(attrs):
            return m.group(0)
        q = '\\"' if '\\"' in attrs else '"'
        if 'rel=' not in attrs:
            attrs += f' rel={q}noopener{q}'
        return f'<a{attrs} target={q}_blank{q}>'

    s = _A.sub(fix, s)
    for k, v in keep.items():
        s = s.replace(k, v)
    return site_url.swap(bust(s))


# ---------- one shared footer ----------
# Ken 2026-12-22: consolidate the footer. City and utility pages are reached from the
# "Rates by city" menu in the header, the ohio/ hub and the sitemap, so the footer keeps
# only the essentials: a few links, where the data comes from, and one disclaimer line.
FOOT_START, FOOT_END = '<!-- site-footer -->', '<!-- /site-footer -->'
_FOOT_RE = re.compile(r'(?:<!-- site-footer -->\s*)?<footer\b.*?</footer>(?:\s*<!-- /site-footer -->)?', re.S)


# Ken 2027-01-01: "We should have an easy way for people to share the page/site too."
# One button style everywhere. Phones open the phone's own share sheet (texts, Facebook, Nextdoor, email...).
# Computers copy the link and offer email or Facebook. No share widgets or third-party scripts: plain links only.
# Shared links carry ?ref=share so GoatCounter can count visits that came from a share.
SHARE_ICON = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 16a3 3 0 0 0-2.4 1.2l-6.7-3.4a3 3 0 0 0 0-1.6l6.7-3.4A3 3 0 1 0 15 7'
              'l-6.7 3.4a3 3 0 1 0 0 3.2L15 17a3 3 0 1 0 3-1Z" fill="currentColor"/></svg>')


def share_button(kind, label):
    return (f'<button type="button" class="shareb" data-share="{kind}">{SHARE_ICON}{label}</button>'
            ' <span class="small shmsg" aria-live="polite"></span>')


SHARE_JS = """<script>document.addEventListener('click',async e=>{const b=e.target.closest('[data-share]');if(!b)return;
const site=b.dataset.share==='site',c=document.querySelector('link[rel=canonical]'),base=site?'https://getratebird.com/':(c?c.href:location.href.split(/[?#]/)[0]),
url=base+'?ref=share',title=site?'Ratebird':document.title.replace(/ \\| Ratebird$/,''),
text=site?'Free Ohio electric, gas and internet price checker. See if you are overpaying.':'Free Ohio price check from Ratebird',msg=b.parentNode.querySelector('.shmsg');
const gc=window.goatcounter;if(gc&&gc.count)gc.count({path:'share-'+(site?'site':'page')+location.pathname,title:'Share',event:true});
if(navigator.share){try{await navigator.share({title,text,url});return}catch(x){if(x&&x.name==='AbortError')return}}
let ok=false;try{await navigator.clipboard.writeText(url);ok=true}catch(_){}
const enc=encodeURIComponent;msg.innerHTML=(ok?'Link copied. ':'')+'Share by <a href="mailto:?subject='+enc(title)+'&body='+enc(text+' '+url)+'" rel="noopener" target="_blank">email</a> or <a href="https://www.facebook.com/sharer/sharer.php?u='+enc(url)+'" rel="noopener" target="_blank">Facebook</a>'+(ok?'':', or copy: '+url.replace(/&/g,'&amp;').replace(/</g,'&lt;'))+'.'});</script>"""


def footer(up='', data=''):
    links = [('about.html', 'About'), ('how-we-rank.html', 'How we rank'), ('terms.html#money', "Why it's free"),
             ('privacy.html', 'Privacy'), ('terms.html', 'Terms')]
    nav = ''.join(f'<a href="{up}{h}">{t}</a>' for h, t in links)
    nav += '<a href="mailto:hello@getratebird.com" rel="noopener" target="_blank">Email us</a>'
    data = data or "Electric and gas prices from PUCO's Apples to Apples charts. Internet providers from the FCC National Broadband Map."
    return (f'{FOOT_START}\n<footer class="sf"><div class="wrap">\n'
            f'<p class="fshare">{share_button("site", "Share Ratebird")}</p>\n'
            f'<nav class="fnav" aria-label="Footer">{nav}</nav>\n'
            f'<p>{data}</p>\n'
            "<p>Estimates only. Confirm the price and terms on the supplier's or provider's site before you switch. "
            "Ratebird is independent. It is not a supplier or broker and is not affiliated with PUCO, the FCC, or any utility, supplier or provider.</p>\n"
            f'<p class="fcopy">© {_dt.date.today().year} Ratebird · Beta</p>\n</div></footer>\n{SHARE_JS}\n{FOOT_END}')


def inject_footer(html, block):
    assert _FOOT_RE.search(html), 'no <footer> to replace'
    return _FOOT_RE.sub(lambda m: block, html, count=1)
