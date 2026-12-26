package com.artemismobius.app;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class ArtemisIntentClassifier {

    public enum IntentType {
        OPEN_APP,
        NATIVE_SERVICE_TASK,
        WEBSITE_TASK,
        GENERAL_WEB_SEARCH,
        UNKNOWN
    }

    public enum ServiceMode {
        NATIVE_FIRST,
        WEBSITE_FIRST,
        USER_CHOICE
    }

    public static final class Decision {
        public final IntentType type;
        public final String serviceName;
        public final String requestedAction;
        public final String reason;

        public Decision(IntentType type, String serviceName, String requestedAction, String reason) {
            this.type = type;
            this.serviceName = serviceName;
            this.requestedAction = requestedAction;
            this.reason = reason;
        }

        public Decision(IntentType type, String serviceName, String reason) {
            this(type, serviceName, "", reason);
        }

        @Override
        public String toString() {
            return "Decision{" +
                    "type=" + type +
                    ", serviceName='" + serviceName + '\'' +
                    ", requestedAction='" + requestedAction + '\'' +
                    ", reason='" + reason + '\'' +
                    '}';
        }
    }

    private ArtemisIntentClassifier() {}

    public static ServiceMode getServiceMode(String service) {
        if (service == null) return ServiceMode.USER_CHOICE;

        switch (service.toLowerCase(Locale.ROOT).trim()) {
            case "indrive":
            case "indriver":
            case "careem":
            case "uber":
            case "bykea":
            case "yango":
            case "jazzcash":
            case "easypaisa":
            case "sadapay":
            case "nayapay":
            case "moblink":
            case "mobilink":
            case "jazz":
            case "telenor":
            case "zong":
            case "ufone":
                return ServiceMode.NATIVE_FIRST;

            case "daraz":
            case "amazon":
            case "edenrobe":
            case "booking":
            case "booking.com":
            case "priceoye":
            case "pakwheels":
            case "wikipedia":
            case "nike":
                return ServiceMode.WEBSITE_FIRST;

            default:
                return ServiceMode.USER_CHOICE;
        }
    }

    /**
     * Parse query into intent type, target app name, and requested action/task.
     * Flow: User query -> intent extraction -> target app identification -> action separation.
     */
    public static Decision classify(String command) {
        String text = normalize(command);

        if (text.isEmpty()) {
            return new Decision(IntentType.UNKNOWN, "", "Empty command");
        }

        // Priority 0: Explicit web search requests
        if (containsAny(text,
                "google search", "search the web",
                "search online", "search chrome", "search google", "web search")) {

            return new Decision(
                    IntentType.GENERAL_WEB_SEARCH,
                    "",
                    text,
                    "Explicit web-search request");
        }

        // Pattern A: "App in/on Action" (e.g. "YouTube on cricket highlights")
        Pattern appScopedPattern = Pattern.compile(
                "^(?:please\\s+|can you\\s+)?([a-zA-Z0-9\\s]+?)\\s+(?:in|on|using)\\s+(.+?)(?:\\s+(?:open|play|search))?$",
                Pattern.CASE_INSENSITIVE
        );
        Matcher scopedMatcher = appScopedPattern.matcher(text);
        if (scopedMatcher.matches()) {
            String candidateApp = scopedMatcher.group(1).trim();
            String action = scopedMatcher.group(2).trim();
            if (!candidateApp.isEmpty() && !action.isEmpty() && candidateApp.split("\\s+").length <= 3) {
                ServiceMode mode = getServiceMode(candidateApp);
                IntentType targetType = (mode == ServiceMode.WEBSITE_FIRST) ? IntentType.WEBSITE_TASK : IntentType.OPEN_APP;
                return new Decision(targetType, candidateApp, action, "App-scoped task request");
            }
        }

        // Priority 1: Explicit app-opening commands (e.g. "open WhatsApp", "launch YouTube")
        if (containsAny(text,
                "open ", "launch ", "start ", "run ")) {

            String target = extractTarget(text);
            return new Decision(
                    IntentType.OPEN_APP,
                    target,
                    "",
                    "Explicit app-opening request");
        }

        // Priority 2: Native-app-first service workflows (Ride-hailing, live GPS, wallets, money transfers)
        if (containsAny(text,
                "book a ride", "ride book", "car book", "cab book", "bike book",
                "request a ride", "call a cab", "order ride",
                "send money", "money transfer", "transfer cash",
                "transfer money", "balance check", "check balance")) {

            String service = findService(text);

            if (!service.isEmpty()) {
                return new Decision(
                        IntentType.NATIVE_SERVICE_TASK,
                        service,
                        text,
                        "Potential native service workflow");
            }
        }

        // Priority 3: Website-first tasks (online shopping, web search on store, official portals)
        if (containsAny(text,
                "website", "official site", "online shopping",
                "products search", "search products",
                "hotel booking website", "portal", "web page")) {

            String service = findService(text);

            return new Decision(
                    IntentType.WEBSITE_TASK,
                    service,
                    text,
                    "Website-oriented request");
        }

        // Priority 4: Explicit web search requests
        if (containsAny(text,
                "google search", "search the web",
                "search online", "search chrome", "search google")) {

            return new Decision(
                    IntentType.GENERAL_WEB_SEARCH,
                    "",
                    text,
                    "Explicit web-search request");
        }

        // Priority 5: Fallback based on known service mention
        String fallbackService = findService(text);
        if (!fallbackService.isEmpty()) {
            ServiceMode mode = getServiceMode(fallbackService);
            if (mode == ServiceMode.NATIVE_FIRST) {
                return new Decision(
                        IntentType.NATIVE_SERVICE_TASK,
                        fallbackService,
                        text,
                        "Implicit native service workflow based on service registry");
            } else if (mode == ServiceMode.WEBSITE_FIRST) {
                return new Decision(
                        IntentType.WEBSITE_TASK,
                        fallbackService,
                        text,
                        "Implicit website workflow based on service registry");
            }
        }

        return new Decision(
                IntentType.UNKNOWN,
                "",
                text,
                "Needs semantic classification or clarification");
    }

    private static String findService(String text) {
        String[] knownServices = {
                "indrive", "careem", "uber", "bykea", "yango",
                "jazzcash", "easypaisa", "sadapay", "nayapay",
                "moblink", "mobilink", "jazz", "telenor", "zong", "ufone",
                "daraz", "amazon", "priceoye", "pakwheels",
                "edenrobe", "booking", "booking.com", "nike", "foodpanda"
        };

        for (String service : knownServices) {
            if (text.contains(service)) return service;
        }

        return "";
    }

    private static String extractTarget(String text) {
        String result = text;

        String[] phrases = {
                "please ", "can you ", "open ", "launch ", "start ", "run ",
                "app "
        };

        for (String phrase : phrases) {
            result = result.replace(phrase, " ");
        }

        return result.trim();
    }

    private static boolean containsAny(
            String text, String... phrases) {
        for (String phrase : phrases) {
            if (text.contains(phrase)) return true;
        }
        return false;
    }

    private static String normalize(String text) {
        if (text == null) return "";
        return text.toLowerCase(Locale.ROOT).trim();
    }
}
