#!/usr/bin/env python3
"""Prints the <script type="importmap"> block for index.html. Run from web/ after (re-)vendoring Dawarich files:
   python3 dw/gen_importmap.py            (prints to stdout; paste between the importmap markers in index.html)
Dawarich's modules import each other without file extensions ("./base_layer", "maps_maplibre/utils/x", "i18n", "maplibre-gl");
a browser needs the exact URL, so every vendored module is listed under both spellings. Nothing here is fetched from the net."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
m = {"maplibre-gl": "./dw/adapter/maplibre-gl.js", "i18n": "./dw/i18n.js", "h3-js": "./dw/vendor/h3-js.js"}
root = os.path.join(HERE, "maps_maplibre")
for d, _, fs in os.walk(root):
    for f in sorted(fs):
        if not f.endswith(".js"): continue
        rel = os.path.relpath(os.path.join(d, f), root)[:-3]
        m["maps_maplibre/" + rel] = "./dw/maps_maplibre/" + rel + ".js"      # bare specifier
        m["./dw/maps_maplibre/" + rel] = "./dw/maps_maplibre/" + rel + ".js"  # relative import, resolved to a URL without .js
print('<script type="importmap">\n' + json.dumps({"imports": dict(sorted(m.items()))}, indent=1) + '\n</script>')
