package io.github.trace.logger;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebResourceError;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import java.text.DateFormat;
import java.util.Date;

/** Status tab + Viewer tab (WebView on the your Trace server, see Viewer). One activity, no theme tricks. */
public final class MainActivity extends Activity {
    private static final int REQ = 7;
    private Prefs prefs;
    private final Handler h = new Handler(Looper.getMainLooper());
    private LinearLayout statusBox, setupBox;
    private ScrollView statusScroll;
    private FrameLayout mapBox;
    private WebView web;
    private TextView mapError;
    private Button tabStatus, tabMap;
    private TextView setupText, summary, selfTest;
    private Button setupBtn, repairBtn, bgBtn, battBtn, serverBtn, changeServerBtn;
    private EditText serverInput;
    private TextView serverText, serverErr;
    private LinearLayout serverBox;
    private Switch netSwitch;
    private boolean mapLoaded, editingServer;
    private int step = -1;

    private final Runnable refresh = new Runnable() {
        @Override public void run() { refreshStatus(); h.postDelayed(this, 2000); }
    };

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = new Prefs(this);
        buildUi();
        TraceService.start(this, "app");
    }

    @Override protected void onResume() {
        super.onResume();
        TraceService.start(this, "app");
        startService(new Intent(this, TraceService.class).setAction(TraceService.ACTION_POLL));
        h.post(refresh);
        if (web != null && mapBox.getVisibility() == View.VISIBLE) web.onResume();
    }

    @Override protected void onPause() {
        h.removeCallbacks(refresh);
        if (web != null) web.onPause();          // the viewer costs nothing while the app is not on screen
        super.onPause();
    }

    @Override protected void onDestroy() {
        if (web != null) { mapBox.removeView(web); web.destroy(); web = null; }
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        if (mapBox.getVisibility() == View.VISIBLE && web != null && web.canGoBack()) web.goBack();
        else if (mapBox.getVisibility() == View.VISIBLE) showTab(false);
        else super.onBackPressed();
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        TraceService.start(this, "app");
        refreshStatus();
    }

    // ---- UI building ------------------------------------------------------------------------------

    private int dp(int v) { return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics())); }
    private int color(int id) { return getColor(id); }

    private TextView text(String s, int sp, int colorId, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s); t.setTextSize(sp); t.setTextColor(color(colorId));
        if (bold) t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        return t;
    }

    private Button button(String s, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(s); b.setAllCaps(false); b.setOnClickListener(l);
        return b;
    }

    private LinearLayout card() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setPadding(dp(16), dp(14), dp(16), dp(14));
        GradientDrawable g = new GradientDrawable();
        g.setColor(color(R.color.card)); g.setCornerRadius(dp(14));
        c.setBackground(g);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, 0, 0, dp(12));
        c.setLayoutParams(lp);
        return c;
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(color(R.color.bg));
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets i = insets.getInsets(android.view.WindowInsets.Type.systemBars());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return android.view.WindowInsets.CONSUMED;
        });

        FrameLayout content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        // Status tab
        statusScroll = new ScrollView(this);
        statusBox = new LinearLayout(this);
        statusBox.setOrientation(LinearLayout.VERTICAL);
        statusBox.setPadding(dp(16), dp(16), dp(16), dp(8));
        statusScroll.addView(statusBox);
        content.addView(statusScroll);

        statusBox.addView(text("Trace", 26, R.color.text, true));

        serverBox = card();
        serverBox.addView(text("Server address", 16, R.color.text, true));
        serverText = text("Enter the address of your Trace server, for example https://trace.example.org "
                + "(http:// works for a server on your local network).", 14, R.color.muted, false);
        serverBox.addView(serverText);
        serverInput = new EditText(this);
        serverInput.setSingleLine(true);
        serverInput.setHint("https://");
        serverInput.setTextColor(color(R.color.text));
        serverInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        serverBox.addView(serverInput);
        serverErr = text("", 14, R.color.text, false);
        serverErr.setVisibility(View.GONE);
        serverBox.addView(serverErr);
        serverBtn = button("Save and pair", v -> saveServer());
        serverBox.addView(serverBtn);
        statusBox.addView(serverBox);

        setupBox = card();
        setupText = text("", 15, R.color.text, false);
        setupBox.addView(setupText);
        setupBtn = button("Continue", v -> doSetupStep());
        setupBox.addView(setupBtn);
        statusBox.addView(setupBox);

        LinearLayout c1 = card();
        summary = text("", 15, R.color.text, false);
        summary.setLineSpacing(0, 1.2f);
        c1.addView(summary);
        repairBtn = button("Pair again", v -> {
            startService(new Intent(this, TraceService.class).setAction(TraceService.ACTION_REPAIR));
            h.postDelayed(this::refreshStatus, 500);
        });
        c1.addView(repairBtn);
        changeServerBtn = button("Change server", v -> {
            serverInput.setText(prefs.server());
            editingServer = true;
            refreshStatus();
        });
        c1.addView(changeServerBtn);
        statusBox.addView(c1);

        LinearLayout c2 = card();
        bgBtn = button("Background location: open settings", v -> openAppSettings());
        battBtn = button("Battery: set to Unrestricted", v -> openBattery());
        c2.addView(bgBtn);
        c2.addView(battBtn);
        netSwitch = new Switch(this);
        netSwitch.setText("Also use network location (off by default)");
        netSwitch.setTextColor(color(R.color.text));
        netSwitch.setChecked(prefs.networkLocation());
        netSwitch.setOnCheckedChangeListener((v, on) -> prefs.setNetworkLocation(on));
        c2.addView(netSwitch);
        statusBox.addView(c2);

        LinearLayout c3 = card();
        c3.addView(text("Self-test", 16, R.color.text, true));
        selfTest = text("", 14, R.color.muted, false);
        selfTest.setLineSpacing(0, 1.2f);
        c3.addView(selfTest);
        statusBox.addView(c3);

        // Map tab
        mapBox = new FrameLayout(this);
        mapBox.setVisibility(View.GONE);
        content.addView(mapBox);

        // Tab bar
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setBackgroundColor(color(R.color.card));
        tabStatus = tab("Status", v -> showTab(false));
        tabMap = tab("Viewer", v -> showTab(true));
        bar.addView(tabStatus, new LinearLayout.LayoutParams(0, dp(52), 1f));
        bar.addView(tabMap, new LinearLayout.LayoutParams(0, dp(52), 1f));
        root.addView(bar);

        setContentView(root);
        showTab(false);
    }

    private Button tab(String s, View.OnClickListener l) {
        Button b = button(s, l);
        b.setBackgroundColor(Color.TRANSPARENT);
        b.setTextSize(15);
        return b;
    }

    /** Validates the typed address, stores it and starts pairing over (a changed server means a new token). */
    private void saveServer() {
        String url = Protocol.normalizeServer(serverInput.getText().toString());
        if (url == null) {
            serverErr.setText("That is not a valid address. Start with https:// (or http:// on a local network).");
            serverErr.setVisibility(View.VISIBLE);
            return;
        }
        serverErr.setVisibility(View.GONE);
        editingServer = false;
        if (!url.equals(prefs.server())) {
            prefs.setServer(url);
            if (web != null) { mapBox.removeView(web); mapBox.removeView(mapError); web.destroy(); web = null; }
            mapLoaded = false;
        }
        startService(new Intent(this, TraceService.class).setAction(TraceService.ACTION_POLL));
        refreshStatus();
    }

    private void showTab(boolean map) {
        statusScroll.setVisibility(map ? View.GONE : View.VISIBLE);
        mapBox.setVisibility(map ? View.VISIBLE : View.GONE);
        tabStatus.setTextColor(color(map ? R.color.muted : R.color.accent));
        tabMap.setTextColor(color(map ? R.color.accent : R.color.muted));
        if (map && !mapLoaded && prefs.server() != null) { mapLoaded = true; buildWeb(); }
        if (web != null) { if (map) web.onResume(); else web.onPause(); }     // hidden viewer: timers and rendering stop
    }

    private void buildWeb() {
        web = new WebView(this);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);              // only ever on the server origin: every other page is handed to the browser
        ws.setDomStorageEnabled(true);
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(false);
        ws.setGeolocationEnabled(false);
        ws.setSafeBrowsingEnabled(false);           // no Google lookup
        ws.setSupportMultipleWindows(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (android.os.Build.VERSION.SDK_INT >= 33) ws.setAlgorithmicDarkeningAllowed(true);    // follows the system dark mode (the page also has its own dark theme)
        web.setBackgroundColor(color(R.color.bg));
        web.setDownloadListener((url, ua, cd, mime, len) -> openExternal(Uri.parse(url)));
        mapError = text("", 16, R.color.text, false);
        mapError.setGravity(Gravity.CENTER);
        mapError.setPadding(dp(24), dp(24), dp(24), dp(24));
        mapError.setVisibility(View.GONE);
        mapError.setOnClickListener(v -> { mapError.setVisibility(View.GONE); web.setVisibility(View.VISIBLE); web.loadUrl(Viewer.startUrl(prefs.server())); });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (Viewer.allowedPage(prefs.server(), u.getScheme(), u.getHost(), u.getPort(), u.getPath())) return false;
                openExternal(u);
                return true;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (Viewer.allowedRequest(prefs.server(), u.getScheme(), u.getHost(), u.getPort())) return null;
                return new WebResourceResponse("text/plain", "utf-8", 403, "Blocked", null, new java.io.ByteArrayInputStream(new byte[0]));
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) {
                    web.setVisibility(View.GONE);
                    mapError.setText("Cannot reach Trace right now.\nCheck the server address and your connection. Tap to retry.");
                    mapError.setVisibility(View.VISIBLE);
                }
            }
        });
        mapBox.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        mapBox.addView(mapError, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadUrl(Viewer.startUrl(prefs.server()));
    }

    private void openExternal(Uri u) {
        if (!"https".equals(u.getScheme()) && !"http".equals(u.getScheme())) return;     // never intent:, file:, content:
        try { startActivity(new Intent(Intent.ACTION_VIEW, u).addCategory(Intent.CATEGORY_BROWSABLE)); } catch (RuntimeException e) { /* no browser */ }
    }

    // ---- permissions walk -------------------------------------------------------------------------

    private static final String[] STEP_TITLE = {
        "Step 1 of 5: precise location",
        "Step 2 of 5: location all the time",
        "Step 3 of 5: physical activity",
        "Step 4 of 5: notifications",
        "Step 5 of 5: battery unrestricted"};
    private static final String[] STEP_WHY = {
        "Trace logs where you go. Choose Precise and While using the app first.",
        "Choose \"Allow all the time\" so logging continues with the screen off.",
        "Step detection wakes the GPS only when you really start moving.",
        "Shows the small ongoing notification (needed for the logger to stay alive).",
        "Set Battery to Unrestricted so Android does not stop the logger."};

    private boolean stepDone(int s) {
        switch (s) {
            case 0: return Device.has(this, Manifest.permission.ACCESS_FINE_LOCATION);
            case 1: return Device.has(this, Manifest.permission.ACCESS_BACKGROUND_LOCATION);
            case 2: return Device.has(this, Manifest.permission.ACTIVITY_RECOGNITION);
            case 3: return Device.has(this, Manifest.permission.POST_NOTIFICATIONS);
            default: return getSystemService(android.os.PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
        }
    }

    private int firstOpenStep() { for (int i = 0; i < 5; i++) if (!stepDone(i)) return i; return -1; }

    private void doSetupStep() {
        int s = firstOpenStep();
        if (s < 0) return;
        switch (s) {
            case 0: requestPermissions(new String[] {Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION}, REQ); break;
            case 1:
                if (shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_BACKGROUND_LOCATION) || triedBackground) openAppSettings();
                else { triedBackground = true; requestPermissions(new String[] {Manifest.permission.ACCESS_BACKGROUND_LOCATION}, REQ); }
                break;
            case 2: requestPermissions(new String[] {Manifest.permission.ACTIVITY_RECOGNITION}, REQ); break;
            case 3: requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, REQ); break;
            default: openBattery();
        }
    }

    private boolean triedBackground;

    private void openAppSettings() {
        startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getPackageName(), null)));
    }

    private void openBattery() {
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.fromParts("package", getPackageName(), null)));
        } catch (RuntimeException e) {
            openAppSettings();
        }
    }

    // ---- status refresh ---------------------------------------------------------------------------

    private static String yn(boolean b) { return b ? "yes" : "no"; }

    private String when(long ms) {
        return ms <= 0 ? "never" : DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.MEDIUM).format(new Date(ms));
    }

    private void refreshStatus() {
        int s = firstOpenStep();
        setupBox.setVisibility(s < 0 ? View.GONE : View.VISIBLE);
        if (s >= 0) { setupText.setText(STEP_TITLE[s] + "\n" + STEP_WHY[s]); setupBtn.setText(s == 4 || (s == 1 && triedBackground) ? "Open settings" : "Allow"); }

        boolean hasServer = prefs.server() != null;
        serverBox.setVisibility(!hasServer || editingServer ? View.VISIBLE : View.GONE);
        changeServerBtn.setVisibility(hasServer && !editingServer ? View.VISIBLE : View.GONE);
        Protocol.Pair p = prefs.pair();
        String pairTxt;
        switch (p) {
            case APPROVED: pairTxt = "paired" + (prefs.device() == null ? "" : " (" + prefs.device() + ")"); break;
            case PENDING: pairTxt = "waiting for approval: open your Trace server > Settings > Devices and approve this phone"; break;
            case DENIED: pairTxt = "denied"; break;
            default: pairTxt = "not paired yet (connecting)"; break;
        }
        if (!hasServer) pairTxt = "enter your server address above";
        int queue = SqlStore.get(this).pendingCount();
        float acc = prefs.lastFixAcc();
        String fix = prefs.lastFixTs() <= 0 ? "none yet" : when(prefs.lastFixTs()) + (acc >= 0 ? ", accuracy " + Math.round(acc) + " m" : "");
        String up = prefs.lastUploadTs() <= 0 ? "never" : when(prefs.lastUploadTs()) + " (" + prefs.lastUploadMsg() + ")";
        summary.setText("Server: " + (hasServer ? prefs.server() : "not set") + "\nPairing: " + pairTxt + "\nState: " + prefs.state() + "\nLast fix: " + fix
                + "\nLast upload: " + up + "\nQueue: " + queue + " rows waiting\nProfile: " + Device.profile());
        repairBtn.setVisibility(p == Protocol.Pair.DENIED ? View.VISIBLE : View.GONE);

        StatusInfo si = Device.selfTest(this, prefs.started(), queue);
        bgBtn.setVisibility(si.backgroundLocation ? View.GONE : View.VISIBLE);
        battBtn.setVisibility(si.batteryUnrestricted ? View.GONE : View.VISIBLE);
        selfTest.setText("Significant motion: " + yn(si.significantMotion) + (si.significantMotion ? " (wake-up: " + yn(si.sigWakeup) + ")" : "")
                + "\nStep detector: " + yn(si.stepDetector) + ", step counter: " + yn(si.stepCounter)
                + "\nGNSS batch size: " + si.gnssBatchSize + ", network provider: " + yn(si.networkProvider)
                + "\nPrecise location: " + yn(si.fineLocation) + ", all the time: " + yn(si.backgroundLocation)
                + "\nActivity recognition: " + yn(si.activityRecognition) + ", notifications: " + yn(si.notifications)
                + "\nBattery unrestricted: " + yn(si.batteryUnrestricted)
                + "\nStarted: " + si.started + ", version " + si.appVersion);
    }
}
