package io.github.trace.logger;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.util.List;
import org.junit.Test;

public class QueueTest {
    private Row fix() { return Row.fix(1, "MOVING", 1, 2, 5.0, null, null, null, null, "gps", 0.5, false); }
    private Row beat() { return Row.heartbeat(2, "STILL", 0.5, false); }

    @Test public void oneStrictlyIncreasingSeqForFixesAndHeartbeats() {
        Queue q = new Queue(new MemStore());
        assertEquals(1, q.add(fix()));
        assertEquals(2, q.add(beat()));
        assertEquals(3, q.add(fix()));
    }

    @Test public void ackMarksSentAndKeepsRows() {
        MemStore s = new MemStore();
        Queue q = new Queue(s);
        for (int i = 0; i < 5; i++) q.add(i % 2 == 0 ? fix() : beat());
        List<Row> b = q.nextBatch(3);
        assertEquals(3, b.size());
        assertEquals(3, q.ack(b, 3));
        assertEquals(2, q.pending());
        assertEquals(5, s.rows.size());                 // nothing deleted
        assertEquals(4, q.nextBatch(10).get(0).seq);
    }

    @Test public void nothingMarkedWithoutAck() {
        Queue q = new Queue(new MemStore());
        q.add(fix()); q.add(fix());
        q.nextBatch(10);                                 // upload failed: no ack call
        assertEquals(2, q.pending());
    }

    @Test public void partialAckLeavesTheRest() {
        Queue q = new Queue(new MemStore());
        for (int i = 0; i < 4; i++) q.add(fix());
        List<Row> b = q.nextBatch(10);
        assertEquals(2, q.ack(b, 2));
        assertEquals(2, q.pending());
    }

    @Test public void ackBeyondBatchIsClamped() {
        Queue q = new Queue(new MemStore());
        for (int i = 0; i < 4; i++) q.add(fix());
        List<Row> b = q.nextBatch(2);
        assertEquals(2, q.ack(b, 999));
        assertEquals(2, q.pending());                    // rows 3,4 were never sent
    }

    @Test public void staleOrBadAcksMakeNoProgress() {
        Queue q = new Queue(new MemStore());
        for (int i = 0; i < 3; i++) q.add(fix());
        List<Row> b = q.nextBatch(10);
        assertEquals(0, q.ack(b, -1));
        assertEquals(0, q.ack(b, 0));
        assertEquals(3, q.pending());
        assertEquals(3, q.ack(b, 3));
        assertEquals(0, q.ack(b, 2));                    // duplicate / older ack
        assertEquals(0, q.pending());
    }

    @Test public void seqKeepsGrowingAfterAcks() {
        Queue q = new Queue(new MemStore());
        q.add(fix());
        q.ack(q.nextBatch(10), 1);
        assertEquals(2, q.add(fix()));
        assertTrue(q.nextBatch(10).get(0).seq == 2);
    }

    @Test public void emptyBatchAckIsNoop() {
        Queue q = new Queue(new MemStore());
        assertEquals(0, q.ack(q.nextBatch(10), 5));
    }
}
