package com.artemis.helper.ui;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.artemis.helper.ArtemisAccessibilityService;
import com.artemis.helper.network.CloudWebSocketClient;
import com.artemis.helper.network.MessageRouter;
import com.artemis.helper.voice.SpeechRecognizerHelper;
import com.artemis.helper.voice.TtsHelper;

/**
 * Launcher activity for configuring the Artemis mobile assistant.
 *
 * <p>Guides the user through:
 * <ol>
 *   <li>Entering the cloud server URL</li>
 *   <li>Granting required permissions (Accessibility, Overlay, Mic)</li>
 *   <li>Connecting to the cloud and starting the floating orb</li>
 * </ol>
 */
public class SetupActivity extends Activity {

    private static final String TAG = "ArtemisSetup";
    private static final String PREFS_NAME = "artemis_prefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String KEY_AUTH_TOKEN = "auth_token";
    private static final int PERMISSION_REQUEST_CODE = 1001;
    private static final int OVERLAY_PERMISSION_CODE = 1002;

    private EditText urlInput;
    private EditText tokenInput;
    private TextView statusText;
    private Button connectButton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Build UI programmatically (no XML layout needed)
        ScrollView scrollView = new ScrollView(this);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(24), dp(48), dp(24), dp(24));
        layout.setGravity(Gravity.CENTER_HORIZONTAL);

        // Title
        TextView title = new TextView(this);
        title.setText("🤖 Artemis AI Assistant");
        title.setTextSize(24);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, 0, 0, dp(8));
        layout.addView(title);

        // Subtitle
        TextView subtitle = new TextView(this);
        subtitle.setText("Cloud-powered mobile automation");
        subtitle.setTextSize(14);
        subtitle.setGravity(Gravity.CENTER);
        subtitle.setPadding(0, 0, 0, dp(24));
        layout.addView(subtitle);

        // Server URL label
        TextView urlLabel = new TextView(this);
        urlLabel.setText("Server WebSocket URL:");
        urlLabel.setTextSize(15);
        urlLabel.setPadding(0, 0, 0, dp(6));
        layout.addView(urlLabel);

        // Server URL input
        urlInput = new EditText(this);
        urlInput.setHint("e.g. ws://<SERVER_IP>:8000/ws or ws://127.0.0.1:8000/ws");
        urlInput.setSingleLine(true);
        urlInput.setTextSize(14);
        SharedPreferences prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        String savedUrl = prefs.getString(KEY_SERVER_URL, "");
        if (savedUrl != null && !savedUrl.trim().isEmpty()) {
            urlInput.setText(savedUrl);
        }
        LinearLayout.LayoutParams inputParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        inputParams.bottomMargin = dp(4);
        layout.addView(urlInput, inputParams);

        // Quick helper button for ADB USB connection (127.0.0.1:8000)
        Button adbQuickBtn = new Button(this);
        adbQuickBtn.setText("⚡ Use USB ADB Localhost (127.0.0.1:8000)");
        adbQuickBtn.setTextSize(12);
        adbQuickBtn.setOnClickListener(v -> {
            urlInput.setText("ws://127.0.0.1:8000/ws");
            Toast.makeText(this, "Set to ws://127.0.0.1:8000/ws (Run 'adb reverse tcp:8000 tcp:8000' on PC)", Toast.LENGTH_SHORT).show();
        });
        LinearLayout.LayoutParams adbBtnParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        adbBtnParams.bottomMargin = dp(12);
        layout.addView(adbQuickBtn, adbBtnParams);

        // Security Token label
        TextView tokenLabel = new TextView(this);
        tokenLabel.setText("Security Auth Token (Required):");
        tokenLabel.setTextSize(15);
        tokenLabel.setPadding(0, 0, 0, dp(6));
        layout.addView(tokenLabel);

        // Security Token input
        tokenInput = new EditText(this);
        tokenInput.setHint("Enter Auth Token (configured in server .env)");
        tokenInput.setSingleLine(true);
        tokenInput.setTextSize(14);
        String savedToken = prefs.getString(KEY_AUTH_TOKEN, "");
        if (savedToken != null && !savedToken.trim().isEmpty()) {
            tokenInput.setText(savedToken);
        }
        LinearLayout.LayoutParams tokenParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        tokenParams.bottomMargin = dp(16);
        layout.addView(tokenInput, tokenParams);

        // Permissions button
        Button permButton = new Button(this);
        permButton.setText("1. Grant Permissions (Mic & Overlay)");
        permButton.setOnClickListener(v -> requestAllPermissions());
        LinearLayout.LayoutParams btnParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        btnParams.bottomMargin = dp(8);
        layout.addView(permButton, btnParams);

        // Accessibility settings button
        Button a11yButton = new Button(this);
        a11yButton.setText("2. Enable Accessibility Service");
        a11yButton.setOnClickListener(v -> {
            Intent intent = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
            startActivity(intent);
        });
        LinearLayout.LayoutParams a11yParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        a11yParams.bottomMargin = dp(8);
        layout.addView(a11yButton, a11yParams);

        // Battery optimization button
        Button batteryButton = new Button(this);
        batteryButton.setText("3. Disable Battery Optimization");
        batteryButton.setOnClickListener(v -> requestBatteryOptimizationWhitelist());
        LinearLayout.LayoutParams batteryParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        batteryParams.bottomMargin = dp(16);
        layout.addView(batteryButton, batteryParams);

        // Connect button
        connectButton = new Button(this);
        connectButton.setText("Connect & Start Orb");
        connectButton.setOnClickListener(v -> onConnectClicked());
        LinearLayout.LayoutParams connParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        connParams.bottomMargin = dp(24);
        layout.addView(connectButton, connParams);

        // Status text
        statusText = new TextView(this);
        statusText.setText("Status: Not connected");
        statusText.setTextSize(14);
        statusText.setPadding(0, dp(16), 0, 0);
        layout.addView(statusText);

        scrollView.addView(layout);
        setContentView(scrollView);

        // Initialize voice helpers
        SpeechRecognizerHelper.getInstance().init(this);
        TtsHelper.getInstance().init(this);
    }

    // ── Connect action ───────────────────────────────────────────────────

    private void onConnectClicked() {
        String url = urlInput.getText().toString().trim();
        if (url.isEmpty()) {
            Toast.makeText(this, "Please enter a server URL", Toast.LENGTH_SHORT).show();
            return;
        }

        // Validate WebSocket URL scheme
        if (!url.startsWith("wss://") && !url.startsWith("ws://")) {
            Toast.makeText(this, "Invalid URL scheme! Must start with wss:// (or ws:// for local dev)", Toast.LENGTH_LONG).show();
            return;
        }

        // Check accessibility service
        if (ArtemisAccessibilityService.getInstance() == null) {
            Toast.makeText(this,
                    "Please enable Artemis in Accessibility Settings first",
                    Toast.LENGTH_LONG).show();
            return;
        }

        // Check overlay permission
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(this)) {
            Toast.makeText(this,
                    "Please grant 'Draw over other apps' permission",
                    Toast.LENGTH_LONG).show();
            requestOverlayPermission();
            return;
        }

        // Check microphone permission
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&
                checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this,
                    "Please grant Microphone permission for voice commands",
                    Toast.LENGTH_LONG).show();
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, PERMISSION_REQUEST_CODE);
            return;
        }

        String token = tokenInput != null ? tokenInput.getText().toString().trim() : "";
        if (token.isEmpty()) {
            Toast.makeText(this, "Please enter the Security Auth Token from your server (.env)", Toast.LENGTH_LONG).show();
            return;
        }

        // Save URL and Token
        getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                .edit()
                .putString(KEY_SERVER_URL, url)
                .putString(KEY_AUTH_TOKEN, token)
                .apply();

        statusText.setText("Status: Connecting...");
        connectButton.setEnabled(false);

        // Initialize MessageRouter with the accessibility service
        MessageRouter.init(ArtemisAccessibilityService.getInstance());

        // Get device info
        DisplayMetrics dm = getResources().getDisplayMetrics();
        String deviceId = Build.SERIAL != null ? Build.SERIAL : Build.MODEL;

        // Initialize and connect WebSocket
        CloudWebSocketClient ws = CloudWebSocketClient.getInstance();
        ws.init(
                deviceId,
                dm.widthPixels,
                dm.heightPixels,
                Build.VERSION.RELEASE,
                Build.MODEL,
                dm.densityDpi
        );

        ws.setConnectionListener(new CloudWebSocketClient.ConnectionListener() {
            @Override
            public void onConnected(String sessionId) {
                runOnUiThread(() -> {
                    statusText.setText("Status: ✅ Connected (session: " + sessionId + ")");
                    connectButton.setEnabled(true);
                    connectButton.setText("Disconnect");

                    // Start the floating orb
                    Intent orbIntent = new Intent(SetupActivity.this, FloatingOrbService.class);
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        startForegroundService(orbIntent);
                    } else {
                        startService(orbIntent);
                    }

                    // Set orb to IDLE (connected)
                    FloatingOrbService orb = FloatingOrbService.getInstance();
                    if (orb != null) {
                        orb.updateState(OrbView.OrbState.IDLE);
                    }

                    Toast.makeText(SetupActivity.this,
                            "Connected! Tap the floating orb to speak.",
                            Toast.LENGTH_LONG).show();
                });
            }

            @Override
            public void onDisconnected() {
                runOnUiThread(() -> {
                    statusText.setText("Status: ❌ Disconnected");
                    connectButton.setEnabled(true);
                    connectButton.setText("Connect & Start Orb");

                    FloatingOrbService orb = FloatingOrbService.getInstance();
                    if (orb != null) {
                        orb.updateState(OrbView.OrbState.DISCONNECTED);
                    }
                });
            }

            @Override
            public void onError(String error) {
                runOnUiThread(() -> {
                    statusText.setText("Status: ⚠️ Error: " + error);
                    connectButton.setEnabled(true);
                });
            }

            @Override
            public void onStatusUpdate(String status, String message) {
                runOnUiThread(() -> {
                    FloatingOrbService orb = FloatingOrbService.getInstance();
                    if (orb != null) {
                        orb.updateStatus(status);
                    }
                });
            }

            @Override
            public void onSpeakRequest(String text) {
                TtsHelper.getInstance().speak(text);
            }
        });

        ws.connect(url, token);
    }

    // ── Permissions ──────────────────────────────────────────────────────

    private void requestBatteryOptimizationWhitelist() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            try {
                Intent intent = new Intent();
                String packageName = getPackageName();
                android.os.PowerManager pm = (android.os.PowerManager) getSystemService(POWER_SERVICE);
                if (pm != null && !pm.isIgnoringBatteryOptimizations(packageName)) {
                    intent.setAction(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
                    intent.setData(Uri.parse("package:" + packageName));
                    startActivity(intent);
                } else {
                    Toast.makeText(this, "Battery optimization already disabled for Artemis", Toast.LENGTH_SHORT).show();
                }
            } catch (Exception e) {
                Log.w(TAG, "Failed to open battery optimization settings: " + e.getMessage());
            }
        }
    }

    private void requestAllPermissions() {
        // Request microphone permission
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(
                        new String[]{Manifest.permission.RECORD_AUDIO},
                        PERMISSION_REQUEST_CODE);
            } else {
                Toast.makeText(this, "Microphone permission already granted",
                        Toast.LENGTH_SHORT).show();
            }

            // Request overlay permission
            if (!Settings.canDrawOverlays(this)) {
                requestOverlayPermission();
            }
        }
    }

    private void requestOverlayPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            Intent intent = new Intent(
                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName()));
            startActivityForResult(intent, OVERLAY_PERMISSION_CODE);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions,
                                           int[] grantResults) {
        if (requestCode == PERMISSION_REQUEST_CODE) {
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                Toast.makeText(this, "Microphone permission granted",
                        Toast.LENGTH_SHORT).show();
            } else {
                Toast.makeText(this, "Microphone permission is required for voice input",
                        Toast.LENGTH_LONG).show();
            }
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        // Don't destroy voice helpers here — they outlive the activity
    }

    // ── Utility ──────────────────────────────────────────────────────────

    private int dp(int dp) {
        return Math.round(dp * getResources().getDisplayMetrics().density);
    }
}
