package io.github.trace.logger;

import android.app.ActivityManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorManager;
import android.location.LocationManager;
import android.os.BatteryManager;
import android.os.PowerManager;
import android.os.Process;
import android.os.SystemClock;
import android.Manifest;

/** Android lookups: battery, profile id, permissions, the self-test. */
final class Device {
    private Device() {}

    /** Android user id of this install (0 = owner). */
    static int profile() { return Process.myUid() / 100000; }

    /** {level 0..1, charging 0/1} */
    static double[] battery(Context c) {
        Intent i = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (i == null) return new double[] {Double.NaN, 0};
        int lvl = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
        int plug = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0);
        return new double[] {lvl < 0 ? Double.NaN : lvl / (double) scale, plug != 0 ? 1 : 0};
    }

    static boolean has(Context c, String perm) { return c.checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED; }

    static String versionName(Context c) {
        try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; }
        catch (PackageManager.NameNotFoundException e) { return "?"; }
    }

    static StatusInfo selfTest(Context c, String started, int queue) {
        StatusInfo s = new StatusInfo();
        s.appVersion = versionName(c); s.started = started; s.queue = queue;
        SensorManager sm = (SensorManager) c.getSystemService(Context.SENSOR_SERVICE);
        Sensor sig = sm.getDefaultSensor(Sensor.TYPE_SIGNIFICANT_MOTION);
        s.significantMotion = sig != null;
        s.sigWakeup = sig != null && sig.isWakeUpSensor();
        s.stepDetector = sm.getDefaultSensor(Sensor.TYPE_STEP_DETECTOR) != null;
        s.stepCounter = sm.getDefaultSensor(Sensor.TYPE_STEP_COUNTER) != null;
        LocationManager lm = (LocationManager) c.getSystemService(Context.LOCATION_SERVICE);
        // getGnssBatchSize() is not in the public SDK: ask by reflection, -1 = not available to apps
        try { s.gnssBatchSize = ((Number) LocationManager.class.getMethod("getGnssBatchSize").invoke(lm)).intValue(); }
        catch (ReflectiveOperationException | RuntimeException e) { s.gnssBatchSize = -1; }
        try {
            s.networkProvider = lm.getAllProviders().contains(LocationManager.NETWORK_PROVIDER)
                    && lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER);
        } catch (RuntimeException e) { s.networkProvider = false; }
        s.fineLocation = has(c, Manifest.permission.ACCESS_FINE_LOCATION);
        s.backgroundLocation = has(c, Manifest.permission.ACCESS_BACKGROUND_LOCATION);
        s.activityRecognition = has(c, Manifest.permission.ACTIVITY_RECOGNITION);
        s.notifications = has(c, Manifest.permission.POST_NOTIFICATIONS);
        PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
        s.batteryUnrestricted = pm.isIgnoringBatteryOptimizations(c.getPackageName());
        return s;
    }

    static long uptimeBootEpochSeconds() { return (System.currentTimeMillis() - SystemClock.elapsedRealtime()) / 1000; }
}
