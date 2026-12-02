#!/usr/bin/env python3
"""Write a made-up GPX history to try Trace with: a few days in central Amsterdam (home, a workplace, a park, a cafe),
moving by bike and on foot, nights at home. Nothing in it is anyone's real track.

    python3 tools/sample_gpx.py sample.gpx [--days 4] [--start 2026-01-05]
Then upload it in the web app (Import / export) or: curl -F file=@sample.gpx ... (see README).
"""
import argparse
import math
import random
from datetime import datetime, timedelta, timezone

# A made-up home, workplace, park and cafe around Amsterdam's centre (sample places, not anyone's).
HOME = (52.3702, 4.8952)
WORK = (52.3840, 4.8730)
PARK = (52.3580, 4.8680)
CAFE = (52.3640, 4.8840)


def lerp(a, b, f):
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def metres(a, b):
    dy = (b[0] - a[0]) * 111195
    dx = (b[1] - a[1]) * 111195 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


def jitter(p, m, rnd):
    return (p[0] + rnd.gauss(0, m) / 111195, p[1] + rnd.gauss(0, m) / (111195 * math.cos(math.radians(p[0]))))


def stay(t, p, minutes, rnd, every=300):
    out, end = [], t + timedelta(minutes=minutes)
    while t < end:
        out.append((t, jitter(p, 8, rnd)))
        t += timedelta(seconds=every)
    return out, end


def move(t, a, b, kmh, rnd, every=5):
    """A route with one bend (via a corner point), so lines are not perfectly straight."""
    corner = (a[0], b[1]) if rnd.random() < .5 else (b[0], a[1])
    legs = [(a, corner), (corner, b)]
    out = []
    for p, q in legs:
        d = metres(p, q)
        secs = d / (kmh / 3.6)
        n = max(2, int(secs / every))
        for i in range(n):
            out.append((t + timedelta(seconds=secs * i / n), jitter(lerp(p, q, i / n), 4, rnd)))
        t += timedelta(seconds=secs)
    return out, t


def day(d0, rnd):
    t = d0.replace(hour=0, minute=0)
    pts = []
    for p, mins in ((HOME, 8 * 60 + rnd.randint(0, 30)),):
        s, t = stay(t, p, mins, rnd); pts += s
    m, t = move(t, HOME, WORK, 16, rnd); pts += m
    s, t = stay(t, WORK, 4 * 60, rnd); pts += s
    m, t = move(t, WORK, CAFE, 5, rnd); pts += m
    s, t = stay(t, CAFE, 45, rnd); pts += s
    m, t = move(t, CAFE, WORK, 5, rnd); pts += m
    s, t = stay(t, WORK, 3 * 60, rnd); pts += s
    m, t = move(t, WORK, PARK, 15, rnd); pts += m
    s, t = stay(t, PARK, 40, rnd); pts += s
    m, t = move(t, PARK, HOME, 15, rnd); pts += m
    end = d0.replace(hour=0, minute=0) + timedelta(days=1)
    s, _ = stay(t, HOME, int((end - t).total_seconds() / 60), rnd); pts += s
    return pts


def gpx(points):
    rows = ['<?xml version="1.0" encoding="UTF-8"?>',
            '<gpx version="1.1" creator="trace sample_gpx.py" xmlns="http://www.topografix.com/GPX/1/1">',
            '<trk><name>Sample days</name><trkseg>']
    for t, (lat, lon) in points:
        rows.append('<trkpt lat="%.6f" lon="%.6f"><time>%s</time></trkpt>' % (lat, lon, t.strftime("%Y-%m-%dT%H:%M:%SZ")))
    rows += ['</trkseg></trk>', '</gpx>']
    return "\n".join(rows) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--days", type=int, default=4)
    ap.add_argument("--start", default="2026-01-05")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    d0 = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc)
    pts = []
    for i in range(a.days):
        pts += day(d0 + timedelta(days=i), rnd)
    with open(a.out, "w") as fh:
        fh.write(gpx(pts))
    print("%d points over %d days -> %s" % (len(pts), a.days, a.out))


if __name__ == "__main__":
    main()
