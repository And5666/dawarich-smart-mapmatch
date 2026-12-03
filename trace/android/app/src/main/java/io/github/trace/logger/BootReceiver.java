package io.github.trace.logger;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** BOOT_COMPLETED and MY_PACKAGE_REPLACED (in every profile where Trace is installed) start the logger again. */
public final class BootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        String a = i.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(a)) TraceService.start(c, "boot");
        else if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(a)) TraceService.start(c, "update");
    }
}
