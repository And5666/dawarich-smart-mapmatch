package io.github.trace.logger;

import android.content.Context;
import android.content.SharedPreferences;
import java.security.SecureRandom;

/** App-private settings. The token never leaves this class except as the Bearer header and its SHA-256. */
final class Prefs {
    private final SharedPreferences p;

    Prefs(Context c) { p = c.getApplicationContext().getSharedPreferences("trace", Context.MODE_PRIVATE); }

    /** The normalised server address the user entered, or null before the first run setup. */
    String server() { return p.getString("server", null); }

    /** Stores a new server address and starts pairing over (new token, no device name). */
    synchronized void setServer(String url) {
        p.edit().putString("server", url).remove("token").remove("device").putString("pair", Protocol.Pair.NONE.name()).apply();
    }

    /** Device name assigned by the server once approved, or null. */
    String device() { return p.getString("device", null); }
    void setDevice(String d) { if (d != null) p.edit().putString("device", d).apply(); }

    /** Existing token, or a new random one. */
    synchronized String token() {
        String t = p.getString("token", null);
        if (t == null) { t = Protocol.newToken(new SecureRandom()); p.edit().putString("token", t).apply(); }
        return t;
    }

    synchronized void forgetToken() { p.edit().remove("token").putString("pair", Protocol.Pair.NONE.name()).apply(); }

    Protocol.Pair pair() {
        try { return Protocol.Pair.valueOf(p.getString("pair", Protocol.Pair.NONE.name())); }
        catch (IllegalArgumentException e) { return Protocol.Pair.NONE; }
    }
    void setPair(Protocol.Pair v) { p.edit().putString("pair", v.name()).apply(); }

    String state() { return p.getString("state", "STILL"); }
    void setState(String s) { p.edit().putString("state", s).apply(); }

    long lastFixTs() { return p.getLong("fix_ts", 0); }
    float lastFixAcc() { return p.getFloat("fix_acc", -1f); }
    void setLastFix(long ts, float acc) { p.edit().putLong("fix_ts", ts).putFloat("fix_acc", acc).apply(); }

    long lastUploadTs() { return p.getLong("up_ts", 0); }
    String lastUploadMsg() { return p.getString("up_msg", ""); }
    void setLastUpload(long ts, String msg) { p.edit().putLong("up_ts", ts).putString("up_msg", msg).apply(); }

    boolean networkLocation() { return p.getBoolean("net_loc", false); }
    void setNetworkLocation(boolean b) { p.edit().putBoolean("net_loc", b).apply(); }

    boolean hasAnchor() { return p.contains("anchor_lat"); }
    double anchorLat() { return Double.longBitsToDouble(p.getLong("anchor_lat", 0)); }
    double anchorLon() { return Double.longBitsToDouble(p.getLong("anchor_lon", 0)); }
    void setAnchor(double lat, double lon) {
        p.edit().putLong("anchor_lat", Double.doubleToLongBits(lat)).putLong("anchor_lon", Double.doubleToLongBits(lon)).apply();
    }

    String started() { return p.getString("started", "app@0"); }
    void setStarted(String s) { p.edit().putString("started", s).apply(); }
}
