package com.artemis.helper.network;

import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;

/**
 * Persistent WebSocket client connecting to the Artemis cloud backend.
 *
 * <p>Features:
 * <ul>
 *   <li>Auto-reconnect with exponential backoff (1s → 2s → 4s → … → 30s)</li>
 *   <li>Device registration on connect</li>
 *   <li>Bidirectional JSON message routing via {@link MessageRouter}</li>
 * </ul>
 */
public class CloudWebSocketClient {

    private static final String TAG = "ArtemisCloudWS";
    private static final int MAX_BACKOFF_MS = 30_000;

    private static volatile CloudWebSocketClient instance;

    private OkHttpClient httpClient;
    private WebSocket webSocket;
    private String serverUrl;
    private String deviceId;
    private int screenWidth;
    private int screenHeight;
    private String osVersion;
    private String model;
    private int densityDpi;

    private final AtomicBoolean connected = new AtomicBoolean(false);
    private final AtomicBoolean shouldReconnect = new AtomicBoolean(true);
    private final AtomicInteger backoffMs = new AtomicInteger(1000);

    private ConnectionListener connectionListener;
    private String sessionId;

    public interface ConnectionListener {
        void onConnected(String sessionId);
        void onDisconnected();
        void onError(String error);
        void onStatusUpdate(String status, String message);
        void onSpeakRequest(String text);
    }

    private CloudWebSocketClient() {
        httpClient = new OkHttpClient.Builder()
                .readTimeout(0, TimeUnit.MILLISECONDS) // No timeout for WebSocket
                .pingInterval(30, TimeUnit.SECONDS)     // Keep-alive ping
                .build();
    }

    public static CloudWebSocketClient getInstance() {
        if (instance == null) {
            synchronized (CloudWebSocketClient.class) {
                if (instance == null) {
                    instance = new CloudWebSocketClient();
                }
            }
        }
        return instance;
    }

    /**
     * Initialize with device info. Must be called before {@link #connect(String)}.
     */
    public void init(String deviceId, int width, int height,
                     String osVersion, String model, int densityDpi) {
        this.deviceId = deviceId;
        this.screenWidth = width;
        this.screenHeight = height;
        this.osVersion = osVersion;
        this.model = model;
        this.densityDpi = densityDpi;
    }

    private final List<ConnectionListener> listeners = new CopyOnWriteArrayList<>();

    public void addConnectionListener(ConnectionListener listener) {
        if (listener != null && !listeners.contains(listener)) {
            listeners.add(listener);
        }
    }

    public void removeConnectionListener(ConnectionListener listener) {
        if (listener != null) {
            listeners.remove(listener);
        }
    }

    public void setConnectionListener(ConnectionListener listener) {
        listeners.clear();
        if (listener != null) {
            listeners.add(listener);
        }
    }

    public boolean isConnected() {
        return connected.get();
    }

    public String getSessionId() {
        return sessionId;
    }

    // ── Connect / Disconnect ─────────────────────────────────────────────

    private String authToken;

    public void connect(String url) {
        connect(url, null);
    }

    public void connect(String url, String token) {
        this.serverUrl = url;
        this.authToken = token;
        shouldReconnect.set(true);
        backoffMs.set(1000);
        doConnect();
    }

    public void disconnect() {
        shouldReconnect.set(false);
        if (webSocket != null) {
            webSocket.close(1000, "Client disconnect");
            webSocket = null;
        }
        connected.set(false);
        for (ConnectionListener listener : listeners) {
            listener.onDisconnected();
        }
    }

    private void doConnect() {
        if (serverUrl == null || serverUrl.isEmpty()) {
            Log.e(TAG, "Server URL not set");
            return;
        }

        String finalUrl = serverUrl;
        Request.Builder requestBuilder = new Request.Builder();
        if (authToken != null && !authToken.trim().isEmpty()) {
            String trimmedToken = authToken.trim();
            requestBuilder.addHeader("X-Auth-Token", trimmedToken);
            requestBuilder.addHeader("Authorization", "Bearer " + trimmedToken);
        }
        requestBuilder.url(finalUrl);
        Log.i(TAG, "Connecting to Artemis gateway (URL and credentials redacted)");
        Request request = requestBuilder.build();

        webSocket = httpClient.newWebSocket(request, new WebSocketListener() {
            @Override
            public void onOpen(WebSocket ws, Response response) {
                Log.i(TAG, "WebSocket connected");
                connected.set(true);
                backoffMs.set(1000); // Reset backoff on success
                sendRegister();
            }

            @Override
            public void onMessage(WebSocket ws, String text) {
                try {
                    JSONObject msg = new JSONObject(text);
                    handleMessage(msg);
                } catch (JSONException e) {
                    Log.w(TAG, "Invalid JSON from server: " + e.getMessage());
                }
            }

            @Override
            public void onClosed(WebSocket ws, int code, String reason) {
                Log.i(TAG, "WebSocket closed: " + code + " " + reason);
                connected.set(false);
                for (ConnectionListener listener : listeners) {
                    listener.onDisconnected();
                }
                scheduleReconnect();
            }

            @Override
            public void onFailure(WebSocket ws, Throwable t, Response response) {
                Log.e(TAG, "WebSocket error: " + t.getMessage());
                connected.set(false);
                for (ConnectionListener listener : listeners) {
                    listener.onError(t.getMessage());
                }
                scheduleReconnect();
            }
        });
    }

