package com.artemis.helper;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Path;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.accessibility.AccessibilityNodeInfo;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Synchronous gesture and action executor using native AccessibilityService APIs.
 * Works without requiring UiAutomation or root privileges.
 */
public final class GestureController {

    private static final String TAG = "ArtemisGestureCtrl";
    private static final Handler MAIN_HANDLER = new Handler(Looper.getMainLooper());

    private GestureController() {}

    public static boolean tap(AccessibilityService service, float x, float y, long timeoutMs) {
        Path path = new Path();
        path.moveTo(x, y);
        GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0L, 60L);
        GestureDescription gesture = new GestureDescription.Builder().addStroke(stroke).build();
        return dispatchSynchronous(service, gesture, timeoutMs);
    }

    public static boolean doubleTap(AccessibilityService service, float x, float y, long timeoutMs) {
        if (!tap(service, x, y, timeoutMs)) return false;
        try {
            Thread.sleep(100L);
        } catch (InterruptedException ignored) {}
        return tap(service, x, y, timeoutMs);
    }

    public static boolean longPress(AccessibilityService service, float x, float y, long durationMs, long timeoutMs) {
        Path path = new Path();
        path.moveTo(x, y);
        long pressDur = Math.max(500L, Math.min(durationMs, 5000L));
        GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0L, pressDur);
        GestureDescription gesture = new GestureDescription.Builder().addStroke(stroke).build();
        return dispatchSynchronous(service, gesture, timeoutMs + pressDur);
    }

    public static boolean swipe(
            AccessibilityService service,
            float x1, float y1, float x2, float y2,
            long durationMs, long timeoutMs
    ) {
        Path path = new Path();
        path.moveTo(x1, y1);
        path.lineTo(x2, y2);
        long safeDuration = Math.max(50L, Math.min(durationMs, 5000L));
        GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0L, safeDuration);
        GestureDescription gesture = new GestureDescription.Builder().addStroke(stroke).build();
        return dispatchSynchronous(service, gesture, timeoutMs + safeDuration);
    }

    public static boolean setText(AccessibilityService service, String text) {
        return setText(service, text, false);
    }

    /**
     * Sets (or, with {@code append}, extends) the text of the focused / first editable field.
     * ACTION_SET_TEXT replaces the whole content; appending mirrors what typing through an
     * IME does, which is the contract the host's send_text has always had.
     */
    public static boolean setText(AccessibilityService service, String text, boolean append) {
        AccessibilityNodeInfo inputNode = HierarchyDumper.findInputNode(service);
        if (inputNode == null) {
            Log.w(TAG, "No editable/focused input node found for setText");
            return false;
        }
        try {
            String value = text == null ? "" : text;
            if (append) {
                CharSequence existing = inputNode.getText();
                boolean showingHint = false;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    try {
                        showingHint = inputNode.isShowingHintText();
                    } catch (Throwable ignored) {}
                }
                if (existing != null && existing.length() > 0 && !showingHint) {
                    value = existing.toString() + value;
                }
            }
            Bundle args = new Bundle();
            args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value);
            return inputNode.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        } catch (Throwable t) {
            Log.w(TAG, "performAction ACTION_SET_TEXT failed", t);
            return false;
        } finally {
            HierarchyDumper.safeRecycle(inputNode);
        }
    }

    public static boolean clearText(AccessibilityService service) {
        return setText(service, "");
    }

    public static boolean performGlobalAction(AccessibilityService service, String actionName) {
        if (actionName == null) return false;
        int actionId;
        String lower = actionName.toLowerCase();
        switch (lower) {
            case "back":
                actionId = AccessibilityService.GLOBAL_ACTION_BACK;
                break;
            case "home":
                actionId = AccessibilityService.GLOBAL_ACTION_HOME;
                break;
            case "recents":
                actionId = AccessibilityService.GLOBAL_ACTION_RECENTS;
                break;
            case "notifications":
                actionId = AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS;
                break;
            case "quick_settings":
                actionId = AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS;
                break;
            case "power_dialog":
                actionId = AccessibilityService.GLOBAL_ACTION_POWER_DIALOG;
                break;
            case "toggle_split_screen":
                actionId = AccessibilityService.GLOBAL_ACTION_TOGGLE_SPLIT_SCREEN;
                break;
            case "lock_screen":
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    actionId = AccessibilityService.GLOBAL_ACTION_LOCK_SCREEN;
                } else {
                    return false;
                }
                break;
            case "take_screenshot":
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    actionId = AccessibilityService.GLOBAL_ACTION_TAKE_SCREENSHOT;
                } else {
                    return false;
                }
                break;
            default:
                return false;
        }
        return service.performGlobalAction(actionId);
    }

    private static boolean dispatchSynchronous(
            final AccessibilityService service,
            final GestureDescription gesture,
            long timeoutMs
    ) {
        final com.artemis.helper.ui.FloatingOrbService orb = com.artemis.helper.ui.FloatingOrbService.getInstance();
        if (orb != null) {
            orb.setTouchPassThrough(true);
        }

        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean result = new AtomicBoolean(false);

        MAIN_HANDLER.post(new Runnable() {
            @Override
            public void run() {
                try {
                    service.dispatchGesture(gesture, new AccessibilityService.GestureResultCallback() {
                        @Override
                        public void onCompleted(GestureDescription gestureDescription) {
                            if (orb != null) {
                                orb.setTouchPassThrough(false);
                            }
                            result.set(true);
                            latch.countDown();
                        }

                        @Override
                        public void onCancelled(GestureDescription gestureDescription) {
                            if (orb != null) {
                                orb.setTouchPassThrough(false);
                            }
                            result.set(false);
                            latch.countDown();
                        }
                    }, null);
                } catch (Throwable t) {
                    Log.w(TAG, "dispatchGesture threw exception", t);
                    if (orb != null) {
                        orb.setTouchPassThrough(false);
                    }
                    result.set(false);
                    latch.countDown();
                }
            }
        });

        try {
            boolean done = latch.await(timeoutMs, TimeUnit.MILLISECONDS) && result.get();
            if (orb != null) {
                orb.setTouchPassThrough(false);
            }
            return done;
        } catch (InterruptedException e) {
            if (orb != null) {
                orb.setTouchPassThrough(false);
            }
            return false;
        }
    }

    /**
     * Write text to the system clipboard. Clipboard writes are allowed from any
     * app on every API level (only reads are restricted since Android 10), so this
     * is the IME-free path the host uses for multiline and non-ASCII input:
     * set the clip here, then KEYCODE_PASTE over adb.
     */
    public static boolean setClipboard(final AccessibilityService service, final String text) {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean ok = new AtomicBoolean(false);
        MAIN_HANDLER.post(new Runnable() {
            @Override
            public void run() {
                try {
                    ClipboardManager cm = (ClipboardManager) service.getSystemService(Context.CLIPBOARD_SERVICE);
                    if (cm != null) {
                        cm.setPrimaryClip(ClipData.newPlainText("artemis", text == null ? "" : text));
                        ok.set(true);
                    }
                } catch (Throwable t) {
                    Log.w(TAG, "setClipboard failed: " + t.getMessage());
                } finally {
                    latch.countDown();
                }
            }
        });
        try {
            latch.await(2000, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        return ok.get();
    }

    /**
     * Finds and clicks an AccessibilityNodeInfo by view-id, text, or content-description.
     * Dynamic-first: attempts ACTION_CLICK on the node or its clickable parent;
     * Coordinate-fallback: taps the center coordinates of node bounds if direct click fails.
     */
    public static boolean clickSemanticNode(
            AccessibilityService service,
            String resourceId,
            String text,
            String contentDesc,
            long timeoutMs
    ) {
        if (service == null) return false;
        AccessibilityNodeInfo root = service.getRootInActiveWindow();
        if (root == null) return false;

        AccessibilityNodeInfo targetNode = null;
        try {
            // 1. By resource ID
            if (resourceId != null && !resourceId.trim().isEmpty()) {
                List<AccessibilityNodeInfo> nodes = root.findAccessibilityNodeInfosByViewId(resourceId.trim());
                if (nodes != null && !nodes.isEmpty()) {
                    targetNode = nodes.get(0);
                }
            }

            // 2. By text
            if (targetNode == null && text != null && !text.trim().isEmpty()) {
                List<AccessibilityNodeInfo> nodes = root.findAccessibilityNodeInfosByText(text.trim());
                if (nodes != null && !nodes.isEmpty()) {
                    targetNode = nodes.get(0);
                }
            }

            // 3. Search by content description
            if (targetNode == null && contentDesc != null && !contentDesc.trim().isEmpty()) {
                targetNode = findNodeByContentDesc(root, contentDesc.trim().toLowerCase());
            }

            if (targetNode == null) {
                Log.w(TAG, "clickSemanticNode: Node not found for resId=" + resourceId + " text=" + text);
                return false;
            }

            // Dynamic attempt: ACTION_CLICK on the node or its clickable parent
            AccessibilityNodeInfo clickTarget = targetNode;
            while (clickTarget != null) {
                if (clickTarget.isClickable()) {
                    if (clickTarget.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                        Log.i(TAG, "clickSemanticNode: ACTION_CLICK succeeded on node");
                        return true;
                    }
                }
                clickTarget = clickTarget.getParent();
            }

            // Coordinate fallback: tap center coordinates
            android.graphics.Rect bounds = new android.graphics.Rect();
            targetNode.getBoundsInScreen(bounds);
            if (bounds.width() > 0 && bounds.height() > 0) {
                float cx = bounds.exactCenterX();
                float cy = bounds.exactCenterY();
                Log.i(TAG, "clickSemanticNode: falling back to center coordinate tap at (" + cx + ", " + cy + ")");
                return tap(service, cx, cy, timeoutMs);
            }

            return false;
        } catch (Throwable t) {
            Log.w(TAG, "clickSemanticNode failed", t);
            return false;
        } finally {
            HierarchyDumper.safeRecycle(root);
            HierarchyDumper.safeRecycle(targetNode);
        }
    }

    private static AccessibilityNodeInfo findNodeByContentDesc(AccessibilityNodeInfo root, String lowerDesc) {
        if (root == null) return null;
        CharSequence desc = root.getContentDescription();
        if (desc != null && desc.toString().toLowerCase().contains(lowerDesc)) {
            return root;
        }
        for (int i = 0; i < root.getChildCount(); i++) {
            AccessibilityNodeInfo child = root.getChild(i);
            if (child != null) {
                AccessibilityNodeInfo found = findNodeByContentDesc(child, lowerDesc);
                if (found != null) return found;
                HierarchyDumper.safeRecycle(child);
            }
        }
        return null;
    }
}
