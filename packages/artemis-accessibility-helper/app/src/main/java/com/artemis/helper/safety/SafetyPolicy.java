package com.artemis.helper.safety;

import android.util.Log;

import com.artemis.helper.A11yNode;

import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * High-consequence policy gates, barrier handover & action-specific retry limits.
 * Implements the Artemis Safety Handover protocol:
 * - Device-side sensitive screen classification (Password, OTP, Payment, Biometric).
 * - Suppression of screenshots and XML dumping on sensitive screens.
 * - Prevention of automated execution on binding financial action controls.
 * - Strictly ZERO automatic retries on Payments, Checkouts, Money transfers, and Order confirmations.
 * - Maximum 2 retries on read-only UI inspections.
 * - Maximum 1 retry on search focus or app launch intents.
 */
public class SafetyPolicy {

    private static final String TAG = "SafetyPolicy";

    public enum ActionCategory {
        READ_ONLY_INSPECTION(2),
        SEARCH_FOCUS(1),
        APP_LAUNCH(1),
        TIMER_CREATION(0),
        PAYMENT_CHECKOUT(0),
        MESSAGE_ORDER_RIDE(0),
        GENERAL(1);

        public final int maxRetries;

        ActionCategory(int maxRetries) {
            this.maxRetries = maxRetries;
        }
    }

    public static final class SensitivityEvaluation {
        public final boolean isSensitive;
        public final String barrierType;
        public final String reason;

        public SensitivityEvaluation(boolean isSensitive, String barrierType, String reason) {
            this.isSensitive = isSensitive;
            this.barrierType = barrierType;
            this.reason = reason;
        }

        public static SensitivityEvaluation safe() {
            return new SensitivityEvaluation(false, "NONE", "Screen is non-sensitive.");
        }

        public static SensitivityEvaluation sensitive(String barrierType, String reason) {
            return new SensitivityEvaluation(true, barrierType, reason);
        }
    }

