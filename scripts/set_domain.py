"""Switch Ratebird to its own domain (or back).

    python scripts/set_domain.py getratebird.com   # writes CNAME + robots.txt
    python scripts/set_domain.py --remove          # back to ratebird.github.io/ratebird/

Then rebuild (python scripts/build_pages.py && python scripts/build_local.py), or just
push: the "Rebuild generated pages" job does it. See DOMAIN.md for the DNS steps.
"""
import pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if sys.argv[1] == '--remove':
        for n in ('CNAME', 'robots.txt'):
            (ROOT / n).unlink(missing_ok=True)
        print('Removed CNAME and robots.txt')
        return
    d = sys.argv[1].lower().removeprefix('https://').removeprefix('http://').strip('/')
    if '.' not in d or '/' in d:
        sys.exit(f'Not a domain: {d}')
    (ROOT / 'CNAME').write_text(d + '\n')
    # robots.txt only works at a domain's root, which we have now.
    (ROOT / 'robots.txt').write_text(f'User-agent: *\nAllow: /\n\nSitemap: https://{d}/sitemap.xml\n')
    print(f'Wrote CNAME ({d}) and robots.txt')


if __name__ == '__main__':
    main()
