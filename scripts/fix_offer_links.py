"""Make sure every supplier sign-up link in data.json opens a real page.

PUCO's chart sometimes lists links that are dead (404), have a bad
security certificate, or don't answer. For each one:
  - if it works (or the site just blocks robots with 401/403/429), keep it
  - else, if the supplier's home page works, link to that instead
  - else, drop the link so the site shows the supplier's phone number

Runs on GitHub after the daily refresh.
    python scripts/fix_offer_links.py data.json          # fix in place
    python scripts/fix_offer_links.py --dry data.json    # only report
"""
import concurrent.futures as cf, json, ssl, sys, urllib.error, urllib.parse, urllib.request

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
      'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8', 'Accept-Language': 'en-US,en;q=0.9'}
CTX = ssl.create_default_context()


def ok(u):
    for method in ('HEAD', 'GET'):
        try:
            urllib.request.urlopen(urllib.request.Request(u, method=method, headers=UA), timeout=20, context=CTX)
            return True
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                return True  # site is up but blocks robots; works in a browser
            if method == 'GET':
                return False
        except Exception:  # noqa: BLE001  (bad certificate, timeout, no answer)
            if method == 'GET':
                return False
    return False


def homes(u):
    """Home pages to try, main site first: www.example.com, example.com, then the link's own host."""
    host = urllib.parse.urlsplit(u).netloc.lower()
    if not host:
        return []
    base = '.'.join(host.split('.')[-2:])
    out = []
    for h in (f'www.{base}', base, host):
        if f'https://{h}/' not in out:
            out.append(f'https://{h}/')
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry' in sys.argv
    path = args[0] if args else 'data.json'
    raw = open(path).read()
    data = json.loads(raw)
    urls = sorted({o['url'] for u in data['utilities'] for o in u['offers'] if o.get('url')})
    with cf.ThreadPoolExecutor(16) as ex:
        good = dict(zip(urls, ex.map(ok, urls)))
    bad = [u for u in urls if not good[u]]
    cands = sorted({h for u in bad for h in homes(u)})
    with cf.ThreadPoolExecutor(16) as ex:
        hgood = dict(zip(cands, ex.map(ok, cands)))
    fixed = {u: next((h for h in homes(u) if hgood.get(h)), '') for u in bad}
    n = 0
    for ut in data['utilities']:
        for o in ut['offers']:
            if o.get('url') in fixed:
                o['url'] = fixed[o['url']]
                n += 1
    for u, f in fixed.items():
        print(f'{u}\n   -> {f or "no working link, phone number shown instead"}')
    print(f'{len(urls)} links checked, {len(bad)} dead, {n} offers changed')
    if not dry and n:
        compact = not raw.lstrip().startswith('{\n')
        open(path, 'w').write(json.dumps(data, **({'separators': (',', ':')} if compact else {'indent': 1})))


if __name__ == '__main__':
    main()
