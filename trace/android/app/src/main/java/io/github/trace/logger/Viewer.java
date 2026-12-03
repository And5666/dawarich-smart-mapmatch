package io.github.trace.logger;

import java.net.URI;
import java.util.Locale;

/**
 * Which URLs the in-app viewer (a WebView on the user's own Trace server) may load. Pure Java so it is unit tested.
 * The viewer shows {@code <server>/}. Pages and sub-requests of that origin (same scheme, host and port) load inside;
 * any other page is opened in the browser and no request to another host is made at all.
 */
final class Viewer {
    private Viewer() {}

    /** The start page for a normalised server address. */
    static String startUrl(String server) { return server + "/"; }

    private static int portOf(String scheme, int port) {
        if (port != -1) return port;
        return "https".equalsIgnoreCase(scheme) ? 443 : 80;
    }

    private static boolean sameOrigin(String server, String scheme, String host, int port) {
        if (server == null || scheme == null || host == null) return false;
        try {
            URI s = new URI(server);
            return s.getScheme().equalsIgnoreCase(scheme)
                    && s.getHost().toLowerCase(Locale.ROOT).equals(host.toLowerCase(Locale.ROOT))
                    && portOf(s.getScheme(), s.getPort()) == portOf(scheme, port);
        } catch (java.net.URISyntaxException | RuntimeException e) {
            return false;
        }
    }

    /** A page the viewer may navigate to: the server's origin, and under its path prefix if the address has one. */
    static boolean allowedPage(String server, String scheme, String host, int port, String path) {
        if (!sameOrigin(server, scheme, host, port) || path == null) return false;
        try {
            String prefix = new URI(server).getRawPath();
            if (prefix == null || prefix.isEmpty()) return true;
            return path.equals(prefix) || path.startsWith(prefix + "/");
        } catch (java.net.URISyntaxException e) {
            return false;
        }
    }

    /** A sub-request (script, style, tile, XHR): the same origin (any path), or an inline data:/blob: URL. */
    static boolean allowedRequest(String server, String scheme, String host, int port) {
        if ("data".equalsIgnoreCase(scheme) || "blob".equalsIgnoreCase(scheme)) return true;
        return sameOrigin(server, scheme, host, port);
    }
}
