package io.github.trace.logger;

import android.Manifest;
import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.TriggerEvent;
import android.hardware.TriggerEventListener;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.UserManager;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import java.text.DateFormat;
import java.util.Date;

/** The one always-on foreground service (type location). Everything runs on the main thread; uploads on Syncer's thread. */
public final class TraceService extends Service {
    static final String ACTION_TICK = "io.github.trace.logger.TICK", ACTION_POLL = "io.github.trace.logger.POLL", ACTION_REPAIR = "io.github.trace.logger.REPAIR";
    private static final String CHANNEL = "trace", EXTRA_WHY = "why";
    private static final int NOTIF_ID = 1;
    private static final long PAIR_POLL_MS = 30_000L;
    private static final long STEP_LATENCY_US = 60_000_000L;

    /** Starts the service from an activity, boot or update. Never throws. */
    static void start(Context c, String why) {
        if (!Device.has(c, Manifest.permission.ACCESS_FINE_LOCATION)) return;   // Android 14+: location FGS needs it
        try { c.startForegroundService(new Intent(c, TraceService.class).putExtra(EXTRA_WHY, why)); }
        catch (RuntimeException e) { /* background start refused: the next app open or boot retries */ }
    }

    private final Handler h = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private Queue queue;
    private FlushPolicy policy;
    private Syncer syncer;
    private TraceMachine machine;
    private LocationManager lm;
    private SensorManager sm;
    private AlarmManager am;
    private NotificationManager nm;
    private ConnectivityManager cm;
    private Sensor sigSensor, stepSensor;
    private boolean stepsRegistered, dead, receiversUp, netCbUp;
    private long curInterval = -1;
    private TraceMachine.State lastState = TraceMachine.State.STILL;
    private boolean gpsAsked, netAsked;
    private long scheduledDl = -1, lastMoveFlushCheck, lastFixSaved;
    private String lastNotifText = "";
    private boolean netValidated, userRxUp;

    private final Runnable tickRun = this::tick;
    private final Runnable pairRun = new Runnable() {
        @Override public void run() {
            Protocol.Pair p = prefs.pair();
            if (p == Protocol.Pair.NONE || p == Protocol.Pair.PENDING) { syncer.pairStep(); h.postDelayed(this, PAIR_POLL_MS); waitedForPair = true; }
            else if (p == Protocol.Pair.APPROVED && waitedForPair) {
                // just approved: say hello at once (the batch carries the self-test) instead of waiting up to 15 min
                waitedForPair = false;
                heartbeat(SystemClock.elapsedRealtime(), "PAIRED");
                policy.resetBackoff();
                flush(true);
            }
        }
    };
    private boolean waitedForPair;

