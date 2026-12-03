package io.github.trace.logger;

/**
 * The battery-first state machine (pure Java; the service feeds it events and reads what GPS to run).
 * All times are a monotonic clock in ms (SystemClock.elapsedRealtime on the phone).
 *
 * STILL  : GPS off. Woken by significant motion, step bursts, charger, network. Heartbeat row every 15 min.
 * CHECK  : GPS 1 Hz for up to 45 s. MOVING only if a good fix is > 40 m from the STILL anchor, else STILL.
 * MOVING : GPS every 2 s (> 5 m/s), 5 s (walking), 10 s (slow). After 3 min with no movement > 30 m and no
 *          steps: one 30 s settling fix, then STILL (that fix is the new anchor).
 * Rough fixes (acc > 100 m) and non-GPS fixes are recorded but never decide a state change.
 */
final class TraceMachine {
    enum State { STILL, CHECK, MOVING }
    enum Reason { START, MOTION, STEPS, CHARGER, NETWORK, FALLBACK, FOREGROUND }

    static final long HEARTBEAT_MS = 15 * 60_000L;
    static final long CHECK_MS = 45_000L;
    static final long NO_MOTION_MS = 3 * 60_000L;
    static final long SETTLE_MS = 30_000L;
    static final long FALLBACK_CHECK_MS = 5 * 60_000L;
    static final long SOFT_WAKE_GAP_MS = 15 * 60_000L;  // charger/network wakes at most this often (a flapping network must not run GPS)
    // Repeated checks that find nothing (walking about indoors, phone in a bag, other profile in front) back off:
    // from the 3rd one in a row, step bursts wait COOL_BASE_MS << (n-3) up to COOL_MAX_MS; significant motion (rarer, hardware
    // qualified) waits at most COOL_MOTION_MAX_MS. A wake that arrives in the cool-down is kept and runs when it ends.
    static final int IDLE_FREE_CHECKS = 2;
    static final long COOL_BASE_MS = 30_000L, COOL_MAX_MS = 5 * 60_000L, COOL_MOTION_MAX_MS = 60_000L;
    static final long IDLE_RESET_MS = 10 * 60_000L;     // this long without any check: the count starts again
    static final double FAST_OFF_MS = 4.0;              // hysteresis: back to 5 s only below this
    static final long CHECK_RECORD_MS = 10_000L;        // CHECK keeps one row per 10 s (not 45)
    static final double ROUGH_ACC_M = 100, LEAVE_M = 40, STILL_M = 30;
    static final double FAST_MS = 5.0, WALK_MS = 1.0;
    static final int BURST_STEPS = 10;
    static final long BURST_WINDOW_MS = 30_000L;
    static final long NEVER = Long.MAX_VALUE;

    private State state = State.STILL;
    private boolean sensorsOk;
    private boolean active = true;                      // false = this profile is not the foreground user (no GPS possible)
    private int idleChecks;
    private boolean deferred;
    private long deferStepsAt, deferMotionAt;
    private boolean fast;
    private boolean hasAnchor;
    private double anchorLat, anchorLon;
    private boolean hasRef;
    private double refLat, refLon;
    private boolean hasGood;
    private double goodLat, goodLon;
    private double speed;
    private long checkStart, settleStart = -1, lastMotion, lastRow, lastCheckEnd = Long.MIN_VALUE / 2, lastRecord;
    private boolean uploadNow;
    private boolean checkFix, startCheck, noFixRow;   // this check got any fix? started by START? owe a NOFIX row?
    private final long[] stepTs = new long[BURST_STEPS];
    private int stepN;

    TraceMachine(boolean sensorsOk, long now) { this.sensorsOk = sensorsOk; this.lastRow = now; }

