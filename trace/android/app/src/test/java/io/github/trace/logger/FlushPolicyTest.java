package io.github.trace.logger;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class FlushPolicyTest {
    @Test public void nothingToSendNeverFlushes() {
        FlushPolicy p = new FlushPolicy(0);
        assertFalse(p.due(0, 10 * FlushPolicy.INTERVAL_MS, true));
    }

    @Test public void flushAt100RowsEvery15MinOrForced() {
        FlushPolicy p = new FlushPolicy(0);
        assertFalse(p.due(99, 1000, false));
        assertTrue(p.due(100, 1000, false));
        assertFalse(p.due(5, FlushPolicy.INTERVAL_MS - FlushPolicy.SLACK_MS - 1, false));
        assertTrue(p.due(5, FlushPolicy.INTERVAL_MS - FlushPolicy.SLACK_MS, false));
        assertTrue(p.due(1, 1000, true));               // charger / Wi-Fi / leave / arrive
    }

    @Test public void successResetsTheFifteenMinuteTimer() {
        FlushPolicy p = new FlushPolicy(0);
        p.onSuccess(FlushPolicy.INTERVAL_MS);
        assertFalse(p.due(5, FlushPolicy.INTERVAL_MS + 1000, false));
        assertTrue(p.due(5, 2 * FlushPolicy.INTERVAL_MS, false));
        assertTrue("a heartbeat that lands a few seconds early still goes up", p.due(1, 2 * FlushPolicy.INTERVAL_MS - 5000, false));
    }

    @Test public void backoffDoublesAndCaps() {
        FlushPolicy p = new FlushPolicy(0);
        p.onFailure(1000);
        assertEquals(1000 + 30_000, p.retryAt());
        p.onFailure(2000);
        assertEquals(2000 + 60_000, p.retryAt());
        p.onFailure(3000);
        assertEquals(3000 + 120_000, p.retryAt());
        for (int i = 0; i < 30; i++) p.onFailure(10_000);
        assertEquals(10_000 + FlushPolicy.BACKOFF_MAX_MS, p.retryAt());
    }

    @Test public void backoffBlocksEvenForcedUntilReset() {
        FlushPolicy p = new FlushPolicy(0);
        p.onFailure(1000);
        assertFalse(p.due(500, 2000, true));
        assertTrue(p.due(500, 31_000, true));
        p.onFailure(31_000);
        assertFalse(p.due(500, 32_000, true));
        p.resetBackoff();                                // new network / charger
        assertTrue(p.due(500, 32_000, true));
    }

    @Test public void successClearsBackoff() {
        FlushPolicy p = new FlushPolicy(0);
        p.onFailure(1000);
        p.onSuccess(40_000);
        assertEquals(0, p.failures());
        assertTrue(p.due(100, 40_001, false));
    }

    // ---- regression: fixes used to wait 25-34 min ----------------------------------------------------

    @Test public void whileMovingItFlushesEveryThreeMinutesNotFifteen() {
        FlushPolicy p = new FlushPolicy(0);
        assertFalse(p.due(30, 100_000, false, true));
        assertTrue(p.due(30, FlushPolicy.MOVING_INTERVAL_MS - FlushPolicy.SLACK_MS, false, true));
        assertFalse("still: the 15 min rule", p.due(30, FlushPolicy.MOVING_INTERVAL_MS, false, false));
    }

    @Test public void afterAFailureTheRetryIsDueByItselfAtRetryAt() {
        FlushPolicy p = new FlushPolicy(0);
        p.onFailure(1_000_000);                           // leave upload failed (network was switching)
        assertEquals(1_000_000 + 30_000, p.nextDue(30, 1_000_001, false));
        assertFalse(p.due(30, 1_000_000 + 29_999, false));
        assertTrue("no force needed: a failure is retried", p.due(30, 1_000_000 + 30_000, false));
    }

    @Test public void backoffNowTopsOutAtFiveMinutes() {
        FlushPolicy p = new FlushPolicy(0);
        for (int i = 0; i < 30; i++) p.onFailure(0);
        assertEquals(5 * 60_000L, p.retryAt());
    }

    @Test public void nextDueIsNeverWithNothingWaiting() {
        FlushPolicy p = new FlushPolicy(0);
        assertEquals(FlushPolicy.NEVER, p.nextDue(0, 5, true));
    }

    @Test public void nextDueFollowsTheIntervalOfTheState() {
        FlushPolicy p = new FlushPolicy(0);
        assertEquals(FlushPolicy.INTERVAL_MS - FlushPolicy.SLACK_MS, p.nextDue(3, 10, false));
        assertEquals(FlushPolicy.MOVING_INTERVAL_MS - FlushPolicy.SLACK_MS, p.nextDue(3, 10, true));
        assertTrue("100 rows: soon, but not a 1 s loop", p.nextDue(100, 10, true) > 1010);
    }

    @Test public void leaveForcesUploadAfterBackoffReset() {
        FlushPolicy p = new FlushPolicy(0);
        for (int i = 0; i < 6; i++) p.onFailure(1000L * i);
        assertFalse(p.due(300, 7000, true));
        p.resetBackoff();                                 // apply() does this for every leave / arrive
        assertTrue(p.due(300, 7000, true));
    }
}