    private void scheduleReconnect() {
        if (!shouldReconnect.get()) return;

        int delay = backoffMs.getAndUpdate(v -> Math.min(v * 2, MAX_BACKOFF_MS));
        Log.i(TAG, "Reconnecting in " + delay + "ms...");

        new Thread(() -> {
            try {
                Thread.sleep(delay);
                if (shouldReconnect.get()) {
                    doConnect();
                }
            } catch (InterruptedException ignored) {}
        }).start();
    }

    // ── Outbound messages ────────────────────────────────────────────────

    private void sendRegister() {
        try {
            JSONObject msg = new JSONObject();
            msg.put("type", "register");
            msg.put("device_id", deviceId != null ? deviceId : "unknown");
            msg.put("width", screenWidth);
            msg.put("height", screenHeight);
            if (osVersion != null) msg.put("os_version", osVersion);
            if (model != null) msg.put("model", model);
            msg.put("density_dpi", densityDpi);
            send(msg);
        } catch (JSONException e) {
            Log.e(TAG, "Failed to build register message", e);
        }
    }

    public void sendUserPrompt(String prompt) {
        try {
            JSONObject msg = new JSONObject();
            msg.put("type", "user_prompt");
            msg.put("prompt", prompt);
            if (sessionId != null) msg.put("session_id", sessionId);
            send(msg);
        } catch (JSONException e) {
            Log.e(TAG, "Failed to send user prompt", e);
        }
    }

    public void sendStop() {
        try {
            JSONObject msg = new JSONObject();
            msg.put("type", "stop_task");
            if (sessionId != null) msg.put("session_id", sessionId);
            send(msg);
        } catch (JSONException e) {
            Log.e(TAG, "Failed to send stop task", e);
        }
    }

    public void sendScreenResponse(String requestId, JSONObject screenData) {
        try {
            screenData.put("protocol_version", 1);
            screenData.put("type", "screen_response");
            screenData.put("request_id", requestId);
            send(screenData);
        } catch (JSONException e) {
            Log.e(TAG, "Failed to send screen response", e);
        }
    }

    public void sendActionResult(String requestId, boolean success, String error) {
        sendActionResult(requestId, null, -1, success, error);
    }

    public void sendActionResult(String requestId, String commandId, int stateVersion, boolean success, String error) {
        sendActionResult(requestId, commandId, stateVersion, success, error, null);
    }

    public void sendActionResult(String requestId, String commandId, int stateVersion, boolean success, String error, JSONObject extra) {
        try {
            JSONObject msg = new JSONObject();
            msg.put("protocol_version", 1);
            msg.put("type", "action_result");
            msg.put("request_id", requestId);
            if (commandId != null && !commandId.isEmpty()) msg.put("command_id", commandId);
            if (stateVersion > 0) msg.put("state_version", stateVersion);
            msg.put("success", success);
            if (error != null) msg.put("error", error);
            if (extra != null) {
                java.util.Iterator<String> keys = extra.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    msg.put(k, extra.get(k));
                }
            }
            send(msg);
        } catch (JSONException e) {
            Log.e(TAG, "Failed to send action result", e);
        }
    }

    public void sendPackageEvent(String eventType, String packageName, String label) {
        try {
            JSONObject msg = new JSONObject();
            msg.put("protocol_version", 1);
            msg.put("type", "package_change");
            msg.put("event", eventType);
            msg.put("package", packageName);
            if (label != null) msg.put("label", label);
            send(msg);
            Log.i(TAG, "Sent package_change event: " + eventType + " for " + packageName + " (" + label + ")");
        } catch (JSONException e) {
            Log.e(TAG, "Failed to send package_change event", e);
        }
    }

    public void sendJson(JSONObject msg) {
        send(msg);
    }

    private void send(JSONObject msg) {
        if (webSocket != null && connected.get()) {
            webSocket.send(msg.toString());
        } else {
            Log.w(TAG, "Cannot send — WebSocket not connected");
        }
    }

    // ── Inbound message handling ─────────────────────────────────────────

    private void handleMessage(JSONObject msg) {
        String type = msg.optString("type", "");

        switch (type) {
            case "register_ack":
                sessionId = msg.optString("session_id", null);
                Log.i(TAG, "Registered with session: " + sessionId);
                for (ConnectionListener listener : listeners) {
                    listener.onConnected(sessionId);
                }
                break;

            case "request_screen":
            case "execute_action":
                // Delegate to MessageRouter for local execution
                MessageRouter router = MessageRouter.getInstance();
                if (router != null) {
                    router.route(msg);
                } else {
                    Log.w(TAG, "MessageRouter not initialized");
                }
                break;

            case "manual_takeover":
                MessageRouter routerTakeover = MessageRouter.getInstance();
                if (routerTakeover != null) {
                    routerTakeover.handleManualTakeoverResponse(msg);
                }
                break;

            case "task_status":
                String status = msg.optString("status", "");
                String message = msg.optString("message", "");
                for (ConnectionListener listener : listeners) {
                    listener.onStatusUpdate(status, message);
                }
                break;

            case "user_action_required":
            case "confirmation_required":
                String barrierMsg = msg.optString("message", "Security verification required. Please complete on your screen and say continue.");
                for (ConnectionListener listener : listeners) {
                    listener.onStatusUpdate("user_action_required", barrierMsg);
                    listener.onSpeakRequest(barrierMsg);
                }
                break;

            case "speak":
                String text = msg.optString("text", "");
                for (ConnectionListener listener : listeners) {
                    listener.onSpeakRequest(text);
                }
                break;

            case "pong":
                Log.d(TAG, "Pong received");
                break;

            default:
                Log.d(TAG, "Unknown message type: " + type);
                break;
        }
    }
}
