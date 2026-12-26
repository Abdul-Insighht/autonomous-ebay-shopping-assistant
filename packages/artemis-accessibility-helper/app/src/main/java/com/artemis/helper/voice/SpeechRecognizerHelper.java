package com.artemis.helper.voice;

import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.util.Log;

import java.util.ArrayList;

/**
 * Wrapper around Android's {@link SpeechRecognizer} for voice-to-text conversion.
 *
 * <p>Must be created and used on the main thread.
 */
public class SpeechRecognizerHelper {

    private static final String TAG = "ArtemisSpeech";

    private static volatile SpeechRecognizerHelper instance;

    private Context appContext;
    private SpeechRecognizer recognizer;
    private SpeechCallback currentCallback;
    private volatile boolean sensitiveSuppressed = false;

    public void setSensitiveSuppressed(boolean suppressed) {
        this.sensitiveSuppressed = suppressed;
        if (suppressed && recognizer != null) {
            try {
                recognizer.cancel();
                Log.i(TAG, "Voice capture cancelled: sensitive context active.");
            } catch (Exception ignored) {}
        }
    }

    public boolean isSensitiveSuppressed() {
        return sensitiveSuppressed;
    }

    public interface SpeechCallback {
        void onResult(String text);
        void onError(String error);
    }

    private SpeechRecognizerHelper() {}

    public static SpeechRecognizerHelper getInstance() {
        if (instance == null) {
            synchronized (SpeechRecognizerHelper.class) {
                if (instance == null) {
                    instance = new SpeechRecognizerHelper();
                }
            }
        }
        return instance;
    }

    /**
     * Initialize with application context. Call once from the main thread.
     */
    public void init(Context context) {
        this.appContext = context.getApplicationContext();
        if (SpeechRecognizer.isRecognitionAvailable(appContext)) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(appContext);
            recognizer.setRecognitionListener(new InternalListener());
            Log.i(TAG, "SpeechRecognizer initialized");
        } else {
            Log.w(TAG, "Speech recognition not available on this device");
        }
    }

    /**
     * Start listening for speech. Results delivered via callback.
     */
    public void startListening(SpeechCallback callback) {
        if (sensitiveSuppressed) {
            Log.w(TAG, "Speech recognition rejected: voice capture suppressed in sensitive context.");
            if (callback != null) {
                callback.onError("Voice capture suppressed: sensitive screen / credentials context active.");
            }
            return;
        }

        if (recognizer == null) {
            Log.e(TAG, "SpeechRecognizer not initialized");
            if (callback != null) {
                callback.onError("Speech recognition not available");
            }
            return;
        }

        this.currentCallback = callback;

        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US");
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false);

        try {
            recognizer.startListening(intent);
            Log.i(TAG, "Listening started");
        } catch (Exception e) {
            Log.e(TAG, "Failed to start listening: " + e.getMessage());
            if (callback != null) {
                callback.onError("Failed to start: " + e.getMessage());
            }
        }
    }

    /**
     * Stop listening.
     */
    public void stopListening() {
        if (recognizer != null) {
            try {
                recognizer.stopListening();
            } catch (Exception ignored) {}
        }
    }

    /**
     * Release resources.
     */
    public void destroy() {
        if (recognizer != null) {
            try {
                recognizer.destroy();
            } catch (Exception ignored) {}
            recognizer = null;
        }
    }

    // ── Internal RecognitionListener ──────────────────────────────────────

    private class InternalListener implements RecognitionListener {

        @Override
        public void onReadyForSpeech(Bundle params) {
            Log.d(TAG, "Ready for speech");
        }

        @Override
        public void onBeginningOfSpeech() {
            Log.d(TAG, "Speech started");
        }

        @Override
        public void onRmsChanged(float rmsdB) {
            // Could be used to animate orb based on volume
        }

        @Override
        public void onBufferReceived(byte[] buffer) {}

        @Override
        public void onEndOfSpeech() {
            Log.d(TAG, "Speech ended");
        }

        @Override
        public void onError(int error) {
            String msg;
            switch (error) {
                case SpeechRecognizer.ERROR_NO_MATCH:
                    msg = "No speech detected";
                    break;
                case SpeechRecognizer.ERROR_NETWORK:
                case SpeechRecognizer.ERROR_NETWORK_TIMEOUT:
                    msg = "Network error";
                    break;
                case SpeechRecognizer.ERROR_AUDIO:
                    msg = "Audio recording error";
                    break;
                case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS:
                    msg = "Microphone permission required";
                    break;
                default:
                    msg = "Recognition error: " + error;
                    break;
            }
            Log.w(TAG, "Speech error: " + msg);
            if (currentCallback != null) {
                currentCallback.onError(msg);
                currentCallback = null;
            }
        }

        @Override
        public void onResults(Bundle results) {
            ArrayList<String> matches = results.getStringArrayList(
                    SpeechRecognizer.RESULTS_RECOGNITION);
            if (matches != null && !matches.isEmpty()) {
                String text = matches.get(0);
                Log.i(TAG, "Recognized: " + text);
                if (currentCallback != null) {
                    currentCallback.onResult(text);
                    currentCallback = null;
                }
            } else {
                if (currentCallback != null) {
                    currentCallback.onError("No results");
                    currentCallback = null;
                }
            }
        }

        @Override
        public void onPartialResults(Bundle partialResults) {}

        @Override
        public void onEvent(int eventType, Bundle params) {}
    }
}
