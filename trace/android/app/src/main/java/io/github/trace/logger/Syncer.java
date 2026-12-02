package io.github.trace.logger;

import android.content.Context;
import android.os.Build;
import android.os.SystemClock;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/** Pairing + upload over HttpURLConnection to the user's Trace server (nothing else). Runs on its own thread. */
final class Syncer {
    private static final int BATCH_ROWS = 500;

    private final Context ctx;
    private final Prefs prefs;
    private final Queue queue;
    private final FlushPolicy policy;
    private final Runnable onChange;
    /** A whole request (DNS + connect + write + read) may take at most this long. DNS has no timeout of its own: a stuck
     *  lookup after leaving Wi-Fi could otherwise hold the one upload slot for as long as it liked. */
    static final long HARD_TIMEOUT_MS = 45_000L;
    private final ExecutorService ex = Executors.newSingleThreadExecutor();
    private final ExecutorService io = Executors.newCachedThreadPool(r -> { Thread t = new Thread(r, "trace-io"); t.setDaemon(true); return t; });
    private volatile HttpURLConnection current;
    private volatile boolean again;
    private final AtomicBoolean uploading = new AtomicBoolean(), pairing = new AtomicBoolean();

    Syncer(Context c, Prefs prefs, Queue queue, FlushPolicy policy, Runnable onChange) {
        this.ctx = c.getApplicationContext(); this.prefs = prefs; this.queue = queue; this.policy = policy; this.onChange = onChange;
    }

    void shutdown() { ex.shutdown(); io.shutdownNow(); }

    private static final class Res { int code; String body = ""; }

    private Res call(String method, String path, String body, String bearer) throws IOException {
        Future<Res> f = io.submit(() -> callBlocking(method, path, body, bearer));
        try {
            return f.get(HARD_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            f.cancel(true);
            HttpURLConnection c = current;
            if (c != null) { try { c.disconnect(); } catch (RuntimeException x) { /* ignore */ } }
            throw new IOException("timeout");
        } catch (ExecutionException e) {
            Throwable t = e.getCause();
            if (t instanceof IOException) throw (IOException) t;
            throw new IOException(String.valueOf(t));
        } catch (InterruptedException e) {
            f.cancel(true);
            Thread.currentThread().interrupt();
            throw new IOException("interrupted");
        }
    }

    private Res callBlocking(String method, String path, String body, String bearer) throws IOException {
        String server = prefs.server();
        if (server == null) throw new IOException("no server");
        HttpURLConnection c = (HttpURLConnection) new URL(server + path).openConnection();
        current = c;
        try {
            c.setRequestMethod(method);
            c.setConnectTimeout(15_000); c.setReadTimeout(30_000);
            c.setRequestProperty("Accept", "application/json");
            if (bearer != null) c.setRequestProperty("Authorization", "Bearer " + bearer);
            if (body != null) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                try (OutputStream o = c.getOutputStream()) { o.write(body.getBytes(StandardCharsets.UTF_8)); }
            }
            Res r = new Res();
            r.code = c.getResponseCode();
            InputStream in = r.code >= 400 ? c.getErrorStream() : c.getInputStream();
            if (in != null) {
                try (InputStream i = in) {
                    ByteArrayOutputStream bo = new ByteArrayOutputStream();
                    byte[] buf = new byte[4096]; int n;
                    while ((n = i.read(buf)) > 0 && bo.size() < 1 << 20) bo.write(buf, 0, n);
                    r.body = bo.toString("UTF-8");
                }
            }
            return r;
        } finally { c.disconnect(); }
    }

    /** One pairing step: hello if there is no live token, status poll if pending. */
    void pairStep() {
        if (prefs.server() == null) return;
        if (!pairing.compareAndSet(false, true)) return;
        ex.execute(() -> {
            try {
                Protocol.Pair p = prefs.pair();
                if (p == Protocol.Pair.NONE) {
                    String token = prefs.token();
                    Res r = call("POST", Protocol.HELLO,
                            Protocol.helloJson(token, Device.profile(), Build.MODEL, Device.versionName(ctx)), null);
                    prefs.setPair(p.afterHello(r.code, r.body));
                } else if (p == Protocol.Pair.PENDING) {
                    Res r = call("GET", Protocol.STATUS, null, prefs.token());
                    Protocol.Pair n = p.afterStatus(r.code, r.body);
                    if (n == Protocol.Pair.APPROVED) prefs.setDevice(Protocol.parseDevice(r.body));
                    if (n == Protocol.Pair.NONE) prefs.forgetToken();
                    prefs.setPair(n);
                }
            } catch (IOException | RuntimeException e) {
                // offline: try again at the next poll
            } finally {
                pairing.set(false);
                onChange.run();
            }
        });
    }

    /** Uploads everything pending (in chunks). Safe to call often. */
    void flush(StatusInfo status) {
        if (prefs.pair() != Protocol.Pair.APPROVED) return;
        if (!uploading.compareAndSet(false, true)) { again = true; return; }   // asked during a run: run once more at its end
        again = false;
        ex.execute(() -> {
            boolean ok = false;
            try {
                while (true) {
                    List<Row> batch = queue.nextBatch(BATCH_ROWS);
                    if (batch.isEmpty()) { policy.onSuccess(SystemClock.elapsedRealtime()); ok = true; break; }
                    status.queue = queue.pending();
                    Res r = call("POST", Protocol.BATCH, Protocol.batchJson(batch, status), prefs.token());
                    long now = System.currentTimeMillis();
                    if (r.code == 200) {
                        long adv = queue.ack(batch, Protocol.parseAck(r.body));
                        if (adv <= 0) { fail("bad ack", now); break; }
                        prefs.setLastUpload(now, "ok, " + batch.size() + " rows");
                        policy.onSuccess(SystemClock.elapsedRealtime());
                    } else {
                        Protocol.Pair n = prefs.pair().afterUpload(r.code);
                        if (n == Protocol.Pair.NONE) prefs.forgetToken();
                        prefs.setPair(n);
                        fail("HTTP " + r.code, now);
                        break;
                    }
                }
            } catch (IOException | RuntimeException e) {
                fail("offline (" + e.getClass().getSimpleName() + ")", System.currentTimeMillis());
            } finally {
                uploading.set(false);
                onChange.run();
            }
            if (ok && again) flush(status);
        });
    }

    private void fail(String why, long wall) {
        policy.onFailure(SystemClock.elapsedRealtime());
        prefs.setLastUpload(wall, "failed: " + why);
    }
}
