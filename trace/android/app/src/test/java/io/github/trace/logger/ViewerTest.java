package io.github.trace.logger;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class ViewerTest {
    static final String S = "https://trace.example.org";

    @Test public void pagesOfTheServerOriginLoadInside() {
        assertTrue(Viewer.allowedPage(S, "https", "trace.example.org", -1, "/"));
        assertTrue(Viewer.allowedPage(S, "https", "Trace.Example.ORG", 443, "/settings/"));
        assertFalse("other scheme", Viewer.allowedPage(S, "http", "trace.example.org", -1, "/"));
        assertFalse("other port", Viewer.allowedPage(S, "https", "trace.example.org", 8443, "/"));
        assertFalse(Viewer.allowedPage(S, "https", "evil.example", -1, "/"));
        assertFalse(Viewer.allowedPage(S, "https", "trace.example.org.evil.example", -1, "/"));
        assertFalse(Viewer.allowedPage(S, "https", null, -1, "/"));
        assertFalse(Viewer.allowedPage(S, "intent", "trace.example.org", -1, "/"));
        assertFalse(Viewer.allowedPage(null, "https", "trace.example.org", -1, "/"));
    }

    @Test public void aPathPrefixInTheServerAddressIsKept() {
        String s = "https://example.org/trace";
        assertTrue(Viewer.allowedPage(s, "https", "example.org", -1, "/trace/"));
        assertTrue(Viewer.allowedPage(s, "https", "example.org", -1, "/trace"));
        assertTrue(Viewer.allowedPage(s, "https", "example.org", -1, "/trace/settings/"));
        assertFalse(Viewer.allowedPage(s, "https", "example.org", -1, "/"));
        assertFalse(Viewer.allowedPage(s, "https", "example.org", -1, "/tracey"));
    }

    @Test public void lanServerOverPlainHttpWorksOnlyForThatOrigin() {
        String s = "http://192.168.1.5:8080";
        assertTrue(Viewer.allowedPage(s, "http", "192.168.1.5", 8080, "/"));
        assertFalse(Viewer.allowedPage(s, "http", "192.168.1.5", 80, "/"));
        assertFalse(Viewer.allowedPage(s, "https", "192.168.1.5", 8080, "/"));
    }

    @Test public void subRequestsStayOnTheSameOrigin() {
        assertTrue(Viewer.allowedRequest(S, "https", "trace.example.org", -1));    // scripts, tiles, XHR
        assertTrue(Viewer.allowedRequest(S, "data", null, -1));
        assertTrue(Viewer.allowedRequest(S, "blob", null, -1));
        assertFalse(Viewer.allowedRequest(S, "https", "tile.openstreetmap.org", -1));
        assertFalse(Viewer.allowedRequest(S, "http", "trace.example.org", -1));
        assertFalse(Viewer.allowedRequest(S, "https", null, -1));
    }

    @Test public void theStartPageIsTheServerRoot() {
        assertEquals("https://trace.example.org/", Viewer.startUrl(S));
        assertTrue(Viewer.allowedPage(S, "https", "trace.example.org", -1, "/"));
    }
}
