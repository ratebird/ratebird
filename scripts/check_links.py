"""Check every link and button target on the site.

Internal: every href/src in every page must point to a file that
exists, and every #anchor must exist on the target page.
External (with --external): every outside link in the pages, plus
every supplier sign-up link in data.json and provider link in
internet.json, must answer with a non-error status.

    python scripts/check_links.py            # internal only, no network
    python scripts/check_links.py --external # also check outside sites

Writes a Markdown report to stdout (and to $GITHUB_STEP_SUMMARY when
set). Exits 1 if an internal link is broken.
"""
import concurrent.futures as cf
import sys as _sys
_sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
import site_header
import html.parser, json, os, pathlib, re, sys, urllib.parse, urllib.request, ssl

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {'.git', '.github', 'scripts'}
import site_url
SITE = site_url.base()
UA = 'Mozilla/5.0 (compatible; RatebirdLinkCheck/1.0; +' + SITE + ')'


class P(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.ids = [], set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get('id'):
            self.ids.add(a['id'])
        if tag == 'a' and a.get('name'):
            self.ids.add(a['name'])
        for k in ('href', 'src'):
            v = a.get(k)
            if v and not (tag == 'link' and a.get('rel') in ('preconnect', 'canonical')) and tag not in ('meta', 'base'):
                self.links.append((tag, v))


def pages():
    for f in sorted(ROOT.rglob('*.html')):
        if not SKIP_DIRS & set(f.relative_to(ROOT).parts):
            yield f


def parse(f):
    p = P()
    p.feed(f.read_text())
    # links built inside page scripts: href="..." in template strings
    for v in re.findall(r'href="([^"$`{}]+)"', re.sub(r'<base\b[^>]*>', '', f.read_text())):
        if (('a', v)) not in p.links:
            p.links.append(('a', v))
    return p


def main():
    ext = '--external' in sys.argv
    parsed = {f: parse(f) for f in pages()}
    bad, outside = [], {}
    for f, p in parsed.items():
        rel = f.relative_to(ROOT).as_posix()
        for tag, v in p.links:
            if v.startswith(('mailto:', 'tel:', 'javascript:', 'data:')):
                continue
            if v.startswith(SITE):
                v = os.path.relpath(ROOT / v[len(SITE):].split('#')[0].split('?')[0], f.parent) + (('#' + v.split('#', 1)[1]) if '#' in v else '')
                if v.endswith('/.') or v == '.':
                    v = v[:-1] or './'
            elif v.startswith(('http://', 'https://')):
                outside.setdefault(v, set()).add(rel)
                continue
            if v.startswith('//'):
                outside.setdefault('https:' + v, set()).add(rel)
                continue
            path, _, frag = v.partition('#')
            path = path.split('?')[0]
            target = (f.parent / path).resolve() if path else f
            if target.is_dir():
                target = target / 'index.html'
            if not target.exists():
                bad.append(f'{rel}: `{v}` points to a missing file')
                continue
            if frag and target.suffix == '.html':
                tp = parsed.get(target) or parse(target)
                if frag not in tp.ids:
                    bad.append(f'{rel}: `{v}` points to a missing section #{frag}')
    # Ken 2027-01-02: links to our own pages open in the same tab (Back works); outside links open a new tab.
    for f in parsed:
        rel = f.relative_to(ROOT).as_posix()
        for t in re.findall(r'<a\b[^>]*>', site_header._TABS.sub('', f.read_text())):
            at = t[2:-1]
            if site_header.is_own(at):
                if '_blank' in at:
                    bad.append(f'{rel}: link to our own page `{t[:90]}` opens a new tab (Ken 2027-01-02: same tab, so Back works)')
            elif 'target=' not in t and not site_header.link_is_exempt(at):
                bad.append(f'{rel}: outside link `{t[:90]}` does not open in a new tab')
    data = json.loads((ROOT / 'data.json').read_text())
    for u in data['utilities']:
        for o in u['offers']:
            if o.get('url') and not re.match(r'(?i)^https?://', o['url']):
                bad.append(f"data.json: {u['name']} / {o['s']} sign-up link `{o['url']}` has no https:// and would open a page on our own site")
    out = [f'## Internal links\n\nChecked {sum(len(p.links) for p in parsed.values())} links on {len(parsed)} pages.\n']
    out += [f'- ❌ {b}' for b in sorted(set(bad))] or ['- ✅ All internal links work.']
    if ext:
        data = json.loads((ROOT / 'data.json').read_text())
        for u in data['utilities']:
            for o in u['offers']:
                if o.get('url'):
                    outside.setdefault(o['url'], set()).add(f"data.json: {u['name']} / {o['s']}")
        net = json.loads((ROOT / 'internet.json').read_text())
        for p in net['providers']:
            if p.get('url'):
                outside.setdefault(p['url'], set()).add(f"internet.json: {p['name']}")
        skip = re.compile(r'fonts\.(googleapis|gstatic)\.com|gc\.zgo\.at|goatcounter\.com/count|schema\.org')
        urls = [u for u in outside if not skip.search(u)]
        ctx = ssl.create_default_context()

        def check(u):
            for method in ('HEAD', 'GET'):
                try:
                    r = urllib.request.urlopen(urllib.request.Request(u, method=method, headers={'User-Agent': UA, 'Accept': 'text/html,*/*'}), timeout=20, context=ctx)
                    return u, r.status, r.geturl()
                except urllib.error.HTTPError as e:
                    if method == 'GET' or e.code not in (403, 405, 404, 400, 429, 500, 501, 503):
                        return u, e.code, ''
                except Exception as e:  # noqa: BLE001
                    if method == 'GET':
                        return u, type(e).__name__ + ': ' + str(e)[:80], ''
            return u, 'unknown', ''

        with cf.ThreadPoolExecutor(16) as ex:
            res = list(ex.map(check, sorted(urls)))
        broken = [(u, s, f) for u, s, f in res if not (isinstance(s, int) and s < 400)]
        blocked = [(u, s) for u, s, _ in broken if s in (401, 403, 429)]
        dead = [(u, s) for u, s, _ in broken if s not in (401, 403, 429)]
        moved = [(u, f) for u, s, f in res if isinstance(s, int) and s < 400 and f and urllib.parse.urlsplit(f).netloc.lower().removeprefix('www.') != urllib.parse.urlsplit(u).netloc.lower().removeprefix('www.')]
        out.append(f'\n## Outside links\n\nChecked {len(res)} unique outside links (pages, supplier sign-up links, provider links).\n')
        out += [f'- ❌ `{s}` {u} (used on: {", ".join(sorted(outside[u])[:3])})' for u, s in dead] or ['- ✅ No dead outside links.']
        if blocked:
            out.append('\nThese sites refused our checker (they often block robots but work in a browser):\n')
            out += [f'- ⚠️ `{s}` {u} (used on: {", ".join(sorted(outside[u])[:2])})' for u, s in blocked]
        if moved:
            out.append('\nThese links now land on a different website:\n')
            out += [f'- ↪️ {u} → {f} (used on: {", ".join(sorted(outside[u])[:2])})' for u, f in moved]
    report = '\n'.join(out) + '\n'
    print(report)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as fh:
            fh.write(report)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
