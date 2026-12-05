"""Maps work in browsers without WebGL.

Every page that shows a map makes it through web/shell/maplib.js: a real WebGL check, and a fallback to the 2D map
(web/shell/map2d.js: Leaflet + protomaps-leaflet on the same PMTiles basemap, the page's layers drawn from the same
MapLibre layer definitions) when WebGL is missing or MapLibre fails to start. A page that called `new maplibregl.Map`
itself showed an empty box and a console error in such a browser."""
import os
import re
import shutil
import subprocess

import pytest

WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))
SKIP_DIRS = {"lib", "vendor", "node_modules"}
GL_CTOR = re.compile(r"\bnew\s+[A-Za-z_$][\w$]*(?:\.[\w$]+)*\.Map\s*\(")       # new maplibregl.Map( / new L.Map( / new this.L.Map(
MAP_CALL = re.compile(r"(?:\bmap|this\.map|mm\.map|MAP\.map)\.([a-zA-Z]\w*)\(")
JS_MAP_METHODS = {"get", "set", "has", "delete", "clear", "keys", "values", "entries", "forEach"}   # `map` is also a JS Map in places


def _js_files():
    for root, dirs, files in os.walk(WEB):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith((".js", ".mjs")):
                p = os.path.join(root, f)
                yield os.path.relpath(p, WEB), open(p, encoding="utf-8").read()


def test_no_page_builds_a_maplibre_map_directly():
    direct = [rel for rel, src in _js_files() if rel != "shell/maplib.js" and GL_CTOR.search(src)]
    assert not direct, "make maps with newMap() from /shell/maplib.js (2D when WebGL is missing): %s" % direct


def test_every_map_maker_uses_the_shared_webgl_check():
    makers = {rel for rel, src in _js_files() if re.search(r"\bnewMap\(", src) and rel != "shell/maplib.js"}
    # the scan sees the map pages at all
    assert {"trace.js", "data/kit/minimap.js", "trips/tripmap.js", "matcher/matchmap.js"} <= makers, makers
    for rel, src in _js_files():
        if rel in makers:
            assert "from '/shell/maplib.js'" in src, rel
        if "import('/lib/maplibre-gl.js')" in src:            # loads MapLibre: must ask first whether WebGL is there
            assert "hasWebGL()" in src and "load2D()" in src, rel


def test_maplib_checks_a_real_webgl_context_and_loads_2d_lazily():
    src = open(os.path.join(WEB, "shell", "maplib.js"), encoding="utf-8").read()
    assert "getContext('webgl2')" in src and "getContext('webgl')" in src
    assert re.search(r"try\s*\{\s*return new lib\.Map\(opts\)", src), "a MapLibre that throws must fall back to 2D"
    loads = re.findall(r"script\('(/lib/[\w.-]+)'\)", src)
    assert loads == ["/lib/leaflet.js", "/lib/protomaps-leaflet.js"], loads
    for page in ("index.html", "places/index.html", "trips/index.html", "matcher/index.html"):   # never loaded up front
        html = open(os.path.join(WEB, page), encoding="utf-8").read()
        assert "leaflet" not in html.lower(), page


def test_vendored_2d_libraries_and_licences():
    lib = os.path.join(WEB, "lib")
    notice = open(os.path.join(lib, "NOTICE"), encoding="utf-8").read()
    for f, lic, word in (("leaflet.js", "LICENSE.leaflet", "Leaflet 1.9"), ("protomaps-leaflet.js", "LICENSE.protomaps-leaflet", "protomaps-leaflet 5")):
        assert os.path.getsize(os.path.join(lib, f)) > 50000, f
        assert "BSD" in open(os.path.join(lib, lic), encoding="utf-8").read() or "Redistribution" in open(os.path.join(lib, lic), encoding="utf-8").read(), lic
        assert word in notice and lic in notice, word
    for f in ("leaflet.js", "protomaps-leaflet.js"):                 # nothing fetched from other hosts at run time
        src = open(os.path.join(lib, f), encoding="utf-8").read()
        assert not re.search(r"""(?:fetch|import)\(\s*['"]https?://""", src), f


def test_2d_map_has_every_method_the_pages_call():
    m2d = open(os.path.join(WEB, "shell", "map2d.js"), encoding="utf-8").read()
    body = m2d[m2d.index("class Map2D"):m2d.index("function gradientBase")]
    defined = set(re.findall(r"(?<![\w.$])([a-zA-Z]\w*)\s*\([^()]*\)\s*\{", body)) | {"on", "off", "once", "fire", "listens"}
    used = {}
    for rel, src in _js_files():
        if rel.startswith("shell/map2d"):
            continue
        for name in MAP_CALL.findall(src):
            if name not in JS_MAP_METHODS:
                used.setdefault(name, rel)
    missing = {n: f for n, f in used.items() if n not in defined}
    assert len(used) > 30, used                                      # the scan sees the map calls at all
    assert not missing, "pages call these map methods, the 2D map (shell/map2d.js) lacks them: %s" % missing


@pytest.mark.skipif(not shutil.which("node"), reason="no node")
def test_2d_map_modules_parse():
    for f in ("shell/map2d.js", "shell/maplib.js", "dw/adapter/maplibre-gl.js"):
        r = subprocess.run(["node", "--check", os.path.join(WEB, f)], capture_output=True, text=True)
        assert r.returncode == 0, f + ": " + r.stderr[-400:]
