"""The site's public address, in one place.

Until a custom domain is set up the site lives at https://ratebird.github.io/ratebird/.
Once the repo has a CNAME file (GitHub Pages writes it when a custom domain is added
in Settings > Pages, or run scripts/set_domain.py), every page, the sitemap, the
alert emails and the link checker use https://<that domain>/ instead.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
GITHUB_BASE = 'https://ratebird.github.io/ratebird/'


def domain():
    f = ROOT / 'CNAME'
    d = f.read_text().strip().splitlines()[0].strip() if f.exists() and f.read_text().strip() else ''
    return d.removeprefix('https://').removeprefix('http://').strip('/')


def base():
    d = domain()
    return f'https://{d}/' if d else GITHUB_BASE


def swap(text):
    """Point any address written for the old GitHub URL at the current one."""
    b = base()
    return text if b == GITHUB_BASE else text.replace(GITHUB_BASE, b)
