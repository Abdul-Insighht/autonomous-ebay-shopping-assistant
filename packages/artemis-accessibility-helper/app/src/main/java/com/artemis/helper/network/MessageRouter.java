package com.artemis.helper.network;

import android.util.Log;

import com.artemis.helper.ArtemisAccessibilityService;
import com.artemis.helper.GestureController;
import com.artemis.helper.HierarchyDumper;
import com.artemis.helper.webview.WebTaskActivity;

import org.json.JSONObject;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Routes cloud commands to local device handlers.
 *
 * <p>When the cloud sends {@code request_screen} or {@code execute_action},
 * this router dispatches to the existing {@link HierarchyDumper} and
 * {@link GestureController} — the same code that already works without ADB
 * via the AccessibilityService APIs.
 */
public class MessageRouter {

    private static final String TAG = "ArtemisMessageRouter";

    private static volatile MessageRouter instance;

    private ArtemisAccessibilityService a11yService;

    // Bounded executor pool preventing thread exhaustion
    private static final ExecutorService ROUTER_EXECUTOR = Executors.newFixedThreadPool(4);
    // One physical mutation at a time on this device. Screen observations can
    // still use the read pool, but actions must not race each other.
    private static final ExecutorService ACTION_EXECUTOR = Executors.newSingleThreadExecutor();

    // LRU cache of recently processed command IDs (deduplication)
    private static final int MAX_PROCESSED_COMMANDS = 256;
    private final Set<String> processedCommandIds = Collections.newSetFromMap(
            new LinkedHashMap<String, Boolean>(MAX_PROCESSED_COMMANDS, 0.75f, true) {
                @Override
                protected boolean removeEldestEntry(Map.Entry<String, Boolean> eldest) {
                    return size() > MAX_PROCESSED_COMMANDS;
                }
            }
    );

    // Monotonically increasing state version tracking device observation generations
    private final AtomicInteger currentStateVersion = new AtomicInteger(1);
    private final AtomicBoolean manualControlActive = new AtomicBoolean(false);

    private MessageRouter() {}

    public static MessageRouter getInstance() {
        return instance;
    }

    public boolean isManualControlActive() {
        return manualControlActive.get();
    }

    public void setManualControlActive(boolean active) {
        manualControlActive.set(active);
    }

    public int getCurrentStateVersion() {
        return currentStateVersion.get();
    }

    public int notifyWindowStateChanged() {
        int v = currentStateVersion.incrementAndGet();
        Log.d(TAG, "Window state changed -> state_version incremented to " + v);
        return v;
    }

    public static MessageRouter init(ArtemisAccessibilityService service) {
        synchronized (MessageRouter.class) {
            instance = new MessageRouter();
            instance.a11yService = service;
        }
        return instance;
    }

    /**
     * Route an incoming cloud message to the appropriate local handler.
     * Uses a bounded thread pool and guarantees a failure response on uncaught errors.
     */
    public void route(final JSONObject message) {
        ExecutorService executor = "execute_action".equals(message.optString("type", ""))
                ? ACTION_EXECUTOR : ROUTER_EXECUTOR;
        executor.execute(() -> {
            String requestId = message.optString("request_id", "");
            String type = message.optString("type", "");
            try {
                routeInternal(message);
            } catch (Throwable t) {
                Log.e(TAG, "Uncaught error routing message: " + t.getMessage(), t);
                CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
                if (ws != null && !requestId.isEmpty()) {
                    if ("request_screen".equals(type)) {
                        ws.sendScreenResponse(requestId, errorResponse("Internal router error: " + t.getMessage()));
                    } else {
                        ws.sendActionResult(requestId, message.optString("command_id", ""), currentStateVersion.get(), false, "Internal router error: " + t.getMessage());
                    }
                }
            }
        });
    }

    private void routeInternal(JSONObject message) {
        String type = message.optString("type", "");
        String requestId = message.optString("request_id", "");

        CloudWebSocketClient ws = CloudWebSocketClient.getInstance();

        switch (type) {
            case "request_screen":
                handleScreenRequest(requestId, message, ws);
                break;

            case "execute_action":
                handleActionRequest(requestId, message, ws);
                break;

            case "resume_requested":
            case "request_resume":
                handleResumeRequest(requestId, message, ws);
                break;

            default:
                Log.w(TAG, "Unknown message type to route: " + type);
                break;
        }
    }

