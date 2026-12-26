package com.artemis.helper.ui;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.util.AttributeSet;
import android.view.View;
import android.view.animation.AccelerateDecelerateInterpolator;

/**
 * Custom view that renders the animated floating orb.
 *
 * <p>The orb is a radial-gradient circle with a pulsating glow animation.
 * Its color changes based on the current state to give the user visual
 * feedback about what Artemis is doing.
 */
public class OrbView extends View {

    public enum OrbState {
        IDLE(0xFF4CAF50, 0xFF81C784),           // Green
        LISTENING(0xFF2196F3, 0xFF64B5F6),      // Blue
        THINKING(0xFFFFC107, 0xFFFFD54F),       // Amber/Yellow
        ACTING(0xFF9C27B0, 0xFFCE93D8),         // Purple
        USER_ACTION(0xFFFF9800, 0xFFFFB74D),    // Vibrant Orange Alert (Manual Input Required)
        DISCONNECTED(0xFFF44336, 0xFFE57373);    // Red

        final int primaryColor;
        final int glowColor;

        OrbState(int primary, int glow) {
            this.primaryColor = primary;
            this.glowColor = glow;
        }
    }

    private OrbState state = OrbState.DISCONNECTED;
    private final Paint orbPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint glowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private float pulseScale = 1.0f;
    private ValueAnimator pulseAnimator;

    public OrbView(Context context) {
        super(context);
        init();
    }

    public OrbView(Context context, AttributeSet attrs) {
        super(context, attrs);
        init();
    }

    private void init() {
        setLayerType(LAYER_TYPE_SOFTWARE, null); // Required for shadow blur
        shadowPaint.setColor(0x40000000);
        shadowPaint.setMaskFilter(new android.graphics.BlurMaskFilter(8f, android.graphics.BlurMaskFilter.Blur.NORMAL));

        startPulseAnimation();
        updateAccessibilityProperties();
    }

    public void setState(OrbState newState) {
        if (this.state != newState) {
            this.state = newState;
            // Adjust pulse speed based on state
            if (pulseAnimator != null) {
                pulseAnimator.cancel();
            }
            startPulseAnimation();
            updateAccessibilityProperties();
            invalidate();
        }
    }

    private void updateAccessibilityProperties() {
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_YES);
        setFocusable(true);
        String desc;
        switch (state) {
            case IDLE:
                desc = "Artemis Assistant idle. Tap to give voice command, double tap to stop.";
                break;
            case LISTENING:
                desc = "Artemis is listening to your voice.";
                break;
            case THINKING:
                desc = "Artemis is thinking and planning.";
                break;
            case ACTING:
                desc = "Artemis is performing actions on screen. Double tap to halt.";
                break;
            case USER_ACTION:
                desc = "Artemis security alert: user action required on screen. Tap orb to resume when finished.";
                break;
            case DISCONNECTED:
                desc = "Artemis Assistant disconnected.";
                break;
            default:
                desc = "Artemis floating assistant.";
                break;
        }
        setContentDescription(desc);
    }

    @Override
    public void onInitializeAccessibilityNodeInfo(android.view.accessibility.AccessibilityNodeInfo info) {
        super.onInitializeAccessibilityNodeInfo(info);
        info.setClassName("android.widget.Button");
        info.setClickable(true);
        if (state == OrbState.USER_ACTION) {
            info.addAction(new android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction(
                    android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK, "Resume task"));
        } else {
            info.addAction(new android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction(
                    android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK, "Start voice command"));
        }
    }

    public OrbState getState() {
        return state;
    }

    private void startPulseAnimation() {
        long duration;
        float minScale, maxScale;

        switch (state) {
            case LISTENING:
                duration = 600;
                minScale = 0.85f;
                maxScale = 1.15f;
                break;
            case THINKING:
                duration = 800;
                minScale = 0.9f;
                maxScale = 1.1f;
                break;
            case ACTING:
                duration = 400;
                minScale = 0.92f;
                maxScale = 1.08f;
                break;
            case USER_ACTION:
                duration = 700;
                minScale = 0.88f;
                maxScale = 1.12f;
                break;
            case DISCONNECTED:
                duration = 2000;
                minScale = 0.95f;
                maxScale = 1.05f;
                break;
            default: // IDLE
                duration = 1500;
                minScale = 0.95f;
                maxScale = 1.05f;
                break;
        }

        pulseAnimator = ValueAnimator.ofFloat(minScale, maxScale);
        pulseAnimator.setDuration(duration);
        pulseAnimator.setRepeatCount(ValueAnimator.INFINITE);
        pulseAnimator.setRepeatMode(ValueAnimator.REVERSE);
        pulseAnimator.setInterpolator(new AccelerateDecelerateInterpolator());
        pulseAnimator.addUpdateListener(animation -> {
            pulseScale = (float) animation.getAnimatedValue();
            invalidate();
        });
        pulseAnimator.start();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);

        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        float baseRadius = Math.min(cx, cy) * 0.8f;
        float radius = baseRadius * pulseScale;
        float glowRadius = radius * 1.3f;

        // Draw shadow
        canvas.drawCircle(cx + 2, cy + 2, radius, shadowPaint);

        // Draw glow
        glowPaint.setShader(new RadialGradient(
                cx, cy, glowRadius,
                state.glowColor & 0x60FFFFFF, // Semi-transparent glow
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
        ));
        canvas.drawCircle(cx, cy, glowRadius, glowPaint);

        // Draw orb
        orbPaint.setShader(new RadialGradient(
                cx - radius * 0.3f, cy - radius * 0.3f, radius * 1.5f,
                lighten(state.primaryColor, 0.3f),
                darken(state.primaryColor, 0.2f),
                Shader.TileMode.CLAMP
        ));
        canvas.drawCircle(cx, cy, radius, orbPaint);

        // Draw highlight (top-left light reflection)
        Paint highlightPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        highlightPaint.setShader(new RadialGradient(
                cx - radius * 0.25f, cy - radius * 0.25f, radius * 0.6f,
                0x40FFFFFF,
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
        ));
        canvas.drawCircle(cx - radius * 0.15f, cy - radius * 0.15f, radius * 0.5f, highlightPaint);
    }

    @Override
    protected void onDetachedFromWindow() {
        super.onDetachedFromWindow();
        if (pulseAnimator != null) {
            pulseAnimator.cancel();
        }
    }

    // ── Color helpers ────────────────────────────────────────────────────

    private static int lighten(int color, float factor) {
        int r = Math.min(255, (int) (Color.red(color) + (255 - Color.red(color)) * factor));
        int g = Math.min(255, (int) (Color.green(color) + (255 - Color.green(color)) * factor));
        int b = Math.min(255, (int) (Color.blue(color) + (255 - Color.blue(color)) * factor));
        return Color.argb(Color.alpha(color), r, g, b);
    }

    private static int darken(int color, float factor) {
        int r = (int) (Color.red(color) * (1 - factor));
        int g = (int) (Color.green(color) * (1 - factor));
        int b = (int) (Color.blue(color) * (1 - factor));
        return Color.argb(Color.alpha(color), r, g, b);
    }
}
