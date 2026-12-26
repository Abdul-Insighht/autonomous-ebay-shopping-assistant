package com.artemis.helper.routing;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioManager;
import android.os.BatteryManager;
import android.provider.AlarmClock;
import android.util.Log;

import com.artemis.helper.network.CloudWebSocketClient;
import com.artemis.helper.voice.TtsHelper;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic local intent triage and execution engine (Route A / Fast Path).
 * Handles trivial commands entirely on-device without cloud round-trip latency.
 */
public class LocalRouter {

    private static final String TAG = "LocalRouter";
    private static volatile LocalRouter instance;

    public enum RouteDecision {
        HANDLED,
        FORWARD_TO_CLOUD
    }

    public static class RoutingResult {
        public final RouteDecision decision;
        public final String feedbackMessage;

        public RoutingResult(RouteDecision decision, String feedbackMessage) {
            this.decision = decision;
            this.feedbackMessage = feedbackMessage;
        }

        public boolean isHandled() {
            return decision == RouteDecision.HANDLED;
        }

        public boolean isForwardToCloud() {
            return decision == RouteDecision.FORWARD_TO_CLOUD;
        }
    }

    // Regex patterns for local fast-path commands
    private static final Pattern PATTERN_STOP = Pattern.compile(
            "^(stop|cancel|halt|quit|abort|pause)$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_CONTINUE = Pattern.compile(
            "^(continue|done|proceed|resumed|finished|next)$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_APP_LAUNCH = Pattern.compile(
            "^(?:open|launch|start|run)\\s+(?:the\\s+)?([a-zA-Z0-9\\s]+)$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_TIMER_MINUTES = Pattern.compile(
            "^set\\s+(?:a\\s+)?(\\d+)\\s*(?:minutes|minute|mins|min|m)\\s+timer$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_TIMER_FOR_MINUTES = Pattern.compile(
            "^set\\s+(?:a\\s+)?timer\\s+(?:for\\s+)?(\\d+)\\s*(?:minutes|minute|mins|min|m)$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_TIMER_SECONDS = Pattern.compile(
            "^set\\s+(?:a\\s+)?(?:timer\\s+for\\s+)?(\\d+)\\s*(?:seconds|second|secs|sec|s)(?:\\s+timer)?$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_BATTERY = Pattern.compile(
            ".*(?:battery|battery level|battery percentage|charging status).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_TIME = Pattern.compile(
            ".*(?:what time is it|current time|what is the time).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_VOLUME_UP = Pattern.compile(
            "^(volume up|increase volume|turn up volume|louder)$",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_VOLUME_DOWN = Pattern.compile(
            "^(volume down|decrease volume|turn down volume|quieter)$",
            Pattern.CASE_INSENSITIVE);

    private LocalRouter() {}

    public static LocalRouter getInstance() {
        if (instance == null) {
            synchronized (LocalRouter.class) {
                if (instance == null) {
                    instance = new LocalRouter();
                }
            }
        }
        return instance;
    }

    /**
     * Triage user prompt: executes locally if matched, or recommends forwarding to cloud.
     */
    public RoutingResult route(Context context, String prompt) {
        if (prompt == null || prompt.trim().isEmpty()) {
            return new RoutingResult(RouteDecision.HANDLED, "Empty prompt");
        }

        String clean = prompt.trim().replaceAll("[.,!?]+$", "").trim();
        Log.i(TAG, "Triaging prompt: '" + clean + "'");

        // 1. Universal Stop / Cancel
        if (PATTERN_STOP.matcher(clean).matches()) {
            TtsHelper.getInstance().speak("Task stopped");
            CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
            if (ws.isConnected()) {
                ws.sendStop();
            }
            return new RoutingResult(RouteDecision.HANDLED, "Task stopped locally");
        }

        // 1b. Universal Continue / Resume after Barrier Handover
        if (PATTERN_CONTINUE.matcher(clean).matches()) {
            TtsHelper.getInstance().speak("Resuming task");
            CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
            if (ws.isConnected()) {
                ws.sendUserPrompt("continue");
            }
            return new RoutingResult(RouteDecision.HANDLED, "Resumed task");
        }

        // 2. Battery status check
        if (PATTERN_BATTERY.matcher(clean).matches()) {
            String batteryMsg = getBatteryStatus(context);
            TtsHelper.getInstance().speak(batteryMsg);
            return new RoutingResult(RouteDecision.HANDLED, batteryMsg);
        }

        // 3. Current Time check
        if (PATTERN_TIME.matcher(clean).matches()) {
            String timeMsg = getCurrentTimeFormatted();
            TtsHelper.getInstance().speak(timeMsg);
            return new RoutingResult(RouteDecision.HANDLED, timeMsg);
        }

        // 4. Volume adjustment
        if (PATTERN_VOLUME_UP.matcher(clean).matches()) {
            adjustVolume(context, AudioManager.ADJUST_RAISE);
            TtsHelper.getInstance().speak("Volume increased");
            return new RoutingResult(RouteDecision.HANDLED, "Volume increased");
        }
        if (PATTERN_VOLUME_DOWN.matcher(clean).matches()) {
            adjustVolume(context, AudioManager.ADJUST_LOWER);
            TtsHelper.getInstance().speak("Volume decreased");
            return new RoutingResult(RouteDecision.HANDLED, "Volume decreased");
        }

        // 5. Timer creation
        Matcher mMin = PATTERN_TIMER_MINUTES.matcher(clean);
        if (mMin.matches()) {
            int minutes = Integer.parseInt(mMin.group(1));
            return handleTimer(context, minutes * 60, minutes + " minute");
        }
        Matcher mForMin = PATTERN_TIMER_FOR_MINUTES.matcher(clean);
        if (mForMin.matches()) {
            int minutes = Integer.parseInt(mForMin.group(1));
            return handleTimer(context, minutes * 60, minutes + " minute");
        }
        Matcher mSec = PATTERN_TIMER_SECONDS.matcher(clean);
        if (mSec.matches()) {
            int seconds = Integer.parseInt(mSec.group(1));
            return handleTimer(context, seconds, seconds + " second");
        }

        // 6. App Launch Intent
        Matcher mApp = PATTERN_APP_LAUNCH.matcher(clean);
        if (mApp.matches()) {
            String appName = mApp.group(1).trim();
            // Guard against compound instructions like "open eBay and search mouse"
            if (!appName.contains(" and ") && !appName.contains(" then ")) {
                return handleAppLaunch(context, appName);
            }
        }

        // 7. Route B: Complex or multi-step goal -> Forward to Cloud / Server LLM
        Log.i(TAG, "Complex command resolved for cloud execution: " + clean);
        return new RoutingResult(RouteDecision.FORWARD_TO_CLOUD, "Forwarded to cloud path");
    }

    private RoutingResult handleAppLaunch(Context context, String appName) {
        Intent launchIntent = CapabilityRegistry.getInstance().findLaunchIntent(context, appName);
        if (launchIntent != null) {
            try {
                context.startActivity(launchIntent);
                String msg = "Opening " + appName;
                TtsHelper.getInstance().speak(msg);

                // Verify foreground change
                String targetPkg = launchIntent.getPackage();
                if (targetPkg == null && launchIntent.getComponent() != null) {
                    targetPkg = launchIntent.getComponent().getPackageName();
                }
                OutcomeVerifier.verifyAppForeground(context, targetPkg, 2500, (success, verifyMsg) -> {
                    Log.i(TAG, "App launch verification: " + verifyMsg);
                });

                return new RoutingResult(RouteDecision.HANDLED, msg);
            } catch (Exception e) {
                Log.e(TAG, "Failed to launch app: " + appName, e);
                String err = "Could not open " + appName;
                TtsHelper.getInstance().speak(err);
                return new RoutingResult(RouteDecision.HANDLED, err);
            }
        } else {
            String notInstalled = appName + " is not installed on this device";
            TtsHelper.getInstance().speak(notInstalled);
            return new RoutingResult(RouteDecision.HANDLED, notInstalled);
        }
    }

    private RoutingResult handleTimer(Context context, int lengthSeconds, String readableDuration) {
        try {
            Intent intent = new Intent(AlarmClock.ACTION_SET_TIMER);
            intent.putExtra(AlarmClock.EXTRA_LENGTH, lengthSeconds);
            intent.putExtra(AlarmClock.EXTRA_MESSAGE, "Artemis Timer");
            intent.putExtra(AlarmClock.EXTRA_SKIP_UI, true);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

            if (intent.resolveActivity(context.getPackageManager()) != null) {
                context.startActivity(intent);
                String msg = "Setting " + readableDuration + " timer";
                TtsHelper.getInstance().speak(msg);
                return new RoutingResult(RouteDecision.HANDLED, msg);
            } else {
                String noClock = "Clock app not available for timers";
                TtsHelper.getInstance().speak(noClock);
                return new RoutingResult(RouteDecision.HANDLED, noClock);
            }
        } catch (Exception e) {
            Log.e(TAG, "Failed to set timer", e);
            String err = "Could not set timer";
            TtsHelper.getInstance().speak(err);
            return new RoutingResult(RouteDecision.HANDLED, err);
        }
    }

    private String getBatteryStatus(Context context) {
        try {
            Intent batteryIntent = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (batteryIntent != null) {
                int level = batteryIntent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = batteryIntent.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
                int status = batteryIntent.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                boolean isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                                     status == BatteryManager.BATTERY_STATUS_FULL;

                if (level >= 0 && scale > 0) {
                    int percent = (int) ((level / (float) scale) * 100);
                    if (isCharging) {
                        return "Battery is at " + percent + " percent and charging";
                    } else {
                        return "Battery is at " + percent + " percent";
                    }
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "Error checking battery", e);
        }
        return "Battery status currently unavailable";
    }

    private String getCurrentTimeFormatted() {
        SimpleDateFormat sdf = new SimpleDateFormat("h:mm a", Locale.getDefault());
        return "The time is " + sdf.format(new Date());
    }

    private void adjustVolume(Context context, int direction) {
        try {
            AudioManager am = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                am.adjustStreamVolume(AudioManager.STREAM_MUSIC, direction, AudioManager.FLAG_SHOW_UI);
            }
        } catch (Exception e) {
            Log.w(TAG, "Failed to adjust volume", e);
        }
    }
}
