"""Keep a small daily price history for every utility.

Reads data.json and adds today's numbers to history.json:
  {"<utility name>": [[date, standard_price, lowest_fixed_6mo, median_fixed], ...]}
"Lowest fixed" uses the same rule as the site's "Lowest fixed offer" box:
fixed price, 6+ months, no teaser price, no monthly fee, no gas + electric bundle required.

    python scripts/history.py data.json history.json
"""
import json, pathlib, statistics, sys


def safe(o):
    return 'fixed' in o['t'].lower() and (o.get('term') or 0) >= 6 and not o.get('intro') and not o.get('fee') and not o.get('bundle')


def point(u, date):
    fx = sorted(o['p'] for o in u['offers'] if safe(o))
    return [date, u.get('def'), fx[0] if fx else None, round(statistics.median(fx), 4) if fx else None]


def add(hist, data):
    date = data['updated'][:10]
    for u in data['utilities']:
        rows = hist.setdefault(u['name'], [])
        rows[:] = [r for r in rows if r[0] != date]
        rows.append(point(u, date))
        rows.sort(key=lambda r: r[0])
    return hist


def main(data_path='data.json', hist_path='history.json'):
    hp = pathlib.Path(hist_path)
    hist = json.loads(hp.read_text()) if hp.exists() else {}
    add(hist, json.loads(pathlib.Path(data_path).read_text()))
    hp.write_text(json.dumps(hist, separators=(',', ':')))
    print('history days:', max((len(v) for v in hist.values()), default=0))


if __name__ == '__main__':
    main(*sys.argv[1:])
