"""Tell Bing (and Yandex, Seznam, Naver: every IndexNow engine shares pings) which pages changed.

Run after a deploy. Sends only sitemap pages whose VISIBLE text changed since the last send
(dates like "Updated January 2, 2027" don't count), waits until the new version is live,
then POSTs once to api.indexnow.org. Never fails the job: problems are logged as warnings.

State: the git tag `indexnow-sent` marks the last commit we told IndexNow about.
Search lead 2027-01-02; docs https://www.indexnow.org/documentation
"""
import glob, hashlib, html, json, os, re, subprocess, sys, time, urllib.request, urllib.error

HOST = 'getratebird.com'
BASE = f'https://{HOST}/'
TAG = 'indexnow-sent'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONTHS = 'January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec'
DATE = re.compile(rf'\b(?:{MONTHS})\.? \d{{1,2}}(?:, \d{{4}})?\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}/\d{{1,2}}/\d{{2,4}}\b|\b(?:today|yesterday)\b', re.I)


def warn(msg):
    print(f'::warning::IndexNow: {msg}')


def git(*a):
    return subprocess.run(['git', *a], cwd=ROOT, capture_output=True, text=True)


def visible(page_html):
    """What a reader sees: no scripts, styles, tags or dates."""
    t = re.sub(r'(?is)<(script|style|noscript)\b.*?</\1>', ' ', page_html)
    t = re.sub(r'(?s)<!--.*?-->', ' ', t)
    t = html.unescape(re.sub(r'<[^>]+>', ' ', t))
    t = DATE.sub(' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def digest(page_html):
    return hashlib.sha256(visible(page_html).encode()).hexdigest()


def key():
    for f in glob.glob(os.path.join(ROOT, '*.txt')):
        k = os.path.basename(f)[:-4]
        if re.fullmatch(r'[A-Za-z0-9-]{8,128}', k) and open(f).read().strip() == k:
            return k
    return None


def sitemap_paths():
    xml = open(os.path.join(ROOT, 'sitemap.xml')).read()
    out = {}
    for u in re.findall(r'<loc>([^<]+)</loc>', xml):
        p = u[len(BASE):] if u.startswith(BASE) else None
        if p is None:
            continue
        f = p or 'index.html'
        if f.endswith('/'):
            f += 'index.html'
        out[f] = u
    return out


def changed(base, pages):
    """Sitemap URLs whose visible text differs between base and HEAD (all of them if base is unknown)."""
    if base is None:
        return list(pages.values())
    names = set(git('diff', '--name-only', base, 'HEAD', '--', '*.html').stdout.split())
    out = []
    for f in sorted(names & set(pages)):
        old = git('show', f'{base}:{f}')
        new_path = os.path.join(ROOT, f)
        if not os.path.exists(new_path):
            continue
        if old.returncode != 0 or digest(old.stdout) != digest(open(new_path).read()):
            out.append(pages[f])
    return out


def fetch(url, timeout=20):
    req = urllib.request.Request(url + ('&' if '?' in url else '?') + f'indexnow={int(time.time())}',
                                 headers={'User-Agent': 'ratebird-indexnow', 'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode('utf-8', 'replace')


def live(k, url, want, tries=20, wait=30):
    """True once the key file and the new version of one changed page are being served."""
    f = next(fp for fp, u in sitemap_paths().items() if u == url)
    for i in range(tries):
        try:
            s1, body = fetch(f'{BASE}{k}.txt')
            s2, page = fetch(url)
            if s1 == 200 and body.strip() == k and s2 == 200 and digest(page) == want:
                return True
        except Exception as e:  # noqa: BLE001 - keep waiting; GitHub Pages can take a few minutes
            print(f'waiting for deploy ({e.__class__.__name__})')
        time.sleep(wait)
    return False


def main():
    dry = '--dry-run' in sys.argv
    k = key()
    if not k:
        warn('no key file (<key>.txt holding only the key) at the site root; nothing sent')
        return
    git('fetch', '--quiet', '--tags', '--force', 'origin')
    base = git('rev-parse', '--verify', '--quiet', TAG).stdout.strip() or None
    if base and git('merge-base', '--is-ancestor', base, 'HEAD').returncode != 0:
        base = None
    if base is None:
        base = git('rev-parse', '--verify', '--quiet', 'HEAD~1').stdout.strip() or None
    pages = sitemap_paths()
    urls = changed(base, pages)
    print(f'{len(urls)} page(s) with changed content since {base[:7] if base else "the start"}:', *urls, sep='\n  ')
    if dry:
        return
    if urls:
        probe = urls[0]
        f = next(fp for fp, u in pages.items() if u == probe)
        if not live(k, probe, digest(open(os.path.join(ROOT, f)).read())):
            warn(f'the new version of {probe} (or the key file) was not live after 10 minutes; will retry with the next deploy')
            return
        body = json.dumps({'host': HOST, 'key': k, 'keyLocation': f'{BASE}{k}.txt', 'urlList': urls}).encode()
        req = urllib.request.Request('https://api.indexnow.org/indexnow', data=body, method='POST',
                                     headers={'Content-Type': 'application/json; charset=utf-8'})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception as e:  # noqa: BLE001
            warn(f'could not reach api.indexnow.org ({e}); will retry with the next deploy')
            return
        if status not in (200, 202):
            warn(f'api.indexnow.org answered {status} (422 = URLs not on {HOST} or key mismatch, 429 = too many); will retry with the next deploy')
            return
        print(f'IndexNow accepted {len(urls)} URL(s) (HTTP {status}).')
    r = git('tag', '-f', TAG, 'HEAD')
    p = git('push', '--quiet', '--force', 'origin', f'refs/tags/{TAG}')
    if r.returncode or p.returncode:
        warn(f'could not move the {TAG} tag: {p.stderr.strip()}')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:  # noqa: BLE001 - never fail the deploy
        warn(f'unexpected error: {e}')