    State state() { return state; }
    boolean settling() { return state == State.MOVING && settleStart >= 0; }
    boolean hasAnchor() { return hasAnchor; }
    double anchorLat() { return anchorLat; }
    double anchorLon() { return anchorLon; }
    void setSensorsOk(boolean ok) { sensorsOk = ok; }
    void setAnchor(double lat, double lon) { hasAnchor = true; anchorLat = lat; anchorLon = lon; }
    boolean active() { return active; }
    int idleChecks() { return idleChecks; }

    /**
     * Foreground/background user. Android gives location only to the foreground user, so in the background profile
     * every GPS request is wasted (the background profile would run NOFIX checks all through the foreground
     * profile's trips and the other way round). Going inactive drops to STILL (GPS off); coming back runs a check at once.
     */
    void setActive(long now, boolean on) {
        if (on == active) return;
        active = on;
        deferred = false;
        if (!on) {
            if (state != State.STILL) { state = State.STILL; settleStart = -1; lastCheckEnd = now; }
        } else {
            idleChecks = 0;
            wake(now, Reason.FOREGROUND);
        }
    }

    private long coolEnd(Reason why) {
        if (idleChecks <= IDLE_FREE_CHECKS) return Long.MIN_VALUE;
        long cool = Math.min(COOL_BASE_MS << Math.min(idleChecks - IDLE_FREE_CHECKS - 1, 10), COOL_MAX_MS);
        if (why == Reason.MOTION) cool = Math.min(cool, COOL_MOTION_MAX_MS);
        return lastCheckEnd + cool;
    }

    /** Something may have happened. Returns true if a check started. */
    boolean wake(long now, Reason why) {
        switch (state) {
            case STILL:
                if (!active) return false;
                if (now - lastCheckEnd >= IDLE_RESET_MS) idleChecks = 0;
                if ((why == Reason.CHARGER || why == Reason.NETWORK) && now - lastCheckEnd < SOFT_WAKE_GAP_MS) return false;
                if (why == Reason.STEPS || why == Reason.MOTION) {
                    long end = coolEnd(why);
                    if (now < end) {                     // cooling down: keep the wake for when it ends
                        deferred = true;
                        if (why == Reason.STEPS) deferStepsAt = end; else deferMotionAt = end;
                        return false;
                    }
                }
                state = State.CHECK;
                checkStart = now;
                lastRecord = Long.MIN_VALUE / 2;
                checkFix = false;
                deferred = false; deferStepsAt = deferMotionAt = 0;
                startCheck = why == Reason.START || why == Reason.FOREGROUND;
                return true;
            case MOVING:
                if (why == Reason.MOTION || why == Reason.STEPS) { lastMotion = now; settleStart = -1; }
                return false;
            default:
                return false;
        }
    }

    /** One step (TYPE_STEP_DETECTOR; may arrive batched, eventMs is the sensor timestamp on the same clock). */
    void onStep(long now, long eventMs) {
        if (state != State.STILL) { wake(now, Reason.STEPS); return; }
        stepTs[stepN % BURST_STEPS] = eventMs;
        stepN++;
        if (stepN >= BURST_STEPS) {
            long oldest = stepTs[stepN % BURST_STEPS];
            if (eventMs - oldest <= BURST_WINDOW_MS) { stepN = 0; wake(now, Reason.STEPS); }
        }
    }

    /** A fix arrived. gps = from GPS_PROVIDER. */
    void onFix(long now, double lat, double lon, double acc, double speedMs, boolean gps) {
        if (state == State.CHECK) checkFix = true;     // any fix, even rough, is proof the phone is alive
        boolean rough = !gps || acc > ROUGH_ACC_M;
        if (rough) return;
        hasGood = true; goodLat = lat; goodLon = lon;
        if (!Double.isNaN(speedMs)) {
            speed = speedMs;
            if (speed > FAST_MS) fast = true; else if (speed < FAST_OFF_MS) fast = false;
        }
        if (state == State.CHECK) {
            if (!hasAnchor) { setAnchor(lat, lon); return; }
            if (Geo.distance(anchorLat, anchorLon, lat, lon) > Math.max(LEAVE_M, acc)) {   // a 70 m fix 45 m away is not leaving
                state = State.MOVING;
                idleChecks = 0;
                hasRef = true; refLat = lat; refLon = lon;
                lastMotion = now; settleStart = -1;
                uploadNow = true;               // leaving
            }
        } else if (state == State.MOVING) {
            if (!hasRef || Geo.distance(refLat, refLon, lat, lon) > STILL_M) {
                hasRef = true; refLat = lat; refLon = lon;
                lastMotion = now; settleStart = -1;
            }
        }
    }

