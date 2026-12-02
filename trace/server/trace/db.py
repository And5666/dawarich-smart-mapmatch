"""Database access. Raw tables are only ever INSERTed into (the schema refuses anything else)."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import TZ_NAME

DSN = os.environ.get("TRACE_DSN", "postgresql://trace@db/trace")
_pool: ConnectionPool | None = None
FIX_COLS = ("device_id", "stream", "ts", "lat", "lon", "acc", "alt", "vacc", "speed", "course",
            "battery", "battery_state", "source", "origin_ref", "extra", "received_at")


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(DSN, min_size=1, max_size=int(os.environ.get("TRACE_POOL", "6")), open=True,
                               kwargs={"options": "-c TimeZone=%s" % TZ_NAME})
    return _pool


def connect() -> psycopg.Connection:
    """One connection outside the pool (command-line jobs), in the configured time zone."""
    return psycopg.connect(DSN, options="-c TimeZone=%s" % TZ_NAME)


MIGRATE_LOCK = 7_111_002   # pg advisory lock id: one migration at a time


def migrate(conn: psycopg.Connection) -> None:
    """Apply schema.sql, but only when it changed since it was last applied (its sha256 is kept in schema_applied,
    append-only). Applying the file every time takes exclusive locks (CREATE OR REPLACE VIEW, ...) that can deadlock
    a long-running job; an advisory lock makes two starters wait for each other instead."""
    import hashlib
    sql = (Path(__file__).parent / "schema.sql").read_text()
    h = hashlib.sha256(sql.encode()).hexdigest()
    conn.execute("CREATE TABLE IF NOT EXISTS schema_applied(hash text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
    conn.commit()
    if conn.execute("SELECT 1 FROM schema_applied WHERE hash = %s", (h,)).fetchone():
        conn.commit()
        return
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATE_LOCK,))
    if not conn.execute("SELECT 1 FROM schema_applied WHERE hash = %s", (h,)).fetchone():
        conn.execute(sql)
        conn.execute("INSERT INTO schema_applied(hash) VALUES (%s) ON CONFLICT DO NOTHING", (h,))
    conn.commit()


def device_ids(conn: psycopg.Connection, wanted: dict[str, str]) -> dict[str, int]:
    """slug -> id, creating devices that don't exist yet. wanted: slug -> kind."""
    out = {}
    for slug, kind in wanted.items():
        row = conn.execute(
            "INSERT INTO device(slug, kind) VALUES (%s, %s) ON CONFLICT (slug) DO UPDATE SET slug = EXCLUDED.slug "
            "RETURNING id", (slug, kind)).fetchone()
        out[slug] = row[0]
    return out


def insert_fixes(conn: psycopg.Connection, fixes: list[dict]) -> int:
    """Insert fixes, skipping exact duplicates. Returns how many were new. Marks their range dirty."""
    if not fixes:
        return 0
    ids = device_ids(conn, {f["device_slug"]: f["device_kind"] for f in fixes})
    rows = [(ids[f["device_slug"]], f["stream"], f["ts"], f["lat"], f["lon"], f["acc"], f["alt"], f["vacc"],
             f["speed"], f["course"], f["battery"], f["battery_state"], f["source"], f["origin_ref"],
             Jsonb(f["extra"]) if f.get("extra") is not None else None, f.get("received_at")) for f in fixes]
    with conn.cursor() as cur:
        cols = ", ".join(FIX_COLS)
        # same column types, no constraints (received_at may arrive NULL = now)
        cur.execute(f"CREATE TEMP TABLE fix_in ON COMMIT DROP AS SELECT {cols} FROM fix WITH NO DATA")
        with cur.copy(f"COPY fix_in ({cols}) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(r)
        sel = cols.replace("received_at", "coalesce(received_at, now())")
        cur.execute(f"""INSERT INTO fix ({cols}) SELECT {sel} FROM fix_in
                        ON CONFLICT DO NOTHING RETURNING ts""")
        new = [r[0] for r in cur.fetchall()]
        if new:
            cur.execute("INSERT INTO dirty(t0, t1, reason) VALUES (%s, %s, 'new fixes')", (min(new), max(new)))
    conn.commit()
    return len(new)


def key_device(conn: psycopg.Connection, key_hash: str) -> str | None:
    """Device slug of a live upload key (and note it was used), or None."""
    row = conn.execute("UPDATE upload_key SET last_used = now() WHERE key_hash = %s AND revoked_at IS NULL "
                       "RETURNING device", (key_hash,)).fetchone()
    conn.commit()
    return row[0] if row else None


def day_fixes(conn: psycopg.Connection, t0: datetime, t1: datetime) -> list[dict]:
    cur = conn.execute(
        """SELECT f.ts, f.lat, f.lon, f.acc, f.speed, f.alt, f.battery, d.slug, f.stream, f.source
             FROM fix f JOIN device d ON d.id = f.device_id
            WHERE f.ts >= %s AND f.ts < %s ORDER BY f.ts""", (t0, t1))
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def now_state(conn: psycopg.Connection) -> list[dict]:
    cur = conn.execute(
        """SELECT d.slug, d.kind,
                  lf.ts AS fix_ts, lf.lat, lf.lon, lf.acc, lf.speed, lf.battery,
                  hb.ts AS heartbeat_ts, hb.state
             FROM device d
             LEFT JOIN LATERAL (SELECT ts, lat, lon, acc, speed, battery FROM fix
                                 WHERE device_id = d.id ORDER BY ts DESC LIMIT 1) lf ON true
             LEFT JOIN LATERAL (SELECT ts, state FROM heartbeat
                                 WHERE device_id = d.id ORDER BY ts DESC LIMIT 1) hb ON true
            WHERE d.kind = 'phone' ORDER BY lf.ts DESC NULLS LAST""")
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def counts(conn: psycopg.Connection, t0: datetime, t1: datetime) -> list[dict]:
    """Fixes per device per hour."""
    cur = conn.execute(
        """SELECT d.slug, date_trunc('hour', f.ts) AS hour, count(*) AS n
             FROM fix f JOIN device d ON d.id = f.device_id
            WHERE f.ts >= %s AND f.ts < %s GROUP BY 1, 2 ORDER BY 2, 1""", (t0, t1))
    return [{"device": s, "hour": h.isoformat(), "n": n} for s, h, n in cur.fetchall()]


def jdefault(o):
    if isinstance(o, datetime):
        return o.isoformat()
    raise TypeError(type(o))


def dumps(o) -> str:
    return json.dumps(o, default=jdefault)
