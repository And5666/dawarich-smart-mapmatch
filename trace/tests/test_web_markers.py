"""HTML map markers stay fixed to their spot while the map moves.

MapLibre positions a Marker by setting `transform` on the marker's element every frame. CSS on that element with a
`transition` (or its own `transform`, e.g. a hover zoom) makes the marker ease behind the map or jump off its spot
(a pin with `transition: transform .12s` on the marker element itself trailed the map on every pan)."""
import os
import re

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
MARKER_FILES = ["dw/adapter/more_layers.js", "dw/maps_maplibre/layers/replay_marker_layer.js"]


def _marker_classes(src: str) -> list[str]:
    """Class names of the elements handed to `new Marker({ element: x ... })` (x's className assignment)."""
    out = []
    for var in re.findall(r"Marker\(\{\s*element:\s*(\w+)", src):
        m = re.findall(r"\b%s\.className\s*=\s*['\"]([\w-]+)" % re.escape(var), src)
        assert m, "marker element %r has no className in the file" % var
        out.append(m[-1])
    return out


def _rules_for(css: str, cls: str) -> list[str]:
    """Declarations of every rule whose selector targets the element itself (.cls, .cls:hover, ...), not a child."""
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        for one in sel.split(","):
            one = one.strip()
            if re.fullmatch(r"\.%s(:[\w-]+(\([^)]*\))?)*" % re.escape(cls), one):
                out.append(body)
    return out


def test_marker_elements_have_no_transition_or_transform():
    css = open(os.path.join(WEB, "trace.css")).read() + open(os.path.join(WEB, "dw", "dawarich.css")).read()
    seen = []
    for f in MARKER_FILES:
        for cls in _marker_classes(open(os.path.join(WEB, f)).read()):
            seen.append(cls)
            for body in _rules_for(css, cls):
                assert not re.search(r"(^|;)\s*(transition|transform)\s*:", body), \
                    "%s: .%s is a MapLibre marker element; move %r to a child element" % (f, cls, body)
    assert seen                          # the markers are checked, not skipped


def test_every_saved_place_may_show_its_name():
    """A visit-count threshold per zoom (10+ visits below z14.5) left 37 of 38 place dots in a town unnamed with room
    to spare. Names now show wherever the
    declutter finds room; the selected place wins a collision, then the most time spent."""
    src = open(os.path.join(WEB, "dw", "adapter", "extra_layers.js")).read()
    body = re.search(r"labelShown\(f\)\s*\{(.*?)\n  \}", src, re.S).group(1)
    assert not re.search(r"visits\s*>=|getZoom", body), "place names must not be gated by visits or zoom: " + body
    assert "minutes: p.minutes" in src            # time spent reaches the declutter priority
    trace = open(os.path.join(WEB, "trace.js")).read()
    assert re.search(r"places\.labels, prio: f => \(\(f\.properties \|\| \{\}\)\.sel \? 2e12", trace)
