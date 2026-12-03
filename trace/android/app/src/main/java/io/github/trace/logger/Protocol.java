package io.github.trace.logger;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;

/** The Trace app <-> server protocol: JSON building and parsing, no I/O. The server base URL is entered by the user. */
final class Protocol {
    static final String HELLO = "/api/app/hello", STATUS = "/api/app/status", BATCH = "/api/app/batch";

    private Protocol() {}

    /** 32 random bytes, base64url without padding. */
    static String newToken(SecureRandom rnd) {
        byte[] b = new byte[32];
        rnd.nextBytes(b);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }

    static String sha256Hex(String s) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (byte x : d) sb.append(String.format("%02x", x & 0xff));
            return sb.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    /**
     * Normalises what the user typed as server address: http:// or https:// + host[:port][/prefix], no user info, query
     * or fragment, trailing slashes removed. Returns null if it is not usable.
     */
    static String normalizeServer(String in) {
        if (in == null) return null;
        String s = in.trim();
        String low = s.toLowerCase(Locale.ROOT);
        if (!(low.startsWith("https://") || low.startsWith("http://"))) return null;
        try {
            java.net.URI u = new java.net.URI(s);
            if (u.getHost() == null || u.getHost().isEmpty() || u.getUserInfo() != null
                    || u.getQuery() != null || u.getFragment() != null) return null;
            StringBuilder sb = new StringBuilder(u.getScheme().toLowerCase(Locale.ROOT)).append("://").append(u.getHost().toLowerCase(Locale.ROOT));
            if (u.getPort() != -1) sb.append(':').append(u.getPort());
            String path = u.getRawPath() == null ? "" : u.getRawPath();
            while (path.endsWith("/")) path = path.substring(0, path.length() - 1);
            return sb.append(path).toString();
        } catch (java.net.URISyntaxException e) {
            return null;
        }
    }

    /** The device name the server assigned (the "device" field of the status reply), or null. */
    static String parseDevice(String body) {
        Map<String, Object> m = Json.parseObject(body);
        if (m == null || !(m.get("device") instanceof String)) return null;
        String d = ((String) m.get("device")).trim();
        return d.isEmpty() ? null : d;
    }

    static String iso(long ms) {
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return f.format(new Date(ms));
    }

    static String helloJson(String token, int profile, String model, String appVersion) {
        return new Json.Obj().str("token_sha256", sha256Hex(token)).lng("profile", profile)
                .str("model", model).str("app_version", appVersion).str("app", "trace").toString();
    }

    static String fixJson(Row r) {
        return new Json.Obj().lng("seq", r.seq).str("ts", iso(r.ts)).num("lat", r.lat).num("lon", r.lon)
                .num("acc", r.acc).num("alt", r.alt).num("vacc", r.vacc).num("speed", r.speed).num("course", r.course)
                .str("provider", r.provider).str("state", r.state).num("battery", r.battery)
                .bool("charging", r.charging).toString();
    }

    static String heartbeatJson(Row r) {
        return new Json.Obj().lng("seq", r.seq).str("ts", iso(r.ts)).str("state", r.state)
                .num("battery", r.battery).bool("charging", r.charging).toString();
    }

    static String batchJson(List<Row> rows, StatusInfo status) {
        List<String> fixes = new ArrayList<>(), beats = new ArrayList<>();
        for (Row r : rows) {
            if (r.kind == Row.FIX) fixes.add(fixJson(r)); else beats.add(heartbeatJson(r));
        }
        return new Json.Obj().raw("fixes", Json.array(fixes)).raw("heartbeats", Json.array(beats))
                .raw("status", status.toJson()).toString();
    }

    /** acked_seq from a 200 body, or -1 if missing / malformed. */
    static long parseAck(String body) {
        Map<String, Object> m = Json.parseObject(body);
        if (m == null || !(m.get("acked_seq") instanceof Double)) return -1;
        double d = (Double) m.get("acked_seq");
        return d < 0 || d != Math.rint(d) ? -1 : (long) d;
    }

    /** "pending" | "approved" | "denied" from the hello / status body, or null. */
    static Pair parseStatus(String body) {
        Map<String, Object> m = Json.parseObject(body);
        if (m == null || !(m.get("status") instanceof String)) return null;
        switch ((String) m.get("status")) {
            case "pending": return Pair.PENDING;
            case "approved": return Pair.APPROVED;
            case "denied": return Pair.DENIED;
            case "replaced": return Pair.NONE;     // a newer install of this profile took over: pair again
            default: return null;
        }
    }

    /** Pairing status. NONE = no live token on the server: make a new one and say hello. */
    enum Pair {
        NONE, PENDING, APPROVED, DENIED;

        /** After GET /api/app/status. 401 = unknown token, start again. Other errors change nothing. */
        Pair afterStatus(int http, String body) {
            if (http == 401) return NONE;
            if (http != 200) return this;
            Pair p = parseStatus(body);
            return p == null ? this : p;
        }

        /** After POST /api/app/hello. */
        Pair afterHello(int http, String body) {
            if (http != 200) return this;
            Pair p = parseStatus(body);
            return p == null ? this : p;
        }

        /** After POST /api/app/batch: 401 = token revoked/unknown, 403 = not approved yet. */
        Pair afterUpload(int http) {
            if (http == 401) return NONE;
            if (http == 403) return PENDING;
            return this;
        }
    }
}
