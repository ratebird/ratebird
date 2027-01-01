"""Draw a small locator map (inline SVG) for one Ohio city: Ohio outline plus the city's real boundary.
Data: US Census Bureau cartographic boundary files (public domain):
  https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_39_place_500k.zip
  https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_5m.zip
Needs: pip install pyshp. Use: python city_map.py <folder with both unzipped> "Cleveland" > cleveland.svg
No tiles, no outside requests, no cookies."""
import sys, math, shapefile

def rings(shape):
    p = list(shape.parts) + [len(shape.points)]
    return [shape.points[a:b] for a, b in zip(p, p[1:])]

def find(path, test):
    r = shapefile.Reader(path)
    return [s.shape for s in r.iterShapeRecords() if test(s.record.as_dict())]

def main(folder, city):
    st = find(f'{folder}/cb_2024_us_state_5m/cb_2024_us_state_5m', lambda d: d['STUSPS'] == 'OH')[0]
    ct = find(f'{folder}/cb_2024_39_place_500k/cb_2024_39_place_500k', lambda d: d['NAME'] == city and d['LSAD'] == '25')
    if len(ct) != 1:
        sys.exit(f'{city}: {len(ct)} matches')
    ct = ct[0]
    x0, y0, x1, y1 = st.bbox
    k = math.cos(math.radians((y0 + y1) / 2))
    W = 260; s = (W - 12) / ((x1 - x0) * k); H = round((y1 - y0) * s + 12)
    def path(sh, tol):
        out = ''
        for r in rings(sh):
            pts = []
            for x, y in r:
                q = ((x - x0) * k * s + 6, (y1 - y) * s + 6)
                if not pts or math.dist(pts[-1], q) >= tol:
                    pts.append(q)
            if len(pts) > 2:
                out += 'M' + 'L'.join(f'{a:.1f} {b:.1f}' for a, b in pts) + 'Z'
        return out
    bx = ct.bbox
    cx = ((bx[0] + bx[2]) / 2 - x0) * k * s + 6; cy = (y1 - (bx[1] + bx[3]) / 2) * s + 6
    half = len(city) * 4.4  # keep the label inside the state
    lx = min(max(cx, 14 + half), W - 20 - half); ly = cy + 24 if cy < H * .6 else cy - 12
    print(f'<svg class="citymap" viewBox="0 0 {W} {H}" role="img" aria-label="Map of Ohio showing where {city} is" xmlns="http://www.w3.org/2000/svg">'
          f'<path d="{path(st, .8)}" fill="#E8F0F8" stroke="#2B76BD" stroke-width="1.5"/>'
          f'<path d="{path(ct, .2)}" fill="#E63946" fill-rule="evenodd"/>'
          f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="#E63946" stroke="#fff" stroke-width="1.5"/>'
          f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="inherit" font-size="15" font-weight="700" fill="#2C3A47" stroke="#E8F0F8" stroke-width="4" paint-order="stroke">{city}</text></svg>')

main(*sys.argv[1:3])
