package io.github.trace.logger;

import java.util.List;

/** Storage behind the queue (SQLite on the phone, in memory in tests). Rows are never deleted. */
interface QueueStore {
    /** Stores the row, assigns the next seq (strictly increasing), returns it. */
    long append(Row r);
    /** Unsent rows, oldest first. */
    List<Row> pending(int limit);
    int pendingCount();
    /** Marks every row with seq <= acked as sent. */
    void markSent(long acked);
    long lastSeq();
    /** Highest seq marked sent (0 = none). */
    long lastAcked();
}
