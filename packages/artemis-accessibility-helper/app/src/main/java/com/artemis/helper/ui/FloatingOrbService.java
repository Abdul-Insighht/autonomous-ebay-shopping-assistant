package com.artemis.helper.ui;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.PixelFormat;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;

import com.artemis.helper.ArtemisAccessibilityService;
import com.artemis.helper.HierarchyDumper;
import com.artemis.helper.network.CloudWebSocketClient;
import com.artemis.helper.network.MessageRouter;
import com.artemis.helper.routing.LocalRouter;
import com.artemis.helper.voice.SpeechRecognizerHelper;
import com.artemis.helper.voice.TtsHelper;
import org.json.JSONObject;

/**
 * Floating Orb overlay service that sits on top of all apps.
 *
 * <p>The Orb serves as the primary user interaction point:
 * <ul>
 *   <li><b>Single tap</b> → Starts voice recognition</li>
 *   <li><b>Double tap</b> → Immediately stops/cancels current task</li>
 *   <li><b>Drag</b> → Move the orb around the screen</li>
 * </ul>
 *
 * <p>States represented by color:
 * <ul>
 *   <li>🟢 IDLE — Connected, waiting for command</li>
 *   <li>🔵 LISTENING — Mic active, recording voice</li>
 *   <li>🟡 THINKING — Cloud is processing the command</li>
 *   <li>🟣 ACTING — Phone is executing actions</li>
 *   <li>🔴 DISCONNECTED — No WebSocket connection</li>
 * </ul>
 */
public class FloatingOrbService extends Service {

    private static final String TAG = "ArtemisFloatingOrb";
    private static final String CHANNEL_ID = "artemis_orb_channel";
    private static final int NOTIFICATION_ID = 18889;
    private static final int DOUBLE_TAP_TIMEOUT_MS = 400;

    private static volatile FloatingOrbService instance;

    private WindowManager windowManager;
    private OrbView orbView;
    private WindowManager.LayoutParams layoutParams;

    // Drag tracking
    private int initialX, initialY;
    private float initialTouchX, initialTouchY;
    private boolean isDragging = false;

    // Tap tracking & Debounce
    private final Handler tapHandler = new Handler(Looper.getMainLooper());
    private int tapCount = 0;
    private long lastStopTimestamp = 0;
    private final Runnable singleTapRunnable = () -> {
        tapCount = 0;
        onSingleTap();
    };

    public static FloatingOrbService getInstance() {
        return instance;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        Log.i(TAG, "FloatingOrbService created");

        windowManager = (WindowManager) getSystemService(WINDOW_SERVICE);

        // Create the overlay params
        int size = dpToPx(56);
        layoutParams = new WindowManager.LayoutParams(
                size, size,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT
        );
        layoutParams.gravity = Gravity.TOP | Gravity.START;
        android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
        int screenWidth = metrics.widthPixels;
        // Position unobtrusively on the upper-right edge, clear of left-aligned prices and item titles
        layoutParams.x = screenWidth - size - dpToPx(16);
        layoutParams.y = dpToPx(140);

        // Create the orb view
        orbView = new OrbView(this);
        orbView.setOnTouchListener(this::onOrbTouch);

        // Start foreground notification
        startForegroundNotification();

        // Add to window
        windowManager.addView(orbView, layoutParams);

        // Set initial state based on actual connection status
        if (CloudWebSocketClient.getInstance().isConnected()) {
            updateState(OrbView.OrbState.IDLE);
        } else {
            updateState(OrbView.OrbState.DISCONNECTED);
        }

        // Attach direct ConnectionListener to receive status and speak requests even when SetupActivity is closed
        CloudWebSocketClient.getInstance().addConnectionListener(orbListener);
    }