    // ── Screen capture ───────────────────────────────────────────────────

    private void handleScreenRequest(String requestId, JSONObject message,
                                     CloudWebSocketClient ws) {
        try {
            if (a11yService == null) {
                ws.sendScreenResponse(requestId, errorResponse("AccessibilityService not available"));
                return;
            }

            // Use existing HierarchyDumper to capture screen + hierarchy atomically
            HierarchyDumper.DumpOptions options = HierarchyDumper.DumpOptions.forSnapshot();
            options.wantElements = true;
            JSONObject snapshot = HierarchyDumper.dumpAtomicSnapshot(a11yService, options);

            // Sensitive screen detection & protection
            boolean isSensitive = snapshot.optBoolean("sensitive_screen", false);
            if (isSensitive) {
                manualControlActive.set(true);
                try {
                    com.artemis.helper.voice.SpeechRecognizerHelper.getInstance().setSensitiveSuppressed(true);
                } catch (Exception ignored) {}
                try {
                    com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
                    if (orb != null) {
                        orb.updateStatus("manual_takeover_required");
                        orb.setTouchPassThrough(false); // Guarantee Orb resume control is touchable during takeover
                    }
                } catch (Exception ignored) {}

                // Notify backend of required manual takeover
                JSONObject takeover = new JSONObject();
                takeover.put("type", "manual_takeover");
                takeover.put("status", "MANUAL_TAKEOVER_REQUIRED");
                takeover.put("barrier_type", snapshot.optString("barrier_type", "SENSITIVE_BARRIER"));
                takeover.put("reason", snapshot.optString("sensitive_reason", "Sensitive barrier detected on screen."));
                takeover.put("package", snapshot.optString("package", ""));
                takeover.put("activity", snapshot.optString("activity", ""));
                ws.sendJson(takeover);
            }

            // The snapshot already has: xml, elements, screenshot (base64), width, height
            // Rename "screenshot" to "screenshot_base64" for the protocol
            if (snapshot.has("screenshot")) {
                snapshot.put("screenshot_base64", snapshot.optString("screenshot", ""));
            }

            int version = currentStateVersion.incrementAndGet();
            snapshot.put("protocol_version", 1);
            snapshot.put("state_version", version);

            ws.sendScreenResponse(requestId, snapshot);
            Log.d(TAG, "Screen response sent for request: " + requestId);

        } catch (Exception e) {
            Log.e(TAG, "Screen capture failed", e);
            try {
                ws.sendScreenResponse(requestId, errorResponse("Screen capture failed: " + e.getMessage()));
            } catch (Exception ignored) {}
        }
    }

    // ── Action execution ─────────────────────────────────────────────────

