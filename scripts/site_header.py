"""Render the one shared header (scripts/header.html) for any page.

Every page gets the same header and bill tabs; only the links' depth,
which tab is current, and whether the alerts button opens the form
on this page or links to it, change.
"""
import pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
TPL = (ROOT / 'scripts' / 'header.html').read_text().split('\n', 1)[1].rstrip('\n')
START, END = '<!-- site-header -->', '<!-- /site-header -->'


def render(up='', cur=None, main_h1=False, alerts_here=False):
    home = up or './'
    s = TPL
    s = s.replace('{{ALERTS_OPEN}}', '<button type="button" class="abtn hbtn" data-alerts>' if alerts_here else f'<a class="abtn hbtn" href="{home}#alerts">')
    s = s.replace('{{ALERTS_CLOSE}}', '</button>' if alerts_here else '</a>')
    s = s.replace('{{HTAG}}', 'h1' if main_h1 else 'p').replace(' class="{{HCLASS}}"', '' if main_h1 else ' class="hh"')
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