    private void heartbeat(long now, String state) {
        double[] b = Device.battery(this);
        queue.add(Row.heartbeat(System.currentTimeMillis(), state, b[0], b[1] != 0));
        machine.rowWritten(now);
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        prefs = new Prefs(this);
        nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Trace", NotificationManager.IMPORTANCE_LOW));
        try {
            startForeground(NOTIF_ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION);
        } catch (RuntimeException e) {
            dead = true; stopSelf(); return;
        }
        long now = SystemClock.elapsedRealtime();
        queue = new Queue(SqlStore.get(this));
        policy = new FlushPolicy(now);
        syncer = new Syncer(this, prefs, queue, policy, () -> h.post(this::refreshNotification));
        lm = (LocationManager) getSystemService(LOCATION_SERVICE);
        sm = (SensorManager) getSystemService(SENSOR_SERVICE);
        am = (AlarmManager) getSystemService(ALARM_SERVICE);
        cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
        sigSensor = sm.getDefaultSensor(Sensor.TYPE_SIGNIFICANT_MOTION);
        stepSensor = sm.getDefaultSensor(Sensor.TYPE_STEP_DETECTOR);
        machine = new TraceMachine(sensorsOk(), now);
        machine.setActive(now, isForegroundUser());
        if (prefs.hasAnchor()) machine.setAnchor(prefs.anchorLat(), prefs.anchorLon());
        armSigMotion();
        registerSteps();
        IntentFilter f = new IntentFilter();
        f.addAction(Intent.ACTION_POWER_CONNECTED);
        f.addAction(Intent.ACTION_POWER_DISCONNECTED);
        registerReceiver(power, f);
        receiversUp = true;
        IntentFilter u = new IntentFilter();
        u.addAction(Intent.ACTION_USER_FOREGROUND);
        u.addAction(Intent.ACTION_USER_BACKGROUND);
        registerReceiver(userRx, u);
        userRxUp = true;
        try { cm.registerDefaultNetworkCallback(netCb); netCbUp = true; } catch (RuntimeException e) { /* no network callbacks */ }
        machine.wake(now, TraceMachine.Reason.START);
        if (!machine.active()) { heartbeat(now, "PAUSED"); flush(true); }   // other profile in front: say hello, no GPS
        h.post(pairRun);
        apply();
    }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        if (dead) return START_NOT_STICKY;
        String why = i == null ? null : i.getStringExtra(EXTRA_WHY);
        if (why != null) prefs.setStarted(why + "@" + Device.uptimeBootEpochSeconds());
        String a = i == null ? null : i.getAction();
        if (ACTION_TICK.equals(a)) tick();
        else if (ACTION_REPAIR.equals(a)) { prefs.forgetToken(); h.removeCallbacks(pairRun); h.post(pairRun); }
        else if (ACTION_POLL.equals(a)) { h.removeCallbacks(pairRun); h.post(pairRun); flush(true); }
        else { registerSteps(); flush(false); }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        h.removeCallbacksAndMessages(null);
        if (!dead) {
            stopGps();
            try { sm.cancelTriggerSensor(sigListener, sigSensor); } catch (RuntimeException e) { /* ignore */ }
            sm.unregisterListener(stepListener);
            if (receiversUp) unregisterReceiver(power);
            if (userRxUp) unregisterReceiver(userRx);
            if (netCbUp) cm.unregisterNetworkCallback(netCb);
            am.cancel(tickIntent());
            syncer.shutdown();
        }
        super.onDestroy();
    }

    // ---- sensors / system callbacks -------------------------------------------------------------

    private boolean sensorsOk() {
        return sigSensor != null || (stepSensor != null && Device.has(this, Manifest.permission.ACTIVITY_RECOGNITION));
    }

    private void armSigMotion() {
        if (sigSensor == null) return;
        try { sm.requestTriggerSensor(sigListener, sigSensor); } catch (RuntimeException e) { /* ignore */ }
    }

    private void registerSteps() {
        if (stepSensor == null || stepsRegistered || !Device.has(this, Manifest.permission.ACTIVITY_RECOGNITION)) return;
        try { stepsRegistered = sm.registerListener(stepListener, stepSensor, SensorManager.SENSOR_DELAY_NORMAL, (int) STEP_LATENCY_US); }
        catch (RuntimeException e) { stepsRegistered = false; }
    }

    private final TriggerEventListener sigListener = new TriggerEventListener() {
        @Override public void onTrigger(TriggerEvent e) {
            armSigMotion();     // one-shot sensor: re-arm after every trigger
            machine.wake(SystemClock.elapsedRealtime(), TraceMachine.Reason.MOTION);
            apply();
        }
    };

    private final SensorEventListener stepListener = new SensorEventListener() {
        @Override public void onSensorChanged(SensorEvent e) {
            long now = SystemClock.elapsedRealtime();
            machine.onStep(now, e.timestamp / 1_000_000L);
            apply();
        }
        @Override public void onAccuracyChanged(Sensor s, int a) {}
    };

    /** Android gives location only to the foreground user: in the other profile GPS can never fix, so do not run it. */
    private boolean isForegroundUser() {
        try { return getSystemService(UserManager.class).isUserForeground(); } catch (RuntimeException | LinkageError e) { return true; }
    }

    private final BroadcastReceiver userRx = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) {
            long now = SystemClock.elapsedRealtime();
            machine.setActive(now, Intent.ACTION_USER_FOREGROUND.equals(i.getAction()));
            apply();
        }
    };

    private final BroadcastReceiver power = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) {
            policy.resetBackoff();
            machine.wake(SystemClock.elapsedRealtime(), TraceMachine.Reason.CHARGER);
            apply();
            flush(true);
        }
    };

    private final ConnectivityManager.NetworkCallback netCb = new ConnectivityManager.NetworkCallback() {
        /** Validated = the internet really works on it. The try at onAvailable is often too early (DNS, VPN, captive check). */
        @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities c) {
            boolean v = c.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED);
            h.post(() -> {
                boolean was = netValidated;
                netValidated = v;
                if (v && !was) { policy.resetBackoff(); flush(true); }
            });
        }
        @Override public void onLost(Network n) { h.post(() -> netValidated = false); }
        @Override public void onAvailable(Network n) {
            h.post(() -> {
                policy.resetBackoff();
                machine.wake(SystemClock.elapsedRealtime(), TraceMachine.Reason.NETWORK);
                apply();
                flush(true);
                Protocol.Pair p = prefs.pair();
                if (p == Protocol.Pair.NONE || p == Protocol.Pair.PENDING) syncer.pairStep();
            });
        }
    };

    // ---- location ---------------------------------------------------------------------------------

    private final LocationListener locListener = new LocationListener() {
        @Override public void onLocationChanged(Location l) { onFix(l); }
    };

    private void startGps(long interval) {
        try {
            lm.requestLocationUpdates(LocationManager.GPS_PROVIDER, interval, 0f, locListener, Looper.getMainLooper());
            gpsAsked = true;
        } catch (RuntimeException e) { gpsAsked = false; }
        if (prefs.networkLocation()) {
            try {
                if (lm.getAllProviders().contains(LocationManager.NETWORK_PROVIDER)) {
                    lm.requestLocationUpdates(LocationManager.NETWORK_PROVIDER, Math.max(interval, 5000), 0f, locListener, Looper.getMainLooper());
                    netAsked = true;
                }
            } catch (RuntimeException e) { netAsked = false; }
        }
    }

    private void stopGps() {
        if (gpsAsked || netAsked) { try { lm.removeUpdates(locListener); } catch (RuntimeException e) { /* ignore */ } }
        gpsAsked = false; netAsked = false;
    }

    private void onFix(Location l) {
        long now = SystemClock.elapsedRealtime();
        boolean gps = LocationManager.GPS_PROVIDER.equals(l.getProvider());
        double acc = l.hasAccuracy() ? l.getAccuracy() : 0;
        TraceMachine.State before = machine.state();
        machine.onFix(now, l.getLatitude(), l.getLongitude(), acc, l.hasSpeed() ? l.getSpeed() : Double.NaN, gps);
        boolean transition = before != machine.state();
        if (machine.shouldRecord(now, transition)) {
            double[] b = Device.battery(this);
            Row r = Row.fix(l.getTime(), (transition && before == TraceMachine.State.CHECK ? TraceMachine.State.MOVING : machine.state()).name(),
                    l.getLatitude(), l.getLongitude(), l.hasAccuracy() ? (double) l.getAccuracy() : null,
                    l.hasAltitude() ? l.getAltitude() : null,
                    l.hasVerticalAccuracy() ? (double) l.getVerticalAccuracyMeters() : null,
                    l.hasSpeed() ? (double) l.getSpeed() : null,
                    l.hasBearing() ? (double) l.getBearing() : null,
                    gps ? "gps" : l.getProvider(), b[0], b[1] != 0);
            queue.add(r);
            machine.rowWritten(now);
            if (now - lastFixSaved >= 15_000L || transition) { lastFixSaved = now; prefs.setLastFix(l.getTime(), l.hasAccuracy() ? l.getAccuracy() : -1f); }
        }
        if (machine.state() == TraceMachine.State.MOVING && now - lastMoveFlushCheck >= 30_000L) {
            lastMoveFlushCheck = now;       // while moving nothing else asks: 100 rows or 3 min, whichever first
            flush(false);
        }
        apply();
    }

    // ---- loop -------------------------------------------------------------------------------------

    private PendingIntent tickIntent() {
        return PendingIntent.getService(this, 0, new Intent(this, TraceService.class).setAction(ACTION_TICK),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private void tick() {
        long now = SystemClock.elapsedRealtime();
        scheduledDl = -1;                        // this timer has fired: apply() must set the next one
        machine.setSensorsOk(sensorsOk());
        registerSteps();
        machine.tick(now);
        if (machine.takeNoFixRow()) heartbeat(now, "NOFIX");
        else if (machine.heartbeatDue(now)) heartbeat(now, machine.active() ? machine.state().name() : "PAUSED");
        flush(false);
        apply();
    }

    /** Re-reads what the machine wants: GPS on/off + interval, next deadline, notification, upload-now. */
    private void apply() {
        if (dead) return;
        long now = SystemClock.elapsedRealtime();
        long iv = machine.gpsIntervalMs();
        if (iv != curInterval) {
            stopGps();
            if (iv > 0) startGps(iv);
            curInterval = iv;
        }
        TraceMachine.State s = machine.state();
        if (s != lastState) {
            lastState = s;
            prefs.setState(s.name());
            if (s == TraceMachine.State.STILL && machine.hasAnchor()) prefs.setAnchor(machine.anchorLat(), machine.anchorLon());
            armSigMotion();
        }
        if (machine.takeUploadNow()) { policy.resetBackoff(); flush(true); }
        long dl = machine.nextDeadline(now);
        long fd = policy.nextDue(queue.pending(), now, s == TraceMachine.State.MOVING);   // retry after a failure, moving interval
        if (fd != FlushPolicy.NEVER && prefs.pair() == Protocol.Pair.APPROVED) dl = Math.min(dl, fd);
        if (dl != scheduledDl) {                 // one timer, only re-set when the deadline really moved (apply runs on every fix)
            scheduledDl = dl;
            h.removeCallbacks(tickRun);
            if (dl != TraceMachine.NEVER) {
                long delay = Math.max(1000, dl - now);
                h.postDelayed(tickRun, delay);
                // inexact + allowed in Doze: no exact-alarm permission; may run late, never early
                am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, now + delay, tickIntent());
            } else am.cancel(tickIntent());
        }
        refreshNotification();
    }

    private void flush(boolean forced) {
        long now = SystemClock.elapsedRealtime();
        if (policy.due(queue.pending(), now, forced, machine.state() == TraceMachine.State.MOVING)) {
            syncer.flush(Device.selfTest(this, prefs.started(), queue.pending()));
        }
    }

    // ---- notification -----------------------------------------------------------------------------

    private void refreshNotification() {
        if (dead) return;
        try {
            Notification n = notification();
            String key = n.extras.getString(Notification.EXTRA_TITLE) + "|" + n.extras.getString(Notification.EXTRA_TEXT);
            if (key.equals(lastNotifText)) return;       // apply() runs on every fix: only re-post when the text changed
            lastNotifText = key;
            nm.notify(NOTIF_ID, n);
        } catch (RuntimeException e) { /* ignore */ }
    }

    private Notification notification() {
        String up = "no upload yet";
        if (prefs != null && prefs.lastUploadTs() > 0) {
            up = (prefs.lastUploadMsg().startsWith("failed") ? "upload failed " : "uploaded ")
                    + DateFormat.getTimeInstance(DateFormat.SHORT).format(new Date(prefs.lastUploadTs()));
        }
        String pair = prefs == null ? "" : prefs.pair() == Protocol.Pair.APPROVED ? "" : " (" + prefs.pair().name().toLowerCase() + ")";
        String st = machine == null ? "STILL" : machine.active() ? machine.state().name() : "paused";
        if (machine != null && !machine.active()) up = "other profile is in front; " + up;
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Trace " + st.toLowerCase() + pair).setContentText(up)
                .setOngoing(true).setOnlyAlertOnce(true).setShowWhen(false).setContentIntent(open)
                .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE).build();
    }
}
