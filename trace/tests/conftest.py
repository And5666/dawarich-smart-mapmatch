"""Trace server tests. Pure tests run anywhere; DB tests need a throwaway PostGIS in TRACE_TEST_DSN, e.g.
   podman run -d --name trace-testdb -e POSTGRES_USER=trace -e POSTGRES_DB=trace -e POSTGRES_HOST_AUTH_METHOD=trust \\
       -p 127.0.0.1:55432:5432 docker.io/postgis/postgis:17-3.5-alpine
   TRACE_TEST_DSN=postgresql://trace@127.0.0.1:55432/trace python -m pytest trace/tests
Every DB test drops and recreates the public schema: never point TRACE_TEST_DSN at real data."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "server"))
sys.path.insert(0, os.path.join(HERE, "..", ".."))          # the mapmatch engine at the repository root
# Days are counted in a zone with summer time, so the day-boundary tests mean something.
os.environ.setdefault("TRACE_TZ", "Europe/Lisbon")
os.environ.setdefault("TRACE_AUTH", "off")                   # test_app.py turns the password on where it tests it
os.environ.setdefault("TRACE_BACKGROUND", "off")              # tests run the jobs themselves
# Tests check exact results after each write: no warm-up thread at app start, and no 'kept result while a fresh one
# is worked out' from the result cache (server/trace/cache.py).
os.environ.setdefault("TRACE_WARM", "0")
os.environ.setdefault("TRACE_CACHE_STALE", "0")