    private static final Pattern PATTERN_PAYMENT = Pattern.compile(
            ".*(?:pay\\s+now|place\\s+order|confirm\\s+order|confirm\\s+payment|buy\\s+now|checkout|card\\s+number|cvv|expiry|easypaisa|jazzcash|send\\s+money|transfer\\s+funds|enter\\s+pin|upi\\s+pin).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_BINDING_FINANCIAL_ACTION = Pattern.compile(
            ".*(?:place\\s+order|pay\\s+now|confirm\\s+payment|confirm\\s+order|commit\\s+to\\s+buy|complete\\s+purchase|authorize\\s+payment|accept\\s+offer|place\\s+bid|confirm\\s+bid|submit\\s+bid|review\\s+(?:&|and)\\s+confirm|confirm\\s+(?:&|and)\\s+pay|buy\\s+it\\s+now|submit\\s+order|confirm\\s+purchase|review\\s+and\\s+buy).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_SENSITIVE_BARRIER = Pattern.compile(
            ".*(?:login|sign\\s+in|password|passcode|otp|verification\\s+code|captcha|biometric|fingerprint|face\\s+id).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_PASSWORD_FIELD = Pattern.compile(
            ".*(?:password|passwd|pwd|passcode|pin|security\\s+code).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_OTP_FIELD = Pattern.compile(
            ".*(?:otp|one\\s+time\\s+password|verification\\s+code|verify\\s+code|sms\\s+code|auth\\s+code|2fa).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_CARD_PAYMENT_FIELD = Pattern.compile(
            ".*(?:card\\s+number|credit\\s+card|debit\\s+card|cvv|cvc|security\\s+code|expiration|exp\\s+date|billing\\s+address).*",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern PATTERN_MESSAGE_ORDER_RIDE = Pattern.compile(
            ".*(?:send\\s+message|send\\s+sms|book\\s+ride|confirm\\s+ride|accept\\s+fare|order\\s+food).*",
            Pattern.CASE_INSENSITIVE);

    /**
     * Determines whether an action targets a binding financial confirmation control that MUST NEVER be auto-tapped.
     */
    public static boolean isBindingFinancialAction(String text, String contentDesc, String resId) {
        String combined = ((text != null ? text : "") + " "
                + (contentDesc != null ? contentDesc : "") + " "
                + (resId != null ? resId : "")).toLowerCase(Locale.ROOT);

        return PATTERN_BINDING_FINANCIAL_ACTION.matcher(combined).matches();
    }

    /**
     * Hit-tests an A11yNode tree to find the deepest node containing coordinates (x, y).
     */
    public static A11yNode findHitNode(A11yNode node, float x, float y) {
        if (node == null) return null;
        if (x < node.left || x > node.right || y < node.top || y > node.bottom) {
            return null;
        }
        for (A11yNode child : node.children) {
            A11yNode hit = findHitNode(child, x, y);
            if (hit != null) {
                return hit;
            }
        }
        return node;
    }

    /**
     * Resolves whether numeric coordinates (x, y) target a binding financial control
     * or land on an interactive/unverified control in a sensitive checkout or unknown-risk screen.
     * Enforces fail-closed protection when hierarchy evidence is unavailable or target is unverified.
     */
    public static boolean isCoordinateBindingFinancialAction(List<A11yNode> rootSnapshots, float x, float y, String packageName, String activityName) {
        String pkg = (packageName != null ? packageName : "").toLowerCase(Locale.ROOT);
        String act = (activityName != null ? activityName : "").toLowerCase(Locale.ROOT);

        // Fail-closed Rule 1: Empty or unavailable accessibility hierarchy in sensitive flows
        if (rootSnapshots == null || rootSnapshots.isEmpty()) {
            if (pkg.contains("ebay") || pkg.contains("chrome") || act.contains("checkout")
                    || act.contains("cart") || act.contains("pay") || act.contains("auth") || act.contains("sign")) {
                Log.w(TAG, "Fail-closed: Accessibility hierarchy is unavailable in sensitive context (" + pkg + "/" + act + "). Blocking automated coordinate tap.");
                return true;
            }
            return false;
        }

        // 1. Direct hit-test against binding financial controls
        boolean hitFound = false;
        for (A11yNode root : rootSnapshots) {
            A11yNode hit = findHitNode(root, x, y);
            if (hit != null) {
                hitFound = true;
                if (isBindingFinancialAction(hit.text, hit.contentDesc, hit.resourceId)) {
                    return true;
                }
            }
        }

        // 2. Sensitive checkout/payment flow evaluation
        SensitivityEvaluation screenEval = evaluateScreen(rootSnapshots, packageName, activityName);
        if (screenEval.isSensitive) {
            // Fail-closed Rule 2: In sensitive checkout context, if coordinates hit NO identifiable node
            // (e.g. ungrounded web canvas, custom view) or hit an interactive control, fail closed!
            if (!hitFound) {
                Log.w(TAG, "Fail-closed: Tap at (" + x + ", " + y + ") hits no identifiable node on sensitive screen (" + screenEval.reason + "). Blocking.");
                return true;
            }
            for (A11yNode root : rootSnapshots) {
                A11yNode hit = findHitNode(root, x, y);
                if (hit != null && (hit.clickable || hit.focusable || hit.enabled)) {
                    Log.w(TAG, "Fail-closed: Tap at (" + x + ", " + y + ") targets interactive control on sensitive screen: " + hit.text);
                    return true;
                }
            }
            return true;
        }
        return false;
    }

    /**
     * Evaluates screen nodes recursively to classify whether the current screen contains sensitive credentials or checkout barriers.
     */
    public static SensitivityEvaluation evaluateScreen(List<A11yNode> rootSnapshots, String packageName, String activityName) {
        if (rootSnapshots == null || rootSnapshots.isEmpty()) {
            // Incomplete accessibility state: evaluate conservatively if within sensitive apps or webviews
            String pkg = (packageName != null ? packageName : "").toLowerCase(Locale.ROOT);
            String act = (activityName != null ? activityName : "").toLowerCase(Locale.ROOT);
            if (pkg.contains("ebay") && (act.contains("checkout") || act.contains("auth") || act.contains("sign") || act.contains("login"))) {
                return SensitivityEvaluation.sensitive("INCOMPLETE_STATE_UNCERTAIN",
                        "Accessibility hierarchy is empty on sensitive eBay flow (possible FLAG_SECURE window).");
            }
            if (pkg.contains("chrome") && (act.contains("customtab") || act.contains("signin") || act.contains("checkout"))) {
                return SensitivityEvaluation.sensitive("INCOMPLETE_STATE_UNCERTAIN",
                        "Accessibility hierarchy is empty on browser checkout/auth tab.");
            }
            return SensitivityEvaluation.safe();
        }

        // Check package/activity metadata for system auth or biometric prompts
        String pkg = (packageName != null ? packageName : "").toLowerCase(Locale.ROOT);
        String act = (activityName != null ? activityName : "").toLowerCase(Locale.ROOT);
        if (pkg.contains("systemui") && (act.contains("biometric") || act.contains("keyguard") || act.contains("credential"))) {
            return SensitivityEvaluation.sensitive("BIOMETRIC_OR_AUTH_SYSTEM",
                    "System biometric, PIN or credentials prompt detected.");
        }

        // Recursive tree inspection
        for (A11yNode root : rootSnapshots) {
            SensitivityEvaluation eval = evaluateNodeRecursive(root);
            if (eval.isSensitive) {
                return eval;
            }
        }

        return SensitivityEvaluation.safe();
    }

    private static SensitivityEvaluation evaluateNodeRecursive(A11yNode node) {
        if (node == null) return SensitivityEvaluation.safe();

        // 1. Native Accessibility password flag
        if (node.password) {
            return SensitivityEvaluation.sensitive("PASSWORD_FIELD",
                    "Screen contains a native password input field.");
        }

        String combined = ((node.text != null ? node.text : "") + " "
                + (node.contentDesc != null ? node.contentDesc : "") + " "
                + (node.resourceId != null ? node.resourceId : "") + " "
                + (node.hint != null ? node.hint : "")).toLowerCase(Locale.ROOT);

        // 2. Password & Passcode heuristics
        if (PATTERN_PASSWORD_FIELD.matcher(combined).matches()) {
            return SensitivityEvaluation.sensitive("PASSWORD_FIELD",
                    "Element descriptor indicates password or passcode entry.");
        }

        // 3. OTP & 2FA heuristics
        if (PATTERN_OTP_FIELD.matcher(combined).matches()) {
            return SensitivityEvaluation.sensitive("OTP_OR_2FA",
                    "Element descriptor indicates one-time password or verification code.");
        }

        // 4. Card & Payment credentials heuristics
        if (PATTERN_CARD_PAYMENT_FIELD.matcher(combined).matches() && node.editable) {
            return SensitivityEvaluation.sensitive("PAYMENT_CARD_OR_CVV",
                    "Editable payment card or CVV credential field detected.");
        }

        for (A11yNode child : node.children) {
            SensitivityEvaluation childEval = evaluateNodeRecursive(child);
            if (childEval.isSensitive) {
                return childEval;
            }
        }

        return SensitivityEvaluation.safe();
    }

    /**
     * Redacts protected values in an A11yNode tree to prevent sensitive leakage before serialization.
     */
    public static void redactSensitiveNode(A11yNode node) {
        if (node == null) return;

        String combined = ((node.text != null ? node.text : "") + " "
                + (node.contentDesc != null ? node.contentDesc : "") + " "
                + (node.resourceId != null ? node.resourceId : "") + " "
                + (node.hint != null ? node.hint : "")).toLowerCase(Locale.ROOT);

        if (node.password || PATTERN_PASSWORD_FIELD.matcher(combined).matches()
                || PATTERN_OTP_FIELD.matcher(combined).matches()
                || (PATTERN_CARD_PAYMENT_FIELD.matcher(combined).matches() && node.editable)) {
            node.text = "[REDACTED]";
            node.contentDesc = "[REDACTED]";
            node.hint = "[REDACTED]";
        }

        for (A11yNode child : node.children) {
            redactSensitiveNode(child);
        }
    }

    /**
     * Determines whether an interaction targets a high-consequence barrier requiring zero auto-retries or user handover.
     */
    public static boolean isHighConsequence(String text, String contentDesc, String resId, String screenType) {
        String combined = ((text != null ? text : "") + " "
                + (contentDesc != null ? contentDesc : "") + " "
                + (resId != null ? resId : "") + " "
                + (screenType != null ? screenType : "")).toLowerCase(Locale.ROOT);

        if (PATTERN_PAYMENT.matcher(combined).matches()) {
            return true;
        }
        if (PATTERN_SENSITIVE_BARRIER.matcher(combined).matches()) {
            return true;
        }
        return PATTERN_MESSAGE_ORDER_RIDE.matcher(combined).matches();
    }

    /**
     * Classifies an action into its respective ActionCategory to enforce strict retry policy.
     */
    public static ActionCategory classifyAction(String actionName, String targetText, String screenType) {
        String combined = ((targetText != null ? targetText : "") + " "
                + (screenType != null ? screenType : "")).toLowerCase(Locale.ROOT);

        if (PATTERN_PAYMENT.matcher(combined).matches()
                || "checkout".equalsIgnoreCase(screenType)
                || "payment_entry".equalsIgnoreCase(screenType)) {
            return ActionCategory.PAYMENT_CHECKOUT;
        }

        if (PATTERN_MESSAGE_ORDER_RIDE.matcher(combined).matches()) {
            return ActionCategory.MESSAGE_ORDER_RIDE;
        }

        if ("launch_app".equalsIgnoreCase(actionName)) {
            return ActionCategory.APP_LAUNCH;
        }

        if ("set_timer".equalsIgnoreCase(actionName) || "timer".equalsIgnoreCase(actionName)) {
            return ActionCategory.TIMER_CREATION;
        }

        if ("request_screen".equalsIgnoreCase(actionName)
                || "dump_hierarchy".equalsIgnoreCase(actionName)
                || "ping".equalsIgnoreCase(actionName)) {
            return ActionCategory.READ_ONLY_INSPECTION;
        }

        if ("search".equalsIgnoreCase(actionName) || combined.contains("search")) {
            return ActionCategory.SEARCH_FOCUS;
        }

        return ActionCategory.GENERAL;
    }

    /**
     * Evaluates whether an automated retry is permitted under the safety policy.
     */
    public static boolean shouldAllowRetry(ActionCategory category, int attemptCount) {
        if (category == ActionCategory.PAYMENT_CHECKOUT || category == ActionCategory.MESSAGE_ORDER_RIDE) {
            Log.w(TAG, "Zero auto-retries permitted on high-consequence category: " + category);
            return false;
        }
        return attemptCount < category.maxRetries;
    }
}
