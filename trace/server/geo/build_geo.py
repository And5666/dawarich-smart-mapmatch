"""One-off: shrink the downloads into countries.json + cities.csv (plain json/csv/zipfile only), then gzip them.

    python3 -I build_geo.py <ne_50m_admin_0_countries.geojson> <cities15000.zip> <out dir>
    gzip -9 -n <out dir>/countries.json <out dir>/cities.csv
"""
import csv, io, json, sys, zipfile


def dp(pts, tol):
    if len(pts) < 4:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        n = dx * dx + dy * dy
        best, bi = -1.0, a
        for i in range(a + 1, b):
            x, y = pts[i]
            if n == 0:
                d = (x - x1) ** 2 + (y - y1) ** 2
            else:
                t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / n))
                d = (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2
            if d > best:
                best, bi = d, i
        if best > tol * tol:
            keep[bi] = True
            stack += [(a, bi), (bi, b)]
    return [p for p, k in zip(pts, keep) if k]


def main(gj, zp, out):
    data = json.load(open(gj, encoding="utf-8"))
    res = []
    for f in data["features"]:
        p = f["properties"]
        code = p.get("ISO_A2_EH") or p.get("ISO_A2")
        if not code or code == "-99":
            code = (p.get("ADM0_A3") or "??")[:3]
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        outp = []
        for poly in polys:
            rings = []
            for ring in poly:
                r = dp([(x, y) for x, y in ring], 0.01)
                if len(r) >= 4:
                    rings.append([[round(x, 3), round(y, 3)] for x, y in r])
            if rings and len(rings[0]) >= 4:
                outp.append(rings)
        res.append({"code": code, "name": p.get("NAME") or p.get("ADMIN"), "polys": outp})
    json.dump(res, open(out + "/countries.json", "w"), separators=(",", ":"), ensure_ascii=False)
    z = zipfile.ZipFile(zp)
    rows = z.read("cities15000.txt").decode("utf-8").splitlines()
    with open(out + "/cities.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "country", "lat", "lon", "population"])
        for ln in rows:
            c = ln.split("\t")
            if len(c) > 14:
                w.writerow([c[1], c[8], c[4], c[5], c[14]])
    print(len(res), "countries", len(rows), "cities")


main(*sys.argv[1:4])