    private final CloudWebSocketClient.ConnectionListener orbListener = new CloudWebSocketClient.ConnectionListener() {
        @Override
        public void onConnected(String sessionId) {
            updateState(OrbView.OrbState.IDLE);
        }

        @Override
        public void onDisconnected() {
            updateState(OrbView.OrbState.DISCONNECTED);
        }

        @Override
        public void onError(String error) {
            // Disconnected or error
        }

        @Override
        public void onStatusUpdate(String status, String message) {
            updateStatus(status);
        }

        @Override
        public void onSpeakRequest(String text) {
            TtsHelper.getInstance().speak(text);
        }
    };

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        super.onDestroy();
        CloudWebSocketClient.getInstance().removeConnectionListener(orbListener);
        tapHandler.removeCallbacksAndMessages(null);
        if (orbView != null && windowManager != null) {
            try {
                windowManager.removeView(orbView);
            } catch (Exception ignored) {}
        }
        if (instance == this) {
            instance = null;
        }
        Log.i(TAG, "FloatingOrbService destroyed");
    }

    // ── Touch handling (drag + tap) ──────────────────────────────────────

    private boolean onOrbTouch(View v, MotionEvent event) {
        switch (event.getAction()) {
            case MotionEvent.ACTION_DOWN:
                initialX = layoutParams.x;
                initialY = layoutParams.y;
                initialTouchX = event.getRawX();
                initialTouchY = event.getRawY();
                isDragging = false;
                return true;

            case MotionEvent.ACTION_MOVE:
                int dx = (int) (event.getRawX() - initialTouchX);
                int dy = (int) (event.getRawY() - initialTouchY);
                if (Math.abs(dx) > 10 || Math.abs(dy) > 10) {
                    isDragging = true;
                    tapHandler.removeCallbacks(singleTapRunnable);
                    tapCount = 0;
                }
                if (isDragging) {
                    layoutParams.x = initialX + dx;
                    layoutParams.y = initialY + dy;
                    windowManager.updateViewLayout(orbView, layoutParams);
                }
                return true;

            case MotionEvent.ACTION_UP:
                if (isDragging) {
                    snapToEdge();
                    tapCount = 0;
                } else {
                    // Ignore accidental tap bounce within 250ms of a stop
                    if (System.currentTimeMillis() - lastStopTimestamp < 250) {
                        return true;
                    }

                    tapCount++;
                    if (tapCount == 1) {
                        // Single tap: schedule voice recognition
                        tapHandler.postDelayed(singleTapRunnable, DOUBLE_TAP_TIMEOUT_MS);
                    } else if (tapCount >= 2) {
                        // Double tap: immediately stop active task and return to idle
                        tapHandler.removeCallbacks(singleTapRunnable);
                        tapCount = 0;
                        lastStopTimestamp = System.currentTimeMillis();
                        onStopRequested();
                    }
                }
                return true;

            case MotionEvent.ACTION_CANCEL:
                tapCount = 0;
                tapHandler.removeCallbacks(singleTapRunnable);
                return true;
        }
        return false;
    }

    private void snapToEdge() {
        if (windowManager == null || orbView == null || layoutParams == null) return;
        android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
        int screenWidth = metrics.widthPixels;
        int screenHeight = metrics.heightPixels;
        int orbWidth = orbView.getWidth() > 0 ? orbView.getWidth() : dpToPx(56);
        int midX = screenWidth / 2;

        if (layoutParams.x + (orbWidth / 2) < midX) {
            layoutParams.x = dpToPx(12); // Snap to left margin
        } else {
            layoutParams.x = screenWidth - orbWidth - dpToPx(12); // Snap to right margin
        }

        int minY = dpToPx(60);
        int maxY = screenHeight - dpToPx(120);
        layoutParams.y = Math.max(minY, Math.min(maxY, layoutParams.y));

        try {
            windowManager.updateViewLayout(orbView, layoutParams);
        } catch (Exception ignored) {}
    }

    /**
     * Temporarily set or clear WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.
     * When passThrough is true, touch events pass directly through to the underlying application,
     * ensuring automated AccessibilityService gesture clicks are never intercepted by the Orb.
     */
    public void setTouchPassThrough(boolean passThrough) {
        if (windowManager != null && orbView != null && layoutParams != null) {
            orbView.post(() -> {
                if (passThrough) {
                    layoutParams.flags |= WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
                } else {
                    layoutParams.flags &= ~WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
                }
                try {
                    windowManager.updateViewLayout(orbView, layoutParams);
                } catch (Exception ignored) {}
            });
        }
    }

    // ── Tap actions ──────────────────────────────────────────────────────

    private void onSingleTap() {
        Log.i(TAG, "Orb single tapped");

        // If the orb is in USER_ACTION state (manual takeover active), single tap attempts safe resume
        if (orbView != null && orbView.getState() == OrbView.OrbState.USER_ACTION) {
            Log.i(TAG, "Orb tapped while in USER_ACTION -> initiating manual takeover resume request");

            // 1. Fail-closed live screen inspection: missing or error evidence is treated as sensitive
            boolean screenSafe = false;
            ArtemisAccessibilityService a11y = ArtemisAccessibilityService.getInstance();
            if (a11y != null) {
                try {
                    HierarchyDumper.DumpOptions opts = HierarchyDumper.DumpOptions.forSnapshot();
                    JSONObject snapshot = HierarchyDumper.dump(a11y, opts);
                    if (snapshot == null || snapshot.has("error") || snapshot.optBoolean("sensitive_screen", true)) {
                        String barrier = snapshot != null ? snapshot.optString("barrier_type", "SENSITIVE_BARRIER") : "UNVERIFIED_SCREEN";
                        Log.w(TAG, "Resume blocked: Screen is sensitive or unverified: " + barrier);
                        TtsHelper.getInstance().speak("Please complete checkout first. Screen is still in payment.");
                        return; // Keep orb in USER_ACTION (Orange)
                    }
                    screenSafe = true;
                } catch (Exception e) {
                    Log.w(TAG, "Error inspecting screen for resume: " + e.getMessage());
                    TtsHelper.getInstance().speak("Please complete checkout first. Screen is unverified.");
                    return;
                }
            } else {
                Log.w(TAG, "Cannot verify screen safety: ArtemisAccessibilityService is null.");
                TtsHelper.getInstance().speak("Accessibility service unavailable. Please check device.");
                return;
            }

            if (!screenSafe) {
                return;
            }

            // 2. Screen is clean -> dispatch explicit resume request to server for authoritative confirmation
            // Crucial: manualControlActive is NOT cleared locally until server returns RESUME_CONFIRMED!
            CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
            if (ws.isConnected()) {
                try {
                    JSONObject resumeMsg = new JSONObject();
                    resumeMsg.put("type", "resume_request");
                    resumeMsg.put("source", "floating_orb_tap");
                    ws.sendJson(resumeMsg);
                } catch (Exception ignored) {}
                ws.sendUserPrompt("continue");
            }

            // Set visual state to THINKING (Yellow) while awaiting server authorization
            updateState(OrbView.OrbState.THINKING);
            return;
        }

        Log.i(TAG, "Starting voice recognition on single tap");

        // Stop any ongoing TTS playback so speech recognizer hears the user clearly
        TtsHelper.getInstance().stop();

        // 1. Immediately illuminate orb in LISTENING state (Blue)
        updateState(OrbView.OrbState.LISTENING);

        CloudWebSocketClient ws = CloudWebSocketClient.getInstance();

        // 2. Start Android speech recognition
        SpeechRecognizerHelper.getInstance().startListening(new SpeechRecognizerHelper.SpeechCallback() {
            @Override
            public void onResult(String text) {
                Log.i(TAG, "Voice recognized: " + text);
                if (text == null || text.trim().isEmpty()) {
                    updateState(OrbView.OrbState.IDLE);
                    return;
                }

                // Fast-Path Local Router Triage
                LocalRouter.RoutingResult routeResult = LocalRouter.getInstance().route(FloatingOrbService.this, text);
                if (routeResult.isHandled()) {
                    Log.i(TAG, "Command handled locally: " + routeResult.feedbackMessage);
                    if ("Resumed task".equals(routeResult.feedbackMessage)) {
                        updateState(OrbView.OrbState.THINKING);
                    } else {
                        updateState(OrbView.OrbState.IDLE);
                    }
                    return;
                }

                // Server Path: Update Orb to THINKING (Yellow) while cloud processes
                if (ws.isConnected()) {
                    updateState(OrbView.OrbState.THINKING);
                    ws.sendUserPrompt(text);
                } else {
                    Log.w(TAG, "Cloud command requested but WebSocket not connected");
                    updateState(OrbView.OrbState.DISCONNECTED);
                    TtsHelper.getInstance().speak("Cloud server connection is offline.");
                }
            }

            @Override
            public void onError(String error) {
                Log.w(TAG, "Voice recognition error: " + error);
                updateState(OrbView.OrbState.IDLE);
                TtsHelper.getInstance().speak("Could not hear you. Please tap and try again.");
            }
        });
    }

    private void onStopRequested() {
        Log.i(TAG, "Orb double-tapped to stop -> stopping current task and backend immediately");

        // 1. Stop speech recognizer if it was listening
        SpeechRecognizerHelper.getInstance().stopListening();

        // 2. Stop any ongoing TTS playback
        TtsHelper.getInstance().stop();

        // 3. Execute local stop via LocalRouter
        LocalRouter.getInstance().route(this, "stop");

        // 4. Send stop command to backend if connected
        CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
        if (ws.isConnected()) {
            ws.sendStop();
        }

        // 5. Reset orb state to IDLE (Green) immediately
        updateState(OrbView.OrbState.IDLE);
        android.widget.Toast.makeText(this, "Task stopped. Ready for new command.", android.widget.Toast.LENGTH_SHORT).show();
    }

    private void onDoubleTap() {
        onStopRequested();
    }

    // ── State management ─────────────────────────────────────────────────

    public void updateState(OrbView.OrbState state) {
        if (orbView != null) {
            orbView.post(() -> orbView.setState(state));
        }
    }

    public void updateStatus(String status) {
        // Discard stale server status updates if user recently requested a stop (within 1.2s)
        if (System.currentTimeMillis() - lastStopTimestamp < 1200) {
            Log.d(TAG, "Ignoring stale status update: " + status);
            return;
        }

        // Protect user's voice listening state from server overrides while recording
        if (orbView != null && orbView.getState() == OrbView.OrbState.LISTENING) {
            return;
        }

        if (status == null) return;
        String s = status.trim().toLowerCase(java.util.Locale.ROOT);

        switch (s) {
            case "thinking":
            case "planning":
            case "searching":
            case "querying":
                updateState(OrbView.OrbState.THINKING);      // 🟡 Yellow
                break;

            case "acting":
            case "executing":
            case "running":
            case "launching":
            case "performing_action":
                updateState(OrbView.OrbState.ACTING);        // 🟣 Purple
                break;

            case "manual_takeover_required":
            case "manual_takeover":
            case "user_action_required":
            case "clarification_required":
            case "waiting_user":
            case "needs_info":
            case "asking_user":
            case "question":
            case "choice_required":
            case "confirmation_required":
                setTouchPassThrough(false); // Guarantee Orb's resume control is touchable during takeover
                updateState(OrbView.OrbState.USER_ACTION);   // 🟠 Orange
                break;

            case "listening":
            case "voice_input":
                updateState(OrbView.OrbState.LISTENING);     // 🔵 Blue
                break;

            case "idle":
            case "ready":
            case "complete":
            case "completed":
            case "success":
            case "stopped":
                updateState(OrbView.OrbState.IDLE);          // 🟢 Green
                break;

            case "disconnected":
            case "offline":
            case "error":
            case "failed":
                updateState(OrbView.OrbState.DISCONNECTED);  // 🔴 Red
                break;

            default:
                Log.d(TAG, "Unhandled status: " + status);
                break;
        }
    }

    // ── Foreground notification ──────────────────────────────────────────

    @SuppressWarnings("deprecation")
    private void startForegroundNotification() {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID,
                    "Artemis AI Assistant",
                    NotificationManager.IMPORTANCE_MIN
            );
            channel.setDescription("Artemis floating assistant overlay");
            channel.setShowBadge(false);
            nm.createNotificationChannel(channel);
        }

        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }

        builder.setContentTitle("Artemis AI Assistant")
                .setContentText("Tap the floating orb to give a command")
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setOngoing(true);

        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            builder.setPriority(Notification.PRIORITY_MIN);
        }

        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, builder.build(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, builder.build(), 0);
        } else {
            startForeground(NOTIFICATION_ID, builder.build());
        }
    }

    // ── Utility ──────────────────────────────────────────────────────────

    private int dpToPx(int dp) {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        return Math.round(dp * dm.density);
    }
}
