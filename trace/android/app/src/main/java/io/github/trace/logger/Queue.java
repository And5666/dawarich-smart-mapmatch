package io.github.trace.logger;

import java.util.List;

/** Queue rules: one seq for fixes and heartbeats; sent only after the server's acked_seq; nothing deleted. */
final class Queue {
    private final QueueStore store;

    Queue(QueueStore store) { this.store = store; }

    long add(Row r) { return store.append(r); }
    int pending() { return store.pendingCount(); }
    List<Row> nextBatch(int max) { return store.pending(max); }

    /**
     * Applies an acked_seq for a batch that was sent. The ack is clamped to the batch (rows that were not
     * sent can never be marked). Returns how many seq values of progress it made (0 = no progress: stale,
     * negative or unparseable ack).
     */
    long ack(List<Row> batch, long acked) {
        if (batch.isEmpty() || acked < 0) return 0;
        long eff = Math.min(acked, batch.get(batch.size() - 1).seq);
        long before = store.lastAcked();
        if (eff <= before) return 0;
        store.markSent(eff);
        return eff - before;
    }
}