    private void handleActionRequest(String requestId, JSONObject message,
                                     CloudWebSocketClient ws) {
        String cmd = message.optString("cmd", "");
        String commandId = message.optString("command_id", requestId);
        int expectedStateVersion = message.optInt("state_version", -1);
        int currentVersion = currentStateVersion.get();

        // 1. Deduplication check (guard against double-execution)
        if (commandId != null && !commandId.isEmpty()) {
            synchronized (processedCommandIds) {
                if (processedCommandIds.contains(commandId)) {
                    Log.w(TAG, "Duplicate command detected and deduplicated: " + commandId);
                    // The cache records only that an ID was seen, not the
                    // original result. Never manufacture a successful ACK.
                    ws.sendActionResult(requestId, commandId, currentVersion, false,
                            "duplicate_command_outcome_unknown");
                    return;
                }
            }
        }

        // 2. State version check: enforce exact screen-revision matching for version-required gesture commands
        boolean isGestureCommand = cmd.equalsIgnoreCase("tap")
                || cmd.equalsIgnoreCase("double_tap")
                || cmd.equalsIgnoreCase("long_press")
                || cmd.equalsIgnoreCase("swipe")
                || cmd.equalsIgnoreCase("scroll")
                || cmd.equalsIgnoreCase("drag")
                || cmd.equalsIgnoreCase("click_semantic_node");

        boolean requireExactVersion = message.optBoolean("require_version_match", false)
                || (isGestureCommand && message.has("state_version"));

        if (requireExactVersion) {
            if (expectedStateVersion <= 0 || expectedStateVersion != currentVersion) {
                Log.w(TAG, "Rejecting version-required gesture action with mismatched state_version: expected="
                        + expectedStateVersion + ", current=" + currentVersion);
                ws.sendActionResult(requestId, commandId, currentVersion, false, "STALE_OR_INVALID_SCREEN_VERSION");
                return;
            }
        } else if (expectedStateVersion > 0 && expectedStateVersion != currentVersion) {
            Log.w(TAG, "Rejecting action with mismatched state_version: expected="
                    + expectedStateVersion + ", current=" + currentVersion);
            ws.sendActionResult(requestId, commandId, currentVersion, false, "STALE_OR_INVALID_SCREEN_VERSION");
            return;
        }

        JSONObject params = message.optJSONObject("params");
        if (params == null) {
            params = message; // Fallback: params might be flat in the message
        }

        // Safety Gate: Block all automated actions if user manual takeover is active
        if (manualControlActive.get()) {
            Log.w(TAG, "Rejecting automated action because manualControlActive is true: " + cmd);
            ws.sendActionResult(requestId, commandId, currentVersion, false,
                    "ACTION_BLOCKED_MANUAL_TAKEOVER_ACTIVE");
            return;
        }

        // Safety Gate: Block binding financial controls (Place Order, Pay Now, Buy Now, Confirm Payment)
        String targetText = params.optString("text", null);
        String targetDesc = params.optString("content_desc", params.optString("description", null));
        String targetResId = params.optString("resource_id", params.optString("id", null));
        boolean isFinancial = com.artemis.helper.safety.SafetyPolicy.isBindingFinancialAction(targetText, targetDesc, targetResId);

        // Coordinate-level hit-test & checkout barrier check for numeric taps
        if (!isFinancial && (cmd.equalsIgnoreCase("tap") || cmd.equalsIgnoreCase("double_tap") || cmd.equalsIgnoreCase("long_press"))) {
            float x = (float) params.optDouble("x", -1.0);
            float y = (float) params.optDouble("y", -1.0);
            if (x >= 0 && y >= 0 && a11yService != null) {
                try {
                    List<com.artemis.helper.A11yNode> snapshots = com.artemis.helper.HierarchyDumper.captureRootSnapshots(a11yService);
                    android.view.accessibility.AccessibilityNodeInfo rootInfo = a11yService.getRootInActiveWindow();
                    String currentPkg = rootInfo != null && rootInfo.getPackageName() != null ? rootInfo.getPackageName().toString() : "";
                    String currentAct = "";
                    if (com.artemis.helper.safety.SafetyPolicy.isCoordinateBindingFinancialAction(snapshots, x, y, currentPkg, currentAct)) {
                        isFinancial = true;
                        targetText = "Coordinate (" + x + ", " + y + ") targets binding financial action or sensitive checkout";
                    }
                } catch (Exception e) {
                    Log.w(TAG, "Error performing coordinate hit-test: " + e.getMessage());
                    isFinancial = true;
                    targetText = "Coordinate hit-test error in unverified UI state: " + e.getMessage();
                }
            }
        }

        if (isFinancial) {
            Log.w(TAG, "Binding financial action blocked by SafetyPolicy: " + targetText);
            manualControlActive.set(true);
            try {
                com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
                if (orb != null) {
                    orb.updateStatus("manual_takeover_required");
                    orb.setTouchPassThrough(false); // Guarantee Orb resume control is touchable during takeover
                }
            } catch (Exception ignored) {}

            try {
                JSONObject takeover = new JSONObject();
                takeover.put("type", "manual_takeover");
                takeover.put("status", "MANUAL_TAKEOVER_REQUIRED");
                takeover.put("barrier_type", "BINDING_FINANCIAL_ACTION_BARRIER");
                takeover.put("reason", "Target control is a binding financial commitment: " + targetText);
                takeover.put("command_id", commandId);
                ws.sendJson(takeover);
            } catch (Exception ignored) {}

            ws.sendActionResult(requestId, commandId, currentVersion, false,
                    "BINDING_FINANCIAL_ACTION_BLOCKED_HANDOFF_REQUIRED");
            return;
        }

        boolean success = false;
        String error = null;

        // Visually update floating orb to ACTING (Purple) while executing action
        try {
            com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
            if (orb != null) {
                orb.updateStatus("acting");
            }
        } catch (Exception ignored) {}

        try {
            if (a11yService == null) {
                ws.sendActionResult(requestId, commandId, currentVersion, false, "AccessibilityService not available");
                return;
            }

            // Fresh screen check: verify state version hasn't drifted between queueing and physical dispatch
            int freshVersion = currentStateVersion.get();
            if (requireExactVersion && freshVersion != currentVersion) {
                Log.w(TAG, "Screen revision changed right before gesture dispatch: expected=" + currentVersion + ", fresh=" + freshVersion);
                ws.sendActionResult(requestId, commandId, freshVersion, false, "STALE_OR_INVALID_SCREEN_VERSION");
                return;
            }

            // Fresh screen check 2: active window root must exist and be accessible right at dispatch
            if (isGestureCommand && a11yService.getRootInActiveWindow() == null) {
                Log.w(TAG, "Active window root unavailable right before gesture dispatch -> aborting");
                ws.sendActionResult(requestId, commandId, freshVersion, false, "SCREEN_UNAVAILABLE_OR_UNFOCUSED");
                return;
            }

            switch (cmd.toLowerCase(Locale.ROOT)) {
                case "ping":
                    success = true;
                    break;

                case "click_semantic_node": {
                    String resId = params.optString("resource_id", params.optString("id", null));
                    String text = params.optString("text", null);
                    String desc = params.optString("content_desc", params.optString("description", null));
                    long timeout = params.optLong("timeout", 1500L);
                    success = GestureController.clickSemanticNode(a11yService, resId, text, desc, timeout);
                    if (!success) {
                        error = "Failed to click semantic node";
                    }
                    break;
                }

                case "tap": {
                    float x = (float) params.optDouble("x", -1.0);
                    float y = (float) params.optDouble("y", -1.0);
                    long timeout = params.optLong("timeout", 1500L);
                    if (x < 0 || y < 0) {
                        error = "Invalid tap coordinates";
                    } else {
                        success = GestureController.tap(a11yService, x, y, timeout);
                    }
                    break;
                }

                case "double_tap": {
                    float x = (float) params.optDouble("x", -1.0);
                    float y = (float) params.optDouble("y", -1.0);
                    long timeout = params.optLong("timeout", 2000L);
                    if (x < 0 || y < 0) {
                        error = "Invalid coordinates";
                    } else {
                        success = GestureController.doubleTap(a11yService, x, y, timeout);
                    }
                    break;
                }

                case "long_press": {
                    float x = (float) params.optDouble("x", -1.0);
                    float y = (float) params.optDouble("y", -1.0);
                    long duration = params.optLong("duration", 1000L);
                    if (x < 0 || y < 0) {
                        error = "Invalid coordinates";
                    } else {
                        success = GestureController.longPress(a11yService, x, y, duration, 2500L);
                    }
                    break;
                }

                case "swipe": {
                    float x1 = (float) params.optDouble("x1", -1.0);
                    float y1 = (float) params.optDouble("y1", -1.0);
                    float x2 = (float) params.optDouble("x2", -1.0);
                    float y2 = (float) params.optDouble("y2", -1.0);
                    long duration = params.optLong("duration", 300L);
                    success = GestureController.swipe(a11yService, x1, y1, x2, y2, duration, 3000L);
                    break;
                }

                case "type": {
                    String text = params.optString("text", "");
                    boolean append = params.optBoolean("append", false);
                    success = GestureController.setText(a11yService, text, append);
                    break;
                }

                case "clear":
                    success = GestureController.clearText(a11yService);
                    break;

                case "clipboard":
                    success = GestureController.setClipboard(
                            a11yService, params.optString("text", ""));
                    break;

                case "get_battery": {
                    try {
                        android.content.Intent batteryIntent = a11yService.registerReceiver(
                                null, new android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED));
                        if (batteryIntent != null) {
                            int level = batteryIntent.getIntExtra(android.os.BatteryManager.EXTRA_LEVEL, -1);
                            int scale = batteryIntent.getIntExtra(android.os.BatteryManager.EXTRA_SCALE, -1);
                            int bStatus = batteryIntent.getIntExtra(android.os.BatteryManager.EXTRA_STATUS, -1);
                            boolean isCharging = bStatus == android.os.BatteryManager.BATTERY_STATUS_CHARGING ||
                                                 bStatus == android.os.BatteryManager.BATTERY_STATUS_FULL;
                            int pct = (level >= 0 && scale > 0) ? (int) ((level / (float) scale) * 100) : -1;
                            org.json.JSONObject extra = new org.json.JSONObject();
                            extra.put("level", pct);
                            extra.put("is_charging", isCharging);
                            if (commandId != null && !commandId.isEmpty()) {
                                synchronized (processedCommandIds) {
                                    processedCommandIds.add(commandId);
                                }
                            }
                            ws.sendActionResult(requestId, commandId, currentVersion, true, null, extra);
                            return;
                        } else {
                            error = "Could not register battery receiver";
                        }
                    } catch (Exception e) {
                        error = "Battery check error: " + e.getMessage();
                    }
                    break;
                }

                case "global": {
                    String action = params.optString("action", "");
                    success = GestureController.performGlobalAction(a11yService, action);
                    break;
                }

                case "launch_app": {
                    String target = params.optString("package", "").trim();
                    String urlParam = params.optString("url", "").trim();
                    if (!urlParam.isEmpty() || target.startsWith("http://") || target.startsWith("https://")) {
                        String destUrl = !urlParam.isEmpty() ? urlParam : target;
                        if (!destUrl.startsWith("http://") && !destUrl.startsWith("https://")) {
                            destUrl = "https://" + destUrl;
                        }
                        try {
                            android.content.Intent intent = new android.content.Intent(
                                    android.content.Intent.ACTION_VIEW,
                                    android.net.Uri.parse(destUrl));
                            intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK |
                                            android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP |
                                            android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP);
                            intent.addCategory(android.content.Intent.CATEGORY_BROWSABLE);
                            intent.addCategory(android.content.Intent.CATEGORY_DEFAULT);
                            String preferredPkg = (!target.startsWith("http") && !target.isEmpty()) ? target : "com.ebay.mobile";
                            intent.setPackage(preferredPkg);
                            if (intent.resolveActivity(a11yService.getPackageManager()) == null) {
                                intent.setPackage(null);
                            }
                            a11yService.startActivity(intent);
                            success = true;
                        } catch (Exception e) {
                            error = "Failed to launch URL in app: " + e.getMessage();
                        }
                        break;
                    }
                    if (target.isEmpty()) {
                        error = "No package or app name provided";
                    } else {
                        try {
                            com.artemismobius.app.InstalledAppResolver.MatchResult match =
                                    com.artemismobius.app.InstalledAppResolver.resolve(a11yService, target);

                            if (match.status == com.artemismobius.app.InstalledAppResolver.MatchStatus.MATCH) {
                                success = com.artemismobius.app.InstalledAppResolver.launch(a11yService, match.app);
                                if (!success) {
                                    error = "Failed to launch resolved app: " + match.app.packageName;
                                }
                            } else if (match.status == com.artemismobius.app.InstalledAppResolver.MatchStatus.AMBIGUOUS) {
                                error = "Ambiguous app match";
                                org.json.JSONObject extra = new org.json.JSONObject();
                                extra.put("status", "AMBIGUOUS");
                                org.json.JSONArray cArray = new org.json.JSONArray();
                                for (com.artemismobius.app.InstalledAppResolver.AppEntry entry : match.candidates) {
                                    org.json.JSONObject cObj = new org.json.JSONObject();
                                    cObj.put("label", entry.label);
                                    cObj.put("package", entry.packageName);
                                    cArray.put(cObj);
                                }
                                extra.put("candidates", cArray);
                                ws.sendActionResult(requestId, commandId, currentVersion, false, error, extra);
                                return;
                            } else {
                                // Direct package intent fallback (in case exact package string was supplied)
                                android.content.pm.PackageManager pm = a11yService.getPackageManager();
                                android.content.Intent directIntent = pm.getLaunchIntentForPackage(target);
                                if (directIntent != null) {
                                    directIntent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK | android.content.Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
                                    a11yService.startActivity(directIntent);
                                    success = true;
                                } else {
                                    error = "App not installed on device: " + target;
                                }
                            }
                        } catch (Exception e) {
                            error = "Failed to launch: " + e.getMessage();
                        }
                    }
                    break;
                }

                case "resolve_app": {
                    String target = params.optString("name", params.optString("query", "")).trim();
                    try {
                        com.artemismobius.app.InstalledAppResolver.MatchResult match =
                                com.artemismobius.app.InstalledAppResolver.resolve(a11yService, target);
                        if (match.status != com.artemismobius.app.InstalledAppResolver.MatchStatus.MATCH) {
                            com.artemismobius.app.InstalledAppResolver.invalidateCache();
                            match = com.artemismobius.app.InstalledAppResolver.resolve(a11yService, target);
                        }
                        org.json.JSONObject extra = new org.json.JSONObject();
                        extra.put("status", match.status.name());
                        if (match.app != null) {
                            extra.put("label", match.app.label);
                            extra.put("package", match.app.packageName);
                        }
                        org.json.JSONArray cArray = new org.json.JSONArray();
                        for (com.artemismobius.app.InstalledAppResolver.AppEntry entry : match.candidates) {
                            org.json.JSONObject cObj = new org.json.JSONObject();
                            cObj.put("label", entry.label);
                            cObj.put("package", entry.packageName);
                            cArray.put(cObj);
                        }
                        extra.put("candidates", cArray);
                        success = (match.status == com.artemismobius.app.InstalledAppResolver.MatchStatus.MATCH);
                        ws.sendActionResult(requestId, commandId, currentVersion, success, null, extra);
                        return;
                    } catch (Exception e) {
                        error = "Failed to resolve app: " + e.getMessage();
                    }
                    break;
                }

                case "get_installed_apps": {
                    try {
                        java.util.List<com.artemismobius.app.InstalledAppResolver.AppEntry> launchable =
                                com.artemismobius.app.InstalledAppResolver.getLaunchableApps(a11yService);
                        org.json.JSONArray appList = new org.json.JSONArray();
                        for (com.artemismobius.app.InstalledAppResolver.AppEntry entry : launchable) {
                            org.json.JSONObject appObj = new org.json.JSONObject();
                            appObj.put("label", entry.label);
                            appObj.put("package", entry.packageName);
                            appList.put(appObj);
                        }
                        org.json.JSONObject extra = new org.json.JSONObject();
                        extra.put("apps", appList);
                        if (commandId != null && !commandId.isEmpty()) {
                            synchronized (processedCommandIds) {
                                processedCommandIds.add(commandId);
                            }
                        }
                        ws.sendActionResult(requestId, commandId, currentVersion, true, null, extra);
                        return;
                    } catch (Exception e) {
                        error = "Failed to get installed apps: " + e.getMessage();
                    }
                    break;
                }

                case "stop_app": {
                    // ActivityManager.forceStopPackage requires system permission;
                    // use a global action to go home instead as a graceful fallback
                    String pkg = params.optString("package", "");
                    Log.w(TAG, "stop_app not available without root; going home instead. pkg=" + pkg);
                    success = GestureController.performGlobalAction(a11yService, "home");
                    break;
                }

                case "press_key": {
                    String key = params.optString("key", "");
                    success = GestureController.performGlobalAction(a11yService, key);
                    break;
                }

                case "open_url": {
                    String url = params.optString("url", "").trim();
                    if (url.isEmpty()) {
                        error = "No URL provided";
                    } else {
                        try {
                            if (!url.startsWith("http://") && !url.startsWith("https://") && !url.startsWith("market://")) {
                                url = "https://" + url;
                            }
                            android.content.Intent intent = new android.content.Intent(
                                    android.content.Intent.ACTION_VIEW,
                                    android.net.Uri.parse(url));
                            intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                            String preferredPkg = params.optString("package", "").trim();
                            if (preferredPkg.isEmpty()) {
                                if (url.startsWith("market://")) {
                                    preferredPkg = "com.android.vending";
                                } else {
                                    preferredPkg = "com.android.chrome";
                                }
                            }
                            intent.setPackage(preferredPkg);
                            if (intent.resolveActivity(a11yService.getPackageManager()) == null) {
                                intent.setPackage(null);
                            }
                            a11yService.startActivity(intent);
                            success = true;
                        } catch (Exception e) {
                            error = "Failed to open URL: " + e.getMessage();
                        }
                    }
                    break;
                }

                case "open_play_store": {
                    String appName = params.optString("app", params.optString("query", params.optString("name", ""))).trim();
                    String pkg = params.optString("package", "").trim();
                    try {
                        if (!pkg.isEmpty()) {
                            android.content.Intent intent = new android.content.Intent(
                                    android.content.Intent.ACTION_VIEW,
                                    android.net.Uri.parse("market://details?id=" + pkg));
                            intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                            intent.setPackage("com.android.vending");
                            if (intent.resolveActivity(a11yService.getPackageManager()) == null) {
                                intent.setPackage(null);
                            }
                            a11yService.startActivity(intent);
                            success = true;
                        } else if (!appName.isEmpty()) {
                            com.artemismobius.app.InstalledAppResolver.openPlayStoreSearch(a11yService, appName);
                            success = true;
                        } else {
                            android.content.Intent psIntent = a11yService.getPackageManager().getLaunchIntentForPackage("com.android.vending");
                            if (psIntent != null) {
                                psIntent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                                a11yService.startActivity(psIntent);
                                success = true;
                            } else {
                                error = "Google Play Store not found";
                            }
                        }
                    } catch (Exception e) {
                        error = "Failed to open Play Store: " + e.getMessage();
                    }
                    break;
                }

                case "open_web_task":
                case "open_webview": {
                    String url = params.optString("url", "https://www.daraz.pk");
                    String goal = params.optString("goal", "Product filtering");
                    if (WebTaskActivity.isWhitelistedUrl(url)) {
                        WebTaskActivity.launch(a11yService, url, goal);
                        success = true;
                    } else {
                        error = "URL not in security whitelist policy: " + url;
                    }
                    break;
                }

                case "apply_web_filter": {
                    String filterText = params.optString("filter_text", params.optString("text", ""));
                    if (WebTaskActivity.currentInstance != null) {
                        final String finalCmdId = commandId;
                        final String finalReqId = requestId;
                        final int finalVer = currentVersion;
                        WebTaskActivity.currentInstance.applyFilter(filterText, (ok, msg, details) -> {
                            ws.sendActionResult(finalReqId, finalCmdId, finalVer, ok, ok ? null : msg);
                        });
                        return; // Async response handled
                    } else {
                        error = "WebTaskActivity not active";
                    }
                    break;
                }

                case "query_web_filters": {
                    if (WebTaskActivity.currentInstance != null) {
                        final String finalCmdId = commandId;
                        final String finalReqId = requestId;
                        final int finalVer = currentVersion;
                        WebTaskActivity.currentInstance.queryFilters(value -> {
                            ws.sendActionResult(finalReqId, finalCmdId, finalVer, true, null);
                        });
                        return; // Async response handled
                    } else {
                        error = "WebTaskActivity not active";
                    }
                    break;
                }

                case "close_web_task": {
                    WebTaskActivity.closeCurrent();
                    success = true;
                    break;
                }

                case "extract_web_dom": {
                    if (WebTaskActivity.currentInstance != null) {
                        final String finalCmdId = commandId;
                        final String finalReqId = requestId;
                        final int finalVer = currentVersion;
                        WebTaskActivity.currentInstance.extractStructuredDom(value -> {
                            try {
                                org.json.JSONObject extra = new org.json.JSONObject();
                                org.json.JSONArray pList = new org.json.JSONArray(value != null && !value.equals("null") ? value : "[]");
                                extra.put("products", pList);
                                ws.sendActionResult(finalReqId, finalCmdId, finalVer, true, null, extra);
                            } catch (Exception ex) {
                                ws.sendActionResult(finalReqId, finalCmdId, finalVer, false, "Failed to parse DOM results: " + ex.getMessage());
                            }
                        });
                        return; // Async response handled
                    } else {
                        error = "WebTaskActivity not active";
                    }
                    break;
                }

                default:
                    error = "Unknown command: " + cmd;
                    break;
            }

        } catch (Exception e) {
            error = "Action execution error: " + e.getMessage();
            Log.e(TAG, "Action error", e);
        }

        if (commandId != null && !commandId.isEmpty()) {
            synchronized (processedCommandIds) {
                processedCommandIds.add(commandId);
            }
        }

        ws.sendActionResult(requestId, commandId, currentVersion, success, error);
        Log.d(TAG, "Action result sent: cmd=" + cmd + " success=" + success
                + " requestId=" + requestId + " commandId=" + commandId);
    }

    // ── Safe Resume Handling ─────────────────────────────────────────────

    private void handleResumeRequest(String requestId, JSONObject message, CloudWebSocketClient ws) {
        try {
            if (a11yService == null) {
                JSONObject resp = new JSONObject();
                resp.put("type", "manual_takeover");
                resp.put("status", "RESUME_REJECTED");
                resp.put("reason", "AccessibilityService not available");
                ws.sendJson(resp);
                return;
            }

            HierarchyDumper.DumpOptions options = HierarchyDumper.DumpOptions.forSnapshot();
            JSONObject snapshot = HierarchyDumper.dump(a11yService, options);

            // Fail-closed screen evaluation: if snapshot is null, has error, or is sensitive -> REJECT
            boolean isSensitive = snapshot == null || snapshot.has("error") || snapshot.optBoolean("sensitive_screen", true);
            if (isSensitive) {
                manualControlActive.set(true);
                JSONObject resp = new JSONObject();
                resp.put("type", "manual_takeover");
                resp.put("status", "RESUME_REJECTED");
                resp.put("barrier_type", snapshot != null ? snapshot.optString("barrier_type", "SENSITIVE_BARRIER") : "UNVERIFIED_SCREEN");
                resp.put("reason", "Screen is still sensitive or unverified. Please finish manual entry on device.");
                ws.sendJson(resp);
            } else {
                manualControlActive.set(false);
                try {
                    com.artemis.helper.voice.SpeechRecognizerHelper.getInstance().setSensitiveSuppressed(false);
                } catch (Exception ignored) {}
                try {
                    com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
                    if (orb != null) {
                        orb.setTouchPassThrough(false);
                        orb.updateStatus("idle");
                    }
                } catch (Exception ignored) {}

                JSONObject resp = new JSONObject();
                resp.put("type", "manual_takeover");
                resp.put("status", "RESUME_CONFIRMED");
                resp.put("message", "Screen verified safe. Safe automation resumed.");
                ws.sendJson(resp);
            }
        } catch (Exception e) {
            Log.e(TAG, "Error handling resume request", e);
        }
    }

    public void handleManualTakeoverResponse(JSONObject msg) {
        String status = msg.optString("status", "");
        Log.i(TAG, "handleManualTakeoverResponse from server: status=" + status);
        if ("RESUME_CONFIRMED".equalsIgnoreCase(status) || "RESUME_APPROVED".equalsIgnoreCase(status)) {
            // Server has officially authorized resume
            manualControlActive.set(false);
            Log.i(TAG, "Server confirmed resume authorization -> manualControlActive cleared.");
            try {
                com.artemis.helper.voice.SpeechRecognizerHelper.getInstance().setSensitiveSuppressed(false);
            } catch (Exception ignored) {}
            try {
                com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
                if (orb != null) {
                    orb.setTouchPassThrough(false);
                    orb.updateStatus("idle");
                }
            } catch (Exception ignored) {}
            try {
                com.artemis.helper.voice.TtsHelper.getInstance().speak("Resuming task");
            } catch (Exception ignored) {}
        } else if ("RESUME_REJECTED".equalsIgnoreCase(status)) {
            manualControlActive.set(true);
            String reason = msg.optString("reason", "Screen is sensitive or unverified");
            Log.w(TAG, "Server rejected resume: " + reason);
            try {
                com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
                if (orb != null) {
                    orb.updateStatus("manual_takeover_required");
                }
            } catch (Exception ignored) {}
            try {
                com.artemis.helper.voice.TtsHelper.getInstance().speak("Please complete checkout first. Screen is still in payment.");
            } catch (Exception ignored) {}
        }
    }

    // ── Helpers ──────────────────────────────────────────────────────────

    private JSONObject errorResponse(String message) {
        JSONObject resp = new JSONObject();
        try {
            resp.put("success", false);
            resp.put("error", message);
        } catch (Exception ignored) {}
        return resp;
    }
}
