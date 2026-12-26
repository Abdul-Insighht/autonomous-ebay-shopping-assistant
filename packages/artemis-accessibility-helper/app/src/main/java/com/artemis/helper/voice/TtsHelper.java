package com.artemis.helper.voice;

import android.content.Context;
import android.speech.tts.TextToSpeech;
import android.util.Log;

import java.util.Locale;

/**
 * Wrapper around Android's {@link TextToSpeech} engine for spoken responses.
 *
 * <p>Used to read out task status updates and completion messages to the user.
 */
public class TtsHelper {

    private static final String TAG = "ArtemisTTS";

    private static volatile TtsHelper instance;

    private TextToSpeech tts;
    private boolean initialized = false;

    private TtsHelper() {}

    public static TtsHelper getInstance() {
        if (instance == null) {
            synchronized (TtsHelper.class) {
                if (instance == null) {
                    instance = new TtsHelper();
                }
            }
        }
        return instance;
    }

    private Context appContext;

    /**
     * Initialize the TTS engine. Call once from the main thread.
     */
    public void init(Context context) {
        this.appContext = context.getApplicationContext();
        tts = new TextToSpeech(appContext, status -> {
            if (status == TextToSpeech.SUCCESS) {
                int result = tts.setLanguage(Locale.US);
                if (result == TextToSpeech.LANG_MISSING_DATA
                        || result == TextToSpeech.LANG_NOT_SUPPORTED) {
                    Log.w(TAG, "English language not supported, trying default");
                    tts.setLanguage(Locale.getDefault());
                }
                // Slightly faster speech rate for a more assistant-like feel
                tts.setSpeechRate(1.1f);
                tts.setPitch(1.0f);
                initialized = true;
                Log.i(TAG, "TTS initialized");
            } else {
                Log.e(TAG, "TTS initialization failed: " + status);
            }
        });
    }

    /**
     * Check whether TalkBack or another touch exploration screen reader is active.
     */
    public boolean isTalkBackActive() {
        if (appContext == null) return false;
        try {
            android.view.accessibility.AccessibilityManager am =
                    (android.view.accessibility.AccessibilityManager) appContext.getSystemService(Context.ACCESSIBILITY_SERVICE);
            if (am != null && am.isEnabled() && am.isTouchExplorationEnabled()) {
                return true;
            }
        } catch (Exception ignored) {}
        return false;
    }

    /**
     * Speak text aloud.
     * When TalkBack is active, uses QUEUE_ADD (polite coexistence) instead of QUEUE_FLUSH.
     */
    public void speak(String text) {
        if (!initialized || tts == null) {
            Log.w(TAG, "TTS not initialized; dropping: " + text);
            return;
        }
        if (text == null || text.isEmpty()) return;

        int queueMode = isTalkBackActive() ? TextToSpeech.QUEUE_ADD : TextToSpeech.QUEUE_FLUSH;
        tts.speak(text, queueMode, null, "artemis_" + System.currentTimeMillis());
    }

    /**
     * Queue speech without interrupting ongoing playback.
     */
    public void speakQueued(String text) {
        if (!initialized || tts == null) return;
        if (text == null || text.isEmpty()) return;

        tts.speak(text, TextToSpeech.QUEUE_ADD, null, "artemis_" + System.currentTimeMillis());
    }

    /**
     * Stop any ongoing speech.
     */
    public void stop() {
        if (tts != null) {
            tts.stop();
        }
    }

    /**
     * Release TTS resources.
     */
    public void destroy() {
        if (tts != null) {
            tts.stop();
            tts.shutdown();
            tts = null;
            initialized = false;
        }
    }
}
