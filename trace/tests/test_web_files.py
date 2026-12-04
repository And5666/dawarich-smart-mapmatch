"""Every file the pages load from /data/, /shell/ and /lib/ is in the repository and not hidden by .gitignore.
Real case, 4 Dec 2026: a bare 'data/' line in trace/.gitignore hid web/data/ (the Import / export page and the kit
Places, Points and Notes import), so those pages were blank on a fresh checkout while every test passed."""
import os
import re
import shutil
import subprocess

import pytest

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web")
REF = re.compile(r"""['"(`]/((?:data|shell|lib)/[\w./-]+\.(?:js|mjs|css))""")
SERVED_ELSEWHERE = {"lib/maplibre-gl.js", "lib/maplibre-gl.css"}     # the image copies MapLibre in (Dockerfile)


def refs():
    out = set()
    for root, dirs, files in os.walk(WEB):
        dirs[:] = [d for d in dirs if d not in ("dw", "node_modules")]
        for f in files:
            if f.endswith((".js", ".mjs", ".html", ".css")):
                with open(os.path.join(root, f), encoding="utf-8") as fh:
                    out |= {(m, os.path.relpath(os.path.join(root, f), WEB)) for m in REF.findall(fh.read())}
    return out


def test_referenced_web_files_exist():
    found = refs()
    assert any(r == "data/kit/kit.js" for r, _ in found)              # the scan sees the kit imports at all
    missing = sorted((r, by) for r, by in found if r not in SERVED_ELSEWHERE and not os.path.isfile(os.path.join(WEB, r)))
    assert not missing, missing


@pytest.mark.skipif(not shutil.which("git"), reason="no git")
def test_referenced_web_files_not_ignored():
    paths = sorted({r for r, _ in refs() if r not in SERVED_ELSEWHERE})
    r = subprocess.run(["git", "check-ignore", "--no-index", *[os.path.join(WEB, p) for p in paths]],
                       cwd=WEB, capture_output=True, text=True)
    if r.returncode == 128:
        pytest.skip("not a git checkout")
    assert r.stdout.strip() == "", "ignored by .gitignore: " + r.stdout
