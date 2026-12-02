package io.github.trace.logger;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import io.github.trace.logger.TraceMachine.Reason;
import io.github.trace.logger.TraceMachine.State;
import org.junit.Test;

public class TraceMachineTest {
    static final double LAT = 10.0, LON = 20.0;
    static final double M40 = 0.00036; // degrees latitude, about 40 m

    private TraceMachine still(long t0) {
        TraceMachine m = new TraceMachine(true, t0);
        m.setAnchor(LAT, LON);
        return m;
    }

    @Test public void startsStillWithGpsOff() {
        TraceMachine m = still(0);
        assertEquals(State.STILL, m.state());
        assertEquals(0, m.gpsIntervalMs());
    }

    @Test public void motionStartsCheckAtOneHertz() {
        TraceMachine m = still(0);
        assertTrue(m.wake(1000, Reason.MOTION));
        assertEquals(State.CHECK, m.state());
        assertEquals(1000, m.gpsIntervalMs());
    }

    @Test public void checkBecomesMovingOnlyBeyond40m() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        m.onFix(1000, LAT + 0.0003, LON, 5, 0.5, true);   // ~33 m
        assertEquals(State.CHECK, m.state());
        m.onFix(2000, LAT + 0.0005, LON, 5, 1.5, true);   // ~55 m
        assertEquals(State.MOVING, m.state());
        assertTrue(m.takeUploadNow());
        assertFalse(m.takeUploadNow());
    }

    @Test public void checkTimesOutBackToStill() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        m.tick(44_000);
        assertEquals(State.CHECK, m.state());
        m.tick(45_000);
        assertEquals(State.STILL, m.state());
        assertEquals(0, m.gpsIntervalMs());
        assertFalse(m.takeUploadNow());
    }

    @Test public void roughFixesNeverDecide() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        m.onFix(1000, LAT + 0.01, LON, 150, 0, true);     // 1 km away but acc 150 m
        assertEquals(State.CHECK, m.state());
        m.onFix(2000, LAT + 0.01, LON, 20, 0, false);     // network fix: never decides
        assertEquals(State.CHECK, m.state());
        m.onFix(3000, LAT + 0.01, LON, 20, 0, true);
        assertEquals(State.MOVING, m.state());
    }

    @Test public void firstGoodFixWithoutAnchorBecomesAnchor() {
        TraceMachine m = new TraceMachine(true, 0);
        m.wake(0, Reason.START);
        m.onFix(1000, LAT, LON, 5, 0, true);
        assertTrue(m.hasAnchor());
        assertEquals(State.CHECK, m.state());
        m.onFix(2000, LAT + 0.001, LON, 5, 0, true);
        assertEquals(State.MOVING, m.state());
    }

    @Test public void intervalBySpeed() {
        assertEquals(2000, TraceMachine.intervalForSpeed(8));
        assertEquals(2000, TraceMachine.intervalForSpeed(5.1));
        assertEquals(5000, TraceMachine.intervalForSpeed(5));
        assertEquals(5000, TraceMachine.intervalForSpeed(1.4));
        assertEquals(10000, TraceMachine.intervalForSpeed(0.4));
        assertEquals(10000, TraceMachine.intervalForSpeed(0));
    }

    private TraceMachine moving() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        m.onFix(1000, LAT + 0.001, LON, 5, 8, true);
        m.takeUploadNow();
        return m;
    }

    @Test public void movingIntervalFollowsSpeed() {
        TraceMachine m = moving();
        assertEquals(2000, m.gpsIntervalMs());
        m.onFix(3000, LAT + 0.0011, LON, 5, 2.0, true);
        assertEquals(5000, m.gpsIntervalMs());
        m.onFix(5000, LAT + 0.0011, LON, 5, 0.2, true);
        assertEquals(10000, m.gpsIntervalMs());
    }

    @Test public void threeMinutesWithoutMovementSettlesThenStill() {
        TraceMachine m = moving();
        m.tick(1000 + 179_000);
        assertFalse(m.settling());
        m.tick(1000 + 180_000);
        assertTrue(m.settling());
        assertEquals(1000, m.gpsIntervalMs());
        m.onFix(1000 + 190_000, LAT + 0.001, LON, 4, 0, true);
        m.tick(1000 + 180_000 + 29_000);
        assertEquals(State.MOVING, m.state());
        m.tick(1000 + 180_000 + 30_000);
        assertEquals(State.STILL, m.state());
        assertTrue(m.takeUploadNow());            // arriving
        assertEquals(LAT + 0.001, m.anchorLat(), 1e-9);
    }

    @Test public void movementOver30mResetsTheIdleTimer() {
        TraceMachine m = moving();
        m.onFix(100_000, LAT + 0.0011, LON, 5, 1, true);   // ~11 m from ref: no reset
        m.onFix(150_000, LAT + 0.0015, LON, 5, 1, true);   // ~45 m from ref: reset at 150 s
        m.tick(1000 + 180_000);
        assertFalse(m.settling());
        m.tick(150_000 + 180_000);
        assertTrue(m.settling());
    }

    @Test public void stepsDuringIdleOrSettleKeepItMoving() {
        TraceMachine m = moving();
        m.tick(1000 + 180_000);
        assertTrue(m.settling());
        m.onStep(1000 + 185_000, 1000 + 185_000);
        assertFalse(m.settling());
        assertEquals(State.MOVING, m.state());
        m.tick(1000 + 185_000 + 179_000);
        assertFalse(m.settling());
    }

    @Test public void roughFixDoesNotResetIdleTimer() {
        TraceMachine m = moving();
        m.onFix(100_000, LAT + 0.01, LON, 500, 5, true);
        m.tick(1000 + 180_000);
        assertTrue(m.settling());
    }

    @Test public void stepBurstWakesButFewStepsDoNot() {
        TraceMachine m = still(0);
        for (int i = 0; i < 9; i++) m.onStep(10_000 + i * 1000L, 10_000 + i * 1000L);
        assertEquals(State.STILL, m.state());
        m.onStep(19_000, 19_000);
        assertEquals(State.CHECK, m.state());
    }

    @Test public void slowStepsDoNotWake() {
        TraceMachine m = still(0);
        for (int i = 0; i < 30; i++) m.onStep(i * 10_000L, i * 10_000L);
        assertEquals(State.STILL, m.state());
    }

    @Test public void chargerAndNetworkWakesAreRateLimited() {
        TraceMachine m = still(0);
        assertTrue(m.wake(0, Reason.CHARGER));
        m.tick(45_000);
        assertEquals(State.STILL, m.state());
        assertFalse(m.wake(60_000, Reason.NETWORK));
        assertTrue(m.wake(60_000, Reason.MOTION));       // motion is never limited
        m.tick(60_000 + 45_000);
        assertFalse(m.wake(105_000 + 300_000, Reason.NETWORK));      // still inside the 15 min gap (a flapping network must not run GPS)
        assertTrue(m.wake(105_000 + TraceMachine.SOFT_WAKE_GAP_MS, Reason.NETWORK));
    }

    @Test public void heartbeatEveryFifteenMinutesInStillOnly() {
        TraceMachine m = still(0);
        assertFalse(m.heartbeatDue(899_999));
        assertTrue(m.heartbeatDue(900_000));
        assertEquals(900_000, m.nextDeadline(0));
        m.rowWritten(900_000);
        assertFalse(m.heartbeatDue(900_001));
        m.wake(1_800_000, Reason.MOTION);
        assertFalse(m.heartbeatDue(2_000_000));
    }

    @Test public void withoutSensorsFallsBackToFiveMinuteGpsChecks() {
        TraceMachine m = new TraceMachine(false, 0);
        m.setAnchor(LAT, LON);
        m.tick(1);                                        // never checked: first check runs at once
        assertEquals(State.CHECK, m.state());
        m.tick(46_000);
        assertEquals(State.STILL, m.state());
        m.tick(46_000 + 299_000);
        assertEquals(State.STILL, m.state());
        assertEquals(46_000 + 300_000, m.nextDeadline(46_000 + 299_000));
        m.tick(46_000 + 300_000);
        assertEquals(State.CHECK, m.state());
    }

    @Test public void checkRowsAreThinnedToOnePerTenSeconds() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        assertTrue(m.shouldRecord(1000, false));
        assertFalse(m.shouldRecord(2000, false));
        assertFalse(m.shouldRecord(10_999, false));
        assertTrue(m.shouldRecord(11_000, false));
        assertTrue(m.shouldRecord(11_500, true));         // transitions always stored
    }

    @Test public void nextDeadlineByState() {
        TraceMachine m = still(0);
        m.wake(5000, Reason.MOTION);
        assertEquals(50_000, m.nextDeadline(5000));
        TraceMachine mv = moving();
        assertEquals(1000 + 180_000, mv.nextDeadline(2000));
    }

    @Test public void startCheckWithoutFixOwesNoFixRowAndUploads() {
        TraceMachine m = new TraceMachine(true, 0);
        assertTrue(m.wake(0, TraceMachine.Reason.START));
        m.tick(TraceMachine.CHECK_MS);
        assertEquals(TraceMachine.State.STILL, m.state());
        assertTrue(m.takeNoFixRow());
        assertFalse(m.takeNoFixRow());          // only once
        assertTrue(m.takeUploadNow());          // first contact after a start goes up at once
    }

    @Test public void checkWithAnyFixOwesNoRowAndMotionCheckDoesNotForceUpload() {
        TraceMachine m = new TraceMachine(true, 0);
        m.wake(0, TraceMachine.Reason.MOTION);
        m.onFix(1000, 10.0, 20.0, 500, Double.NaN, true);   // rough, but proof of life
        m.tick(TraceMachine.CHECK_MS);
        assertFalse(m.takeNoFixRow());
        assertFalse(m.takeUploadNow());
    }

    // ---- regression cases ------------------------------------------------------------------------------

    /** A wake at t that finds nothing: runs now, or (cooling down) when its cool-down ends. Returns when the check ended. */
    private long runIdle(TraceMachine m, long t, Reason why) {
        if (!m.wake(t, why)) {
            t = m.nextDeadline(t);
            m.tick(t);
        }
        assertEquals(State.CHECK, m.state());
        m.tick(t + TraceMachine.CHECK_MS);
        assertEquals(State.STILL, m.state());
        m.rowWritten(t + TraceMachine.CHECK_MS);          // a heartbeat / fix row keeps the 15-min timer away
        return t + TraceMachine.CHECK_MS;
    }

    @Test public void repeatedIdleChecksBackOffButNeverLoseTheWake() {
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < TraceMachine.IDLE_FREE_CHECKS + 1; i++) {
            assertTrue(m.wake(t + 1000, Reason.STEPS));          // the first three run at once
            t = t + 1000 + TraceMachine.CHECK_MS;
            m.tick(t);
        }
        assertEquals(3, m.idleChecks());
        // the 4th step burst arrives straight away: it waits 30 s instead of running GPS again
        assertFalse(m.wake(t + 1000, Reason.STEPS));
        assertEquals(State.STILL, m.state());
        assertEquals(0, m.gpsIntervalMs());
        assertEquals(t + TraceMachine.COOL_BASE_MS, m.nextDeadline(t + 1000));   // the owed check is the next deadline
        m.tick(t + TraceMachine.COOL_BASE_MS - 1);
        assertEquals(State.STILL, m.state());
        m.tick(t + TraceMachine.COOL_BASE_MS);
        assertEquals(State.CHECK, m.state());                                   // ... and runs when the cool-down ends
    }

    @Test public void cooldownDoublesToFiveMinutesAndSignificantMotionWaitsAtMostAMinute() {
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < 12; i++) t = runIdle(m, t + 1000, Reason.STEPS);
        assertEquals(12, m.idleChecks());
        assertFalse(m.wake(t + 1000, Reason.STEPS));
        assertEquals(t + TraceMachine.COOL_MAX_MS, m.nextDeadline(t + 1000));
        // significant motion is rarer and hardware-qualified: never waits more than a minute
        TraceMachine k = still(0);
        long u = 0;
        for (int i = 0; i < 12; i++) u = runIdle(k, u + 1000, Reason.STEPS);
        assertFalse(k.wake(u + 1000, Reason.MOTION));
        assertEquals(u + TraceMachine.COOL_MOTION_MAX_MS, k.nextDeadline(u + 1000));
        k.tick(u + TraceMachine.COOL_MOTION_MAX_MS);
        assertEquals(State.CHECK, k.state());
    }

    @Test public void tenQuietMinutesClearTheBackOff() {
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < 6; i++) t = runIdle(m, t + 1000, Reason.STEPS);
        assertTrue(m.idleChecks() >= 6);
        assertTrue(m.wake(t + TraceMachine.IDLE_RESET_MS, Reason.STEPS));          // runs at once, no cool-down
        assertEquals(0, m.idleChecks());
    }

    @Test public void leavingClearsTheBackOff() {
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < 5; i++) t = runIdle(m, t + 1000, Reason.STEPS);
        assertTrue(m.idleChecks() >= 5);
        long c = t + 1000;
        if (!m.wake(c, Reason.STEPS)) { c = m.nextDeadline(c); m.tick(c); }
        assertEquals(State.CHECK, m.state());
        m.onFix(c + 1000, LAT + 0.0006, LON, 6, 5.0, true);
        assertEquals(State.MOVING, m.state());
        assertEquals(0, m.idleChecks());
    }

    @Test public void aRideStartAfterFiveEmptyChecksIsCaughtWithinAMinute() {
        // five no-fix checks while walking out, then the ride starts (significant motion).
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < 5; i++) t = runIdle(m, t + 3000, Reason.STEPS);
        long ride = t + 20_000;
        long due = ride;
        if (!m.wake(ride, Reason.MOTION)) due = m.nextDeadline(ride);
        assertTrue("check runs within a minute of the ride starting", due - ride <= TraceMachine.COOL_MOTION_MAX_MS);
        if (m.state() != State.CHECK) m.tick(due);
        assertEquals(State.CHECK, m.state());
        m.onFix(due + 1000, LAT + 0.0006, LON, 8, 6.0, true);
        assertEquals(State.MOVING, m.state());
    }

    @Test public void backgroundProfileNeverRunsGps() {
        TraceMachine m = still(0);
        m.setActive(0, false);
        assertFalse(m.wake(1000, Reason.MOTION));
        assertFalse(m.wake(1000, Reason.START));
        for (int i = 0; i < 20; i++) m.onStep(i * 1000L, i * 1000L);
        m.tick(10 * 60_000);
        assertEquals(State.STILL, m.state());
        assertEquals(0, m.gpsIntervalMs());
        assertEquals(TraceMachine.HEARTBEAT_MS, m.nextDeadline(0));              // only the heartbeat timer
        assertTrue(m.heartbeatDue(TraceMachine.HEARTBEAT_MS));
    }

    @Test public void backgroundProfileWithoutSensorsDoesNotFallBackToGpsChecks() {
        TraceMachine m = new TraceMachine(false, 0);
        m.setActive(0, false);
        m.tick(10 * 60_000);
        assertEquals(State.STILL, m.state());
    }

    @Test public void goingToBackgroundWhileMovingStopsGpsAndComingBackChecksAndUploads() {
        TraceMachine m = moving();
        m.setActive(100_000, false);
        assertEquals(State.STILL, m.state());
        assertEquals(0, m.gpsIntervalMs());
        m.setActive(200_000, true);
        assertEquals(State.CHECK, m.state());
        assertEquals(1000, m.gpsIntervalMs());
        m.tick(200_000 + TraceMachine.CHECK_MS);
        assertTrue(m.takeUploadNow());                                          // first contact after coming back
    }

    @Test public void foregroundSwitchClearsTheBackOff() {
        TraceMachine m = still(0);
        long t = 0;
        for (int i = 0; i < 5; i++) t = runIdle(m, t + 1000, Reason.STEPS);
        m.setActive(t, false);
        m.setActive(t + 1000, true);
        assertEquals(0, m.idleChecks());
        assertEquals(State.CHECK, m.state());
    }

    @Test public void aWideFixNearTheEdgeDoesNotLeave() {
        TraceMachine m = still(0);
        m.wake(0, Reason.MOTION);
        m.onFix(1000, LAT + 0.0005, LON, 70, 0, true);    // ~55 m away but +-70 m: could be the same spot
        assertEquals(State.CHECK, m.state());
        m.onFix(2000, LAT + 0.0005, LON, 8, 0, true);     // the same place, now precise: really left
        assertEquals(State.MOVING, m.state());
    }

    @Test public void fastIntervalHasHysteresisAroundFiveMetresPerSecond() {
        TraceMachine m = moving();
        m.onFix(3000, LAT + 0.0011, LON, 5, 6.0, true);
        assertEquals(2000, m.gpsIntervalMs());
        m.onFix(5000, LAT + 0.0012, LON, 5, 4.6, true);   // dips below 5 but stays fast: no GPS restart
        assertEquals(2000, m.gpsIntervalMs());
        m.onFix(7000, LAT + 0.0013, LON, 5, 3.5, true);
        assertEquals(5000, m.gpsIntervalMs());
    }
}
