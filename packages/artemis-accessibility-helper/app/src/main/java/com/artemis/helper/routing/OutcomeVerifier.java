package com.artemis.helper.routing;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import com.artemis.helper.ArtemisAccessibilityService;

/**
 * Verifies that a locally dispatched action or intent produced the expected device outcome.
 */
public class OutcomeVerifier {

    private static final String TAG = "OutcomeVerifier";

    public interface VerificationCallback {
        void onVerified(boolean success, String message);
    }

    /**
     * Verifies that the expected target package is brought into the foreground within timeout.
     */
    public static void verifyAppForeground(Context context, String expectedPackage, long timeoutMs, VerificationCallback callback) {
        if (callback == null) return;

        ArtemisAccessibilityService a11y = ArtemisAccessibilityService.getInstance();
        if (a11y == null) {
            callback.onVerified(false, "AccessibilityService not active to verify foreground");
            return;
        }

        final Handler handler = new Handler(Looper.getMainLooper());
        final long startTime = System.currentTimeMillis();
        final long checkIntervalMs = 200;

        Runnable checkRunnable = new Runnable() {
            @Override
            public void run() {
                String currentPackage = a11y.getCurrentPackageName();
                if (expectedPackage != null && expectedPackage.equalsIgnoreCase(currentPackage)) {
                    Log.i(TAG, "Foreground verified for package: " + expectedPackage);
                    callback.onVerified(true, "Foreground package confirmed: " + expectedPackage);
                    return;
                }

                if (System.currentTimeMillis() - startTime >= timeoutMs) {
                    Log.w(TAG, "Foreground verification timed out for package: " + expectedPackage + " (current: " + currentPackage + ")");
                    callback.onVerified(false, "Foreground verification timed out; currently in " + currentPackage);
                    return;
                }

                handler.postDelayed(this, checkIntervalMs);
            }
        };

        handler.postDelayed(checkRunnable, checkIntervalMs);
    }
}
