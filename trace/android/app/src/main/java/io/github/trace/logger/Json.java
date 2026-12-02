package io.github.trace.logger;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Tiny JSON writer + parser (pure Java, so the protocol can be unit tested without Android's org.json). */
final class Json {
    private Json() {}

    /** Object builder. Null / NaN / infinite numbers are left out. */
    static final class Obj {
        private final Map<String, String> m = new LinkedHashMap<>();
        Obj str(String k, String v) { if (v != null) m.put(k, quote(v)); return this; }
        Obj num(String k, Double v) { if (v != null && !v.isNaN() && !v.isInfinite()) m.put(k, number(v)); return this; }
        Obj lng(String k, long v) { m.put(k, Long.toString(v)); return this; }
        Obj bool(String k, boolean v) { m.put(k, v ? "true" : "false"); return this; }
        Obj raw(String k, String json) { m.put(k, json); return this; }
        @Override public String toString() {
            StringBuilder sb = new StringBuilder("{");
            boolean first = true;
            for (Map.Entry<String, String> e : m.entrySet()) {
                if (!first) sb.append(',');
                first = false;
                sb.append(quote(e.getKey())).append(':').append(e.getValue());
            }
            return sb.append('}').toString();
        }
    }

    static String array(List<String> rawItems) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < rawItems.size(); i++) { if (i > 0) sb.append(','); sb.append(rawItems.get(i)); }
        return sb.append(']').toString();
    }

    static String number(double v) {
        if (v == Math.rint(v) && Math.abs(v) < 1e15) return Long.toString((long) v) + ".0";
        return Double.toString(v);
    }

    static String quote(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c)); else sb.append(c);
            }
        }
        return sb.append('"').toString();
    }

    /** Parses JSON into Map / List / String / Double / Boolean / null. Returns null on bad input. */
    static Object parse(String s) {
        if (s == null) return null;
        try {
            int[] p = {0};
            Object v = value(s, p);
            skip(s, p);
            return p[0] == s.length() ? v : null;
        } catch (RuntimeException e) {
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> parseObject(String s) {
        Object o = parse(s);
        return o instanceof Map ? (Map<String, Object>) o : null;
    }

    private static void skip(String s, int[] p) { while (p[0] < s.length() && Character.isWhitespace(s.charAt(p[0]))) p[0]++; }

    private static Object value(String s, int[] p) {
        skip(s, p);
        char c = s.charAt(p[0]);
        if (c == '{') {
            p[0]++;
            Map<String, Object> m = new LinkedHashMap<>();
            skip(s, p);
            if (s.charAt(p[0]) == '}') { p[0]++; return m; }
            while (true) {
                skip(s, p);
                String k = string(s, p);
                skip(s, p);
                if (s.charAt(p[0]++) != ':') throw new IllegalArgumentException();
                m.put(k, value(s, p));
                skip(s, p);
                char d = s.charAt(p[0]++);
                if (d == '}') return m;
                if (d != ',') throw new IllegalArgumentException();
            }
        }
        if (c == '[') {
            p[0]++;
            List<Object> l = new ArrayList<>();
            skip(s, p);
            if (s.charAt(p[0]) == ']') { p[0]++; return l; }
            while (true) {
                l.add(value(s, p));
                skip(s, p);
                char d = s.charAt(p[0]++);
                if (d == ']') return l;
                if (d != ',') throw new IllegalArgumentException();
            }
        }
        if (c == '"') return string(s, p);
        if (s.startsWith("true", p[0])) { p[0] += 4; return Boolean.TRUE; }
        if (s.startsWith("false", p[0])) { p[0] += 5; return Boolean.FALSE; }
        if (s.startsWith("null", p[0])) { p[0] += 4; return null; }
        int st = p[0];
        while (p[0] < s.length() && "+-0123456789.eE".indexOf(s.charAt(p[0])) >= 0) p[0]++;
        if (st == p[0]) throw new IllegalArgumentException();
        return Double.valueOf(s.substring(st, p[0]));
    }

    private static String string(String s, int[] p) {
        if (s.charAt(p[0]++) != '"') throw new IllegalArgumentException();
        StringBuilder sb = new StringBuilder();
        while (true) {
            char c = s.charAt(p[0]++);
            if (c == '"') return sb.toString();
            if (c != '\\') { sb.append(c); continue; }
            char e = s.charAt(p[0]++);
            switch (e) {
                case 'n': sb.append('\n'); break;
                case 'r': sb.append('\r'); break;
                case 't': sb.append('\t'); break;
                case 'b': sb.append('\b'); break;
                case 'f': sb.append('\f'); break;
                case 'u': sb.append((char) Integer.parseInt(s.substring(p[0], p[0] + 4), 16)); p[0] += 4; break;
                default: sb.append(e);
            }
        }
    }
}