    /** Time passed (called at nextDeadline and whenever the service wakes). */
    void tick(long now) {
        switch (state) {
            case CHECK:
                if (now - checkStart >= CHECK_MS) {
                    state = State.STILL; lastCheckEnd = now;
                    idleChecks++;
                    if (!checkFix) noFixRow = true;      // no fix indoors: still say the phone is alive
                    if (startCheck) uploadNow = true;    // first contact after a start/update/reboot
                }
                break;
            case MOVING:
                if (settleStart < 0) {
                    if (now - lastMotion >= NO_MOTION_MS) settleStart = now;
                } else if (now - settleStart >= SETTLE_MS) {
                    if (hasGood) setAnchor(goodLat, goodLon);
                    state = State.STILL; settleStart = -1; lastCheckEnd = now;
                    uploadNow = true;           // arriving
                }
                break;
            default:
                if (!active) break;
                if (deferred && now >= nextDeferred()) wake(now, Reason.MOTION);
                else if (!sensorsOk && now - lastCheckEnd >= FALLBACK_CHECK_MS) wake(now, Reason.FALLBACK);
        }
    }

    /** A row (fix or heartbeat) was stored: that is proof of life for the heartbeat timer. */
    void rowWritten(long now) { lastRow = now; }

    boolean heartbeatDue(long now) { return state == State.STILL && now - lastRow >= HEARTBEAT_MS; }

    /** True if this fix should be stored (CHECK thins 1 Hz to one row per 10 s; transitions are always stored). */
    boolean shouldRecord(long now, boolean transition) {
        if (state != State.CHECK || transition || now - lastRecord >= CHECK_RECORD_MS) { lastRecord = now; return true; }
        return false;
    }

    /** True once after a leave / arrive transition. */
    boolean takeUploadNow() { boolean u = uploadNow; uploadNow = false; return u; }
    /** True once after a check that got no fix at all: the service writes a NOFIX heartbeat row. */
    boolean takeNoFixRow() { boolean u = noFixRow; noFixRow = false; return u; }

    /** 0 = GPS off. */
    long gpsIntervalMs() {
        switch (state) {
            case STILL: return 0;
            case CHECK: return 1000;
            default: return settling() ? 1000 : (fast ? 2000 : intervalForSpeed(speed));
        }
    }

    static long intervalForSpeed(double ms) {
        if (ms > FAST_MS) return 2000;
        if (ms >= WALK_MS) return 5000;
        return 10000;
    }

    private long nextDeferred() {
        long a = deferStepsAt > 0 ? deferStepsAt : NEVER, b = deferMotionAt > 0 ? deferMotionAt : NEVER;
        return Math.min(a, b);
    }

    /** Next time tick() has something to do, or NEVER. */
    long nextDeadline(long now) {
        switch (state) {
            case CHECK: return checkStart + CHECK_MS;
            case MOVING: return settleStart >= 0 ? settleStart + SETTLE_MS : lastMotion + NO_MOTION_MS;
            default: {
                long d = lastRow + HEARTBEAT_MS;
                if (!active) return d;
                if (deferred) d = Math.min(d, Math.max(nextDeferred(), now));
                if (!sensorsOk) d = Math.min(d, Math.max(lastCheckEnd + FALLBACK_CHECK_MS, now));
                return d;
            }
        }
    }
}
