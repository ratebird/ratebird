"""Build zips.json: Ohio ZIP code -> likely electric and gas utilities.

Electric: PUCO certified electric service areas (public ArcGIS layer, saved as esa.json)
  https://tims.dot.state.oh.us/ags/rest/services/Boundaries/PUCO_Electric_Service_Areas/MapServer/0
  intersected with Census 2020 ZCTA shapes (cb_2020_us_zcta520_500k, unzipped into zcta/).
  A utility is listed for a ZIP if it covers at least 10% of the ZIP's land; "c" marks ZIPs where
  co-ops or areas outside the big utilities cover at least 10%.
Gas: no ZIP-level source exists. ZIP -> county from the Census 2020 ZCTA-county relationship file
  https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt
  and county -> large gas utility from PUCO's "Natural Gas Distribution Service Providers" map
  (as of Nov 13, 2026). Gas results are candidates; split ZIPs show every candidate.

Usage: python3 scripts/build_zips.py <dir with esa.json, zcta/, and the Census relationship file>  (needs shapely, pyshp)
"""
import csv, json, os, sys, collections
import shapefile
from shapely.geometry import shape
from shapely.strtree import STRtree

src = sys.argv[1]
ELEC = {"AEP Ohio": "Ohio Power (AEP Ohio)", "Ohio Edison": "Ohio Edison (FirstEnergy)",
        "The Illuminating Company": "The Illuminating Company (FirstEnergy)",
        "Toledo Edison": "Toledo Edison (FirstEnergy)",
        "Duke Energy Ohio": "Duke Energy Ohio", "AES Ohio": "AES Ohio"}
G = {"C": "Columbia Gas of Ohio", "E": "Enbridge Gas Ohio (formerly Dominion)",
     "D": "Duke Energy Ohio (gas)", "N": "National Fuel (formerly CenterPoint)"}  # PUCO map's NFG = former CenterPoint Ohio
# County -> large gas utilities on PUCO's map, the main one first where known (Cleveland and Akron are Enbridge) ("" = only small companies, co-ops or municipal systems)
COUNTY_GAS = dict(x.split(":") for x in """Adams:D Allen:CE Ashland:CE Ashtabula:E Athens:CE Auglaize:EN Belmont:CE Brown:D
Butler:D Carroll:CE Champaign:CN Clark:CN Clermont:D Clinton:DN Columbiana:CE Coshocton:CE Crawford: Cuyahoga:EC Darke:N
Defiance: Delaware:C Erie:CE Fairfield:C Fayette:N Franklin:C Fulton:E Gallia:C Geauga:E Greene:CN Guernsey:C Hamilton:D
Hancock:CE Hardin:CE Harrison:CE Henry: Highland:N Hocking:C Holmes:CE Huron:C Jackson:C Jefferson:C Knox:CE Lake:E
Lawrence:C Licking:C Logan:CN Lorain:CE Lucas:C Madison:CN Mahoning:E Marion:C Medina:CE Meigs:C Mercer:EN Miami:N
Monroe:CE Montgomery:N Morgan:C Morrow:C Muskingum:C Noble:C Ottawa:C Paulding:E Perry:C Pickaway:C Pike: Portage:E
Preble:N Putnam:E Richland:C Ross:C Sandusky:C Scioto:C Seneca:C Shelby:EN Stark:E Summit:EC Trumbull:E Tuscarawas:CE
Union:C Van_Wert:E Vinton:C Warren:DN Washington:CE Wayne:CE Williams: Wood:CE Wyandot:C""".split())
assert len(COUNTY_GAS) == 88

out = collections.defaultdict(lambda: {"e": [], "g": []})
coop = set()
share = collections.defaultdict(dict)
with open(os.path.join(src, "tab20_zcta520_county20_natl.txt"), encoding="utf-8-sig") as f:
    for r in csv.DictReader(f, delimiter="|"):
        z, geo = r["GEOID_ZCTA5_20"], r["GEOID_COUNTY_20"]
        if not z or not geo.startswith("39"): continue
        c = r["NAMELSAD_COUNTY_20"].replace(" County", "").replace(" ", "_")
        share[z][c] = share[z].get(c, 0) + int(r["AREALAND_PART"] or 0)
for z, cs in share.items():
    tot = sum(cs.values()) or 1
    for c, a in sorted(cs.items(), key=lambda x: -x[1]):
        if a / tot < 0.10: continue  # ignore slivers of a neighbouring county
        for k in COUNTY_GAS[c]:
            if G[k] not in out[z]["g"]: out[z]["g"].append(G[k])
# Electric: share of each ZIP's area inside each PUCO service area
areas = [(f["properties"]["COMPANY_NAME"], shape(f["geometry"]).buffer(0))
         for f in json.load(open(os.path.join(src, "esa.json")))["features"]]
tree = STRtree([g for _, g in areas])
rd = shapefile.Reader(os.path.join(src, "zcta", "cb_2020_us_zcta520_500k"))
fi = [f[0] for f in rd.fields[1:]].index("ZCTA5CE20")
for sr in rd.iterShapeRecords():
    z = sr.record[fi]
    if z not in share: continue  # Ohio ZCTAs only
    zg = shape(sr.shape.__geo_interface__).buffer(0)
    tot = zg.area or 1
    by = collections.Counter()
    for i in tree.query(zg):
        n, g = areas[i]
        by[n] += zg.intersection(g).area / tot
    for n, f in by.most_common():
        if f >= 0.10 and n in ELEC and ELEC[n] not in out[z]["e"]:
            out[z]["e"].append(ELEC[n])
    other = 1 - sum(f for n, f in by.items() if n in ELEC)
    if other >= 0.10: coop.add(z)
for z in coop:
    out[z]["c"] = 1
res = {z: {k: v for k, v in d.items() if v} for z, d in sorted(out.items())}
json.dump(res, open("zips.json", "w"), separators=(",", ":"))
print(len(res), "ZIPs;", sum(len(d.get("e", [])) > 1 for d in res.values()), "split electric;",
      sum(len(d.get("g", [])) > 1 for d in res.values()), "split gas")
