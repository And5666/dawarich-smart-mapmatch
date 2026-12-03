package io.github.trace.logger;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import io.github.trace.logger.Protocol.Pair;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.Test;

public class ProtocolTest {
    private Row fix(long seq) {
        Row r = Row.fix(1767258000000L, "MOVING", 10.0, 20.0, 6.0, 40.1, 3.0, 4.2, 181.0, "gps", 0.81, false);
        r.seq = seq;
        return r;
    }

    @Test public void tokenIs32BytesBase64UrlAndRandom() {
        SecureRandom r = new SecureRandom();
        String a = Protocol.newToken(r), b = Protocol.newToken(r);
        assertEquals(43, a.length());
        assertTrue(a.matches("[A-Za-z0-9_-]+"));
        assertFalse(a.equals(b));
    }

    @Test public void sha256IsKnownVector() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", Protocol.sha256Hex("abc"));
    }

    @Test public void helloBody() {
        Map<String, Object> m = Json.parseObject(Protocol.helloJson("abc", 10, "Test Phone", "1.3"));
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", m.get("token_sha256"));
        assertEquals(10.0, (Double) m.get("profile"), 0);
        assertEquals("Test Phone", m.get("model"));
        assertEquals("1.3", m.get("app_version"));
        assertEquals("trace", m.get("app"));
        assertEquals(5, m.size());
    }

    @Test public void deviceNameComesFromTheServerReply() {
        assertEquals("phone-a", Protocol.parseDevice("{\"status\":\"approved\",\"device\":\"phone-a\"}"));
        assertNull(Protocol.parseDevice("{\"status\":\"approved\"}"));
        assertNull(Protocol.parseDevice("{\"device\":\"  \"}"));
        assertNull(Protocol.parseDevice("nope"));
    }

    @Test public void serverAddressIsNormalised() {
        assertEquals("https://trace.example.org", Protocol.normalizeServer("  https://Trace.Example.org/ "));
        assertEquals("http://192.168.1.5:8080", Protocol.normalizeServer("http://192.168.1.5:8080//"));
        assertEquals("https://example.org/trace", Protocol.normalizeServer("https://example.org/trace/"));
        assertNull(Protocol.normalizeServer("example.org"));
        assertNull(Protocol.normalizeServer("ftp://example.org"));
        assertNull(Protocol.normalizeServer("https://"));
        assertNull(Protocol.normalizeServer("https://user:pw@example.org"));
        assertNull(Protocol.normalizeServer("https://example.org/?q=1"));
        assertNull(Protocol.normalizeServer("https://exa mple.org"));
        assertNull(Protocol.normalizeServer(null));
    }

    @Test public void isoIsUtcWithMillis() {
        assertEquals("2026-01-01T09:00:00.000Z", Protocol.iso(1767258000000L));
        assertEquals("1970-01-01T00:00:00.123Z", Protocol.iso(123));
    }

    @Test @SuppressWarnings("unchecked")
    public void batchHasFixesHeartbeatsAndStatus() {
        List<Row> rows = new ArrayList<>();
        rows.add(fix(101));
        Row hb = Row.heartbeat(1_796_116_500_000L, "STILL", 0.8, true);
        hb.seq = 102;
        rows.add(hb);
        StatusInfo s = new StatusInfo();
        s.appVersion = "1.3"; s.started = "boot@1764580000"; s.queue = 2;
        s.significantMotion = true; s.sigWakeup = true; s.stepDetector = true; s.gnssBatchSize = 0;
        s.backgroundLocation = true; s.batteryUnrestricted = true;
        Map<String, Object> m = Json.parseObject(Protocol.batchJson(rows, s));
        List<Object> fixes = (List<Object>) m.get("fixes"), beats = (List<Object>) m.get("heartbeats");
        assertEquals(1, fixes.size());
        assertEquals(1, beats.size());
        Map<String, Object> f = (Map<String, Object>) fixes.get(0);
        assertEquals(101.0, (Double) f.get("seq"), 0);
        assertEquals("2026-01-01T09:00:00.000Z", f.get("ts"));
        assertEquals(10.0, (Double) f.get("lat"), 0);
        assertEquals("gps", f.get("provider"));
        assertEquals("MOVING", f.get("state"));
        assertEquals(Boolean.FALSE, f.get("charging"));
        Map<String, Object> b = (Map<String, Object>) beats.get(0);
        assertEquals(102.0, (Double) b.get("seq"), 0);
        assertEquals("STILL", b.get("state"));
        assertEquals(Boolean.TRUE, b.get("charging"));
        assertFalse(b.containsKey("lat"));
        Map<String, Object> st = (Map<String, Object>) m.get("status");
        assertEquals("boot@1764580000", st.get("started"));
        assertEquals(2.0, (Double) st.get("queue"), 0);
        Map<String, Object> sensors = (Map<String, Object>) st.get("sensors");
        assertEquals(Boolean.TRUE, sensors.get("sig_wakeup"));
        assertEquals(0.0, (Double) sensors.get("gnss_batch_size"), 0);
        Map<String, Object> perms = (Map<String, Object>) st.get("permissions");
        assertEquals(Boolean.TRUE, perms.get("battery_unrestricted"));
        assertEquals(Boolean.FALSE, perms.get("activity_recognition"));
    }

    @Test public void optionalFixFieldsAreOmitted() {
        Row r = Row.fix(0, "CHECK", 1, 2, null, null, null, null, null, "network", 0.5, false);
        r.seq = 1;
        Map<String, Object> f = Json.parseObject(Protocol.fixJson(r));
        assertFalse(f.containsKey("acc"));
        assertFalse(f.containsKey("speed"));
        assertEquals("network", f.get("provider"));
    }

    @Test public void nanBatteryIsOmittedNotInvalidJson() {
        Row r = Row.heartbeat(0, "STILL", Double.NaN, false);
        r.seq = 1;
        assertTrue(Json.parseObject(Protocol.heartbeatJson(r)) != null);
    }

    @Test public void ackParsing() {
        assertEquals(102, Protocol.parseAck("{\"acked_seq\": 102}"));
        assertEquals(0, Protocol.parseAck("{\"acked_seq\":0}"));
        assertEquals(-1, Protocol.parseAck("{}"));
        assertEquals(-1, Protocol.parseAck("not json"));
        assertEquals(-1, Protocol.parseAck("{\"acked_seq\":\"5\"}"));
        assertEquals(-1, Protocol.parseAck("{\"acked_seq\":-3}"));
        assertEquals(-1, Protocol.parseAck(null));
    }

    @Test public void pairingFlow() {
        assertEquals(Pair.PENDING, Pair.NONE.afterHello(200, "{\"request_id\":\"r1\",\"status\":\"pending\"}"));
        assertEquals(Pair.NONE, Pair.NONE.afterHello(500, ""));
        assertEquals(Pair.APPROVED, Pair.PENDING.afterStatus(200, "{\"status\":\"approved\",\"device\":\"phone-a\"}"));
        assertEquals(Pair.DENIED, Pair.PENDING.afterStatus(200, "{\"status\":\"denied\"}"));
        assertEquals(Pair.PENDING, Pair.PENDING.afterStatus(200, "{\"status\":\"pending\"}"));
        assertEquals(Pair.NONE, Pair.PENDING.afterStatus(401, ""));            // unknown token: start again
        assertEquals(Pair.PENDING, Pair.PENDING.afterStatus(503, ""));         // error: keep waiting
        assertEquals(Pair.PENDING, Pair.PENDING.afterStatus(200, "garbage"));
        assertEquals(Pair.NONE, Pair.APPROVED.afterUpload(401));
        assertEquals(Pair.PENDING, Pair.APPROVED.afterUpload(403));
        assertEquals(Pair.APPROVED, Pair.APPROVED.afterUpload(503));
        assertEquals(Pair.APPROVED, Pair.APPROVED.afterUpload(200));
    }

    @Test public void jsonRoundTripEscapes() {
        String s = new Json.Obj().str("k", "a\"b\\c\nd\u0001").toString();
        assertEquals("a\"b\\c\nd\u0001", Json.parseObject(s).get("k"));
        assertNull(Json.parse("{\"a\":"));
        assertNull(Json.parse("{} x"));
    }

    @Test public void replacedMeansPairAgain() {
        assertEquals(Protocol.Pair.NONE, Protocol.Pair.PENDING.afterStatus(200, "{\"status\":\"replaced\",\"device\":\"phone-a\"}"));
        assertEquals(Protocol.Pair.APPROVED, Protocol.Pair.PENDING.afterStatus(200, "{\"status\":\"approved\"}"));
        assertEquals(Protocol.Pair.PENDING, Protocol.Pair.PENDING.afterStatus(502, ""));
    }
}
