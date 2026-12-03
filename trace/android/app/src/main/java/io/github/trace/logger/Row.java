package io.github.trace.logger;

/** One queue row: a fix or a heartbeat. seq is assigned by the store (one counter for both). */
final class Row {
    static final int FIX = 0, HEARTBEAT = 1;

    long seq;
    final int kind;
    final long ts;          // wall clock, ms since epoch
    final String state;
    Double lat, lon, acc, alt, vacc, speed, course;
    String provider;
    double battery;         // 0..1
    boolean charging;

    Row(int kind, long ts, String state) { this.kind = kind; this.ts = ts; this.state = state; }

    static Row heartbeat(long ts, String state, double battery, boolean charging) {
        Row r = new Row(HEARTBEAT, ts, state);
        r.battery = battery; r.charging = charging;
        return r;
    }

    static Row fix(long ts, String state, double lat, double lon, Double acc, Double alt, Double vacc,
                   Double speed, Double course, String provider, double battery, boolean charging) {
        Row r = new Row(FIX, ts, state);
        r.lat = lat; r.lon = lon; r.acc = acc; r.alt = alt; r.vacc = vacc; r.speed = speed; r.course = course;
        r.provider = provider; r.battery = battery; r.charging = charging;
        return r;
    }
}
