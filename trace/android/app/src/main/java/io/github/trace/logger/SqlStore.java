package io.github.trace.logger;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import java.util.ArrayList;
import java.util.List;

/** SQLite queue. seq = AUTOINCREMENT id (strictly increasing, shared by fixes and heartbeats). Rows are kept forever. */
final class SqlStore extends SQLiteOpenHelper implements QueueStore {
    private static SqlStore instance;

    static synchronized SqlStore get(Context c) {
        if (instance == null) instance = new SqlStore(c.getApplicationContext());
        return instance;
    }

    private SqlStore(Context c) {
        super(c, "trace.db", null, 1);
        setWriteAheadLoggingEnabled(true);
    }

    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE rows (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind INTEGER NOT NULL, ts INTEGER NOT NULL,"
                + " state TEXT, lat REAL, lon REAL, acc REAL, alt REAL, vacc REAL, speed REAL, course REAL,"
                + " provider TEXT, battery REAL, charging INTEGER, sent INTEGER NOT NULL DEFAULT 0)");
        db.execSQL("CREATE INDEX rows_sent ON rows(sent, seq)");
    }

    @Override public void onUpgrade(SQLiteDatabase db, int o, int n) {}

    private static void put(ContentValues cv, String k, Double v) { if (v == null) cv.putNull(k); else cv.put(k, v); }

    @Override public long append(Row r) {
        ContentValues cv = new ContentValues();
        cv.put("kind", r.kind); cv.put("ts", r.ts); cv.put("state", r.state);
        put(cv, "lat", r.lat); put(cv, "lon", r.lon); put(cv, "acc", r.acc); put(cv, "alt", r.alt);
        put(cv, "vacc", r.vacc); put(cv, "speed", r.speed); put(cv, "course", r.course);
        cv.put("provider", r.provider); cv.put("battery", r.battery); cv.put("charging", r.charging ? 1 : 0);
        long id = getWritableDatabase().insertOrThrow("rows", null, cv);
        r.seq = id;
        return id;
    }

    private static Double dbl(Cursor c, int i) { return c.isNull(i) ? null : c.getDouble(i); }

    @Override public List<Row> pending(int limit) {
        List<Row> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT seq,kind,ts,state,lat,lon,acc,alt,vacc,speed,course,provider,battery,charging"
                + " FROM rows WHERE sent=0 ORDER BY seq LIMIT " + limit, null)) {
            while (c.moveToNext()) {
                Row r = new Row(c.getInt(1), c.getLong(2), c.getString(3));
                r.seq = c.getLong(0);
                r.lat = dbl(c, 4); r.lon = dbl(c, 5); r.acc = dbl(c, 6); r.alt = dbl(c, 7); r.vacc = dbl(c, 8);
                r.speed = dbl(c, 9); r.course = dbl(c, 10); r.provider = c.getString(11);
                r.battery = c.getDouble(12); r.charging = c.getInt(13) != 0;
                out.add(r);
            }
        }
        return out;
    }

    private long scalar(String sql) {
        try (Cursor c = getReadableDatabase().rawQuery(sql, null)) { return c.moveToFirst() ? c.getLong(0) : 0; }
    }

    @Override public int pendingCount() { return (int) scalar("SELECT COUNT(*) FROM rows WHERE sent=0"); }
    @Override public long lastSeq() { return scalar("SELECT COALESCE(MAX(seq),0) FROM rows"); }
    @Override public long lastAcked() { return scalar("SELECT COALESCE(MAX(seq),0) FROM rows WHERE sent=1"); }

    @Override public void markSent(long acked) {
        getWritableDatabase().execSQL("UPDATE rows SET sent=1 WHERE sent=0 AND seq<=?", new Object[] {acked});
    }
}
