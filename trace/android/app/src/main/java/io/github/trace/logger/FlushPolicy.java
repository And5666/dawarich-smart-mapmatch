package io.github.trace.logger;

/**
 * When to upload. Rules (fixes could sit for 25-34 min because nothing asked again after a failed try and
 * nothing asked at all while MOVING):
 *  - forced (leave, arrive, charger, network up, pairing) or 100 rows waiting or the interval is over
 *    (15 min while still, 3 min while moving);
 *  - after a failure the retry is DUE at retryAt (the service sets a timer for it), 30 s doubling to 5 min, reset by a
 *    new network / charger / leave / arrive.
 */
final class FlushPolicy {
    static final int MAX_ROWS = 100;
    static final long INTERVAL_MS = 15 * 60_000L;
    static final long MOVING_INTERVAL_MS = 3 * 60_000L;
    static final long SLACK_MS = 60_000L;       // a 15-min heartbeat must not miss a 15-min flush by a few seconds
    static final long BACKOFF_BASE_MS = 30_000L, BACKOFF_MAX_MS = 5 * 60_000L;
    static final long NEVER = Long.MAX_VALUE;

    private long lastFlush;
    private int failures;
    private long retryAt;

    FlushPolicy(long now) { lastFlush = now; }

    synchronized boolean due(int pending, long now, boolean forced) { return due(pending, now, forced, false); }

    synchronized boolean due(int pending, long now, boolean forced, boolean moving) {
        if (pending <= 0) return false;
        if (now < retryAt) return false;
        return forced || failures > 0 || pending >= MAX_ROWS || now - lastFlush >= interval(moving) - SLACK_MS;
    }

    private static long interval(boolean moving) { return moving ? MOVING_INTERVAL_MS : INTERVAL_MS; }

    /** The time a non-forced flush becomes due (the service sets a timer for it), or NEVER with nothing waiting. */
    synchronized long nextDue(int pending, long now, boolean moving) {
        if (pending <= 0) return NEVER;
        long t = pending >= MAX_ROWS ? now + 5_000L : failures > 0 ? now : lastFlush + interval(moving) - SLACK_MS;
        return Math.max(t, retryAt);
    }

    synchronized void onSuccess(long now) { lastFlush = now; failures = 0; retryAt = 0; }

    synchronized void onFailure(long now) {
        failures++;
        long d = BACKOFF_BASE_MS << Math.min(failures - 1, 20);
        retryAt = now + Math.min(d, BACKOFF_MAX_MS);
    }

    /** A new network / charger / leave / arrive is a good reason to try now. */
    synchronized void resetBackoff() { failures = 0; retryAt = 0; }

    synchronized int failures() { return failures; }
    synchronized long retryAt() { return retryAt; }
}
