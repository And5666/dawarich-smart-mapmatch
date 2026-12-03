package io.github.trace.logger;

import java.util.ArrayList;
import java.util.List;

/** In-memory QueueStore for tests. */
final class MemStore implements QueueStore {
    final List<Row> rows = new ArrayList<>();
    final List<Boolean> sent = new ArrayList<>();

    @Override public long append(Row r) { r.seq = rows.size() + 1; rows.add(r); sent.add(false); return r.seq; }
    @Override public List<Row> pending(int limit) {
        List<Row> out = new ArrayList<>();
        for (int i = 0; i < rows.size() && out.size() < limit; i++) if (!sent.get(i)) out.add(rows.get(i));
        return out;
    }
    @Override public int pendingCount() { int n = 0; for (boolean b : sent) if (!b) n++; return n; }
    @Override public void markSent(long acked) { for (int i = 0; i < rows.size(); i++) if (rows.get(i).seq <= acked) sent.set(i, true); }
    @Override public long lastSeq() { return rows.size(); }
    @Override public long lastAcked() { long m = 0; for (int i = 0; i < rows.size(); i++) if (sent.get(i)) m = Math.max(m, rows.get(i).seq); return m; }
}
