package com.artemismobius.app;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ActivityInfo;
import android.net.Uri;
import android.text.TextUtils;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class InstalledAppResolver {

    private InstalledAppResolver() {}

    // In-memory cache for launchable apps with TTL (60 seconds)
    private static volatile List<AppEntry> sCachedApps = null;
    private static volatile long sLastCacheTimeMs = 0;
    private static final long CACHE_TTL_MS = 60_000L;

    public static final class AppEntry {
        public final String label;
        public final String packageName;

        public AppEntry(String label, String packageName) {
            this.label = label;
            this.packageName = packageName;
        }

        @Override
        public String toString() {
            return label + " (" + packageName + ")";
        }
    }

    public enum MatchStatus {
        MATCH,
        NOT_FOUND,
        AMBIGUOUS
    }

    public static final class MatchResult {
        public final MatchStatus status;
        public final AppEntry app;
        public final List<AppEntry> candidates;

        public MatchResult(
                MatchStatus status,
                AppEntry app,
                List<AppEntry> candidates) {
            this.status = status;
            this.app = app;
            this.candidates = candidates;
        }
    }

    public interface AppLaunchCallback {
        void onLaunched(AppEntry app);
        void onAmbiguous(List<AppEntry> candidates);
        void onNotFound(String requestedName);
        void onError(String message);
    }

    /**
     * Invalidate in-memory cache so subsequent lookups re-query PackageManager.
     */
    public static void invalidateCache() {
        synchronized (InstalledAppResolver.class) {
            sCachedApps = null;
            sLastCacheTimeMs = 0;
        }
    }

    /**
     * Discover apps with a launcher activity with automatic TTL memory caching.
     */
    public static List<AppEntry> getLaunchableApps(Context context) {
        return getLaunchableApps(context, false);
    }

    /**
     * Discover apps with a launcher activity with optional forced cache refresh.
     */
    public static List<AppEntry> getLaunchableApps(Context context, boolean forceRefresh) {
        long now = System.currentTimeMillis();
        List<AppEntry> cached = sCachedApps;
        if (!forceRefresh && cached != null && (now - sLastCacheTimeMs) < CACHE_TTL_MS) {
            return cached;
        }

        PackageManager pm = context.getPackageManager();
        Intent intent = new Intent(Intent.ACTION_MAIN);
        intent.addCategory(Intent.CATEGORY_LAUNCHER);

        List<ResolveInfo> resolved = pm.queryIntentActivities(intent, 0);
        Map<String, AppEntry> unique = new HashMap<>();

        if (resolved != null) {
            for (ResolveInfo info : resolved) {
                ActivityInfo activity = info.activityInfo;
                if (activity == null) continue;

                String packageName = activity.packageName;
                CharSequence appLabel = info.loadLabel(pm);
                String label = appLabel == null ? packageName : appLabel.toString();

                if (!unique.containsKey(packageName)) {
                    unique.put(packageName, new AppEntry(label, packageName));
                }
            }
        }

        List<AppEntry> apps = new ArrayList<>(unique.values());
        apps.sort(Comparator.comparing(a -> a.label.toLowerCase(Locale.ROOT)));

        synchronized (InstalledAppResolver.class) {
            sCachedApps = apps;
            sLastCacheTimeMs = now;
        }

        return apps;
    }

    private static final String[] KNOWN_THEME_PACKAGES = {
        "com.transsion.magickey",
        "com.cyin.himan.magic",
        "com.transsion.theme",
        "com.transsion.themestore",
        "com.android.thememanager",
        "com.samsung.android.themestore",
        "com.heytap.themestore",
        "com.bbk.theme"
    };

    private static final String[] KNOWN_INDRIVE_PACKAGES = {
        "sinet.startup.inDriver",
        "sinet.bm.traffic"
    };

    public static boolean isSubwordCollision(String qRaw, String lRaw) {
        String qNorm = normalize(qRaw);
        String lNorm = normalize(lRaw);

        if (qNorm.isEmpty() || lNorm.isEmpty() || qNorm.equals(lNorm)) {
            return false;
        }

        // Stem tolerance
        if (qNorm.replaceAll("s$", "").equals(lNorm.replaceAll("s$", ""))) {
            return false;
        }

        String[] qTokens = qRaw.trim().toLowerCase(Locale.ROOT).split("[\\s_\\-\\.]+");
        String[] lTokens = lRaw.trim().toLowerCase(Locale.ROOT).split("[\\s_\\-\\.]+");

        if (qTokens.length <= 1 && lTokens.length <= 1) {
            if ((lNorm.contains(qNorm) && qNorm.length() < lNorm.length())
                    || (qNorm.contains(lNorm) && lNorm.length() < qNorm.length())) {
                return true;
            }
        }
        return false;
    }

    public static boolean isInvalidAppCollision(String query, String packageName, String label) {
        if (query == null) return false;
        String qNorm = normalize(query);
        String lNorm = normalize(label != null ? label : "");
        String pNorm = packageName != null ? packageName.toLowerCase(Locale.ROOT) : "";

        // 1. inDrive / inDriver / OneDrive vs Google Drive
        if (qNorm.equals("indrive") || qNorm.equals("indriver") || qNorm.equals("onedrive")) {
            if (pNorm.contains("com.google.android.apps.docs") || lNorm.equals("drive") || pNorm.equals("drive")) {
                return true;
            }
            if (qNorm.equals("indrive") || qNorm.equals("indriver")) {
                boolean isSinet = false;
                for (String kp : KNOWN_INDRIVE_PACKAGES) {
                    if (pNorm.equals(kp)) {
                        isSinet = true;
                        break;
                    }
                }
                boolean isIndrivePkg = isSinet || pNorm.contains("indrive") || pNorm.contains("indriver");
                boolean isIndriveLbl = lNorm.contains("indrive") || lNorm.contains("indriver");
                if (!pNorm.isEmpty() && !isIndrivePkg && !isIndriveLbl) {
                    return true;
                }
            }
        }

        // 2. Google Drive vs inDrive / OneDrive
        if (qNorm.equals("drive") || qNorm.equals("googledrive")) {
            for (String kp : KNOWN_INDRIVE_PACKAGES) {
                if (pNorm.equals(kp)) return true;
            }
            if (pNorm.contains("skydrive") || pNorm.contains("indrive") || pNorm.contains("indriver")) {
                return true;
            }
        }

        // 3. WhatsApp vs App / Palm Store
        if (qNorm.equals("whatsapp") && (lNorm.equals("app") || lNorm.equals("apps") || pNorm.contains("palmsore"))) {
            return true;
        }

        // 4. Facebook vs Book / Books
        if (qNorm.equals("facebook") && (lNorm.equals("book") || lNorm.equals("books") || pNorm.contains("books"))) {
            return true;
        }

        // 5. Snapchat vs Chat
        if (qNorm.equals("snapchat") && (lNorm.equals("chat") || lNorm.equals("chats"))) {
            return true;
        }

        // 6. Subword collision
        if (label != null && isSubwordCollision(query, label)) {
            return true;
        }

        return false;
    }

    /**
     * Strict word-token partial matching:
     * e.g. "Google Chrome" matches "Chrome" or "Google".
     * e.g. "Hi Theme" matches "Theme".
     * BUT embedded subwords (e.g. "inDrive" vs "Drive", "OneDrive" vs "Drive",
     * "WhatsApp" vs "App") are STRICTLY REJECTED to prevent hallucination.
     */
    private static boolean isConfidentPartialMatch(String query, AppEntry app, String rawRequestedName) {
        if (query == null || query.length() < 3) {
            return false;
        }
        String labelNorm = normalize(app.label);
        if (labelNorm.length() < 3) {
            return false;
        }

        // Subword and collision guard
        if (isInvalidAppCollision(rawRequestedName != null ? rawRequestedName : query, app.packageName, app.label)) {
            return false;
        }

        // 1. Exact normalized match
        if (labelNorm.equals(query)) {
            return true;
        }

        // 2. Singular/plural stem match (e.g. "theme" vs "themes")
        String cleanQuery = query.replaceAll("s$", "");
        String cleanLabel = labelNorm.replaceAll("s$", "");
        if (cleanLabel.length() >= 4 && cleanQuery.equals(cleanLabel)) {
            return true;
        }

        // 3. Token boundary matching:
        // Extract space/delimiter-separated words from the original raw strings
        String rawQuery = rawRequestedName != null ? rawRequestedName.trim().toLowerCase(Locale.ROOT) : query;
        String rawLabel = app.label != null ? app.label.trim().toLowerCase(Locale.ROOT) : "";

        String[] qTokens = rawQuery.split("[\\s_\\-\\.]+");
        String[] lTokens = rawLabel.split("[\\s_\\-\\.]+");

        // If query has multiple words (e.g. "google drive", "google chrome"):
        // check if label is one of the distinct words in query
        if (qTokens.length > 1) {
            for (String qt : qTokens) {
                String normQt = normalize(qt);
                if (normQt.length() >= 4 && normQt.equals(labelNorm)) {
                    return true;
                }
            }
        }

        // If label has multiple words (e.g. "Google Chrome", "Hi Theme", "Samsung Themes"):
        // check if query is one of the distinct words in label
        if (lTokens.length > 1) {
            for (String lt : lTokens) {
                String normLt = normalize(lt);
                if (normLt.length() >= 4 && normLt.equals(query)) {
                    return true;
                }
            }
        }

        return false;
    }

    /**
     * Category / Semantic intent mapping:
     * Resolves queries like "banking app", "ride app", "food app" against
     * actual installed packages on this device.
     */
    private static MatchResult resolveCategoryQuery(List<AppEntry> apps, String query) {
        String[] bankingKeywords = {"jazzcash", "easypaisa", "sadapay", "nayapay", "bank", "hbl", "meezan", "ubl", "alfalah", "mcb", "wallet"};
        String[] rideKeywords = {"indrive", "careem", "uber", "bykea", "yango", "ride", "cab", "taxi"};
        String[] foodKeywords = {"foodpanda", "kfc", "mcdonald", "cheetay", "pizza", "burger"};
        String[] browserKeywords = {"chrome", "brave", "firefox", "edge", "opera", "browser"};
        String[] mapKeywords = {"maps", "google maps", "waze", "gps", "navigation", "location", "rasta", "sygic"};

        String[] targetKeywords = null;
        if (query.contains("bank") || query.contains("paisa") || query.contains("wallet") || query.contains("khata")) {
            targetKeywords = bankingKeywords;
        } else if (query.contains("ride") || query.contains("cab") || query.contains("gaari") || query.contains("bike")) {
            targetKeywords = rideKeywords;
        } else if (query.contains("food") || query.contains("khana")) {
            targetKeywords = foodKeywords;
        } else if (query.contains("browser") || query.contains("internet")) {
            targetKeywords = browserKeywords;
        } else if (query.contains("map") || query.contains("gps") || query.contains("navig") || query.contains("location") || query.contains("rasta")) {
            targetKeywords = mapKeywords;
        }

        if (targetKeywords == null) {
            return null;
        }

        List<AppEntry> categoryMatches = new ArrayList<>();
        for (AppEntry app : apps) {
            String label = normalize(app.label);
            String pkg = normalize(app.packageName);
            for (String kw : targetKeywords) {
                if (label.contains(kw) || pkg.contains(kw)) {
                    categoryMatches.add(app);
                    break;
                }
            }
        }

        if (categoryMatches.size() == 1) {
            return new MatchResult(MatchStatus.MATCH, categoryMatches.get(0), categoryMatches);
        }
        if (categoryMatches.size() > 1) {
            return new MatchResult(MatchStatus.AMBIGUOUS, null, categoryMatches);
        }
        return new MatchResult(MatchStatus.NOT_FOUND, null, Collections.emptyList());
    }

    /**
     * Resolve requested app name against installed launchable apps.
     * Enforces Priority: Exact Label -> Exact Package -> Known OEM Packages -> Conservative Alias -> Confident Partial -> Category.
     */
    public static MatchResult resolve(Context context, String requestedName) {
        String query = normalize(requestedName);

        if (query.isEmpty()) {
            return new MatchResult(
                    MatchStatus.NOT_FOUND, null,
                    Collections.emptyList());
        }

        List<AppEntry> allApps = getLaunchableApps(context);
        List<AppEntry> apps = new ArrayList<>();
        for (AppEntry app : allApps) {
            if (!isInvalidAppCollision(requestedName, app.packageName, app.label)) {
                apps.add(app);
            }
        }

        // 1. Exact label or package-name match (Primary source of truth, with singular/plural tolerance)
        List<AppEntry> exact = new ArrayList<>();
        for (AppEntry app : apps) {
            String normLabel = normalize(app.label);
            String normPkg = normalize(app.packageName);
            if (normLabel.equals(query) || normPkg.equals(query)
                    || (normLabel + "s").equals(query) || normLabel.equals(query + "s")) {
                exact.add(app);
            }
        }

        if (exact.size() == 1) {
            return new MatchResult(MatchStatus.MATCH, exact.get(0), exact);
        }
        if (exact.size() > 1) {
            return new MatchResult(MatchStatus.AMBIGUOUS, null, exact);
        }

        // 2. Known conservative aliases
        String alias = resolveAlias(query);
        if (!alias.equals(query)) {
            List<AppEntry> aliasMatches = new ArrayList<>();
            for (AppEntry app : apps) {
                String normLabel = normalize(app.label);
                String normPkg = normalize(app.packageName);
                if (normLabel.equals(alias) || normPkg.equals(alias)
                        || (normLabel + "s").equals(alias) || normLabel.equals(alias + "s")) {
                    aliasMatches.add(app);
                }
            }

            if (aliasMatches.size() == 1) {
                return new MatchResult(MatchStatus.MATCH, aliasMatches.get(0), aliasMatches);
            }
            if (aliasMatches.size() > 1) {
                return new MatchResult(MatchStatus.AMBIGUOUS, null, aliasMatches);
            }
        }

        // 3. Known OEM Theme apps (e.g. Transsion Hi Theme / Xiaomi / Samsung Theme Store)
        if (query.equals("theme") || alias.equals("theme") || query.contains("theme")) {
            for (AppEntry app : apps) {
                String pkg = app.packageName.toLowerCase(Locale.ROOT);
                for (String known : KNOWN_THEME_PACKAGES) {
                    if (pkg.equals(known)) {
                        return new MatchResult(MatchStatus.MATCH, app, Collections.singletonList(app));
                    }
                }
            }
        }

        // 4. Known inDrive / inDriver packages
        if (query.equals("indrive") || query.equals("indriver") || alias.equals("indrive")) {
            for (AppEntry app : apps) {
                String pkg = app.packageName.toLowerCase(Locale.ROOT);
                for (String known : KNOWN_INDRIVE_PACKAGES) {
                    if (pkg.equals(known)) {
                        return new MatchResult(MatchStatus.MATCH, app, Collections.singletonList(app));
                    }
                }
            }
            // inDrive was explicitly requested and not found in installed apps.
            // Strictly return NOT_FOUND so it never hallucinates onto another app (like Drive)!
            return new MatchResult(MatchStatus.NOT_FOUND, null, Collections.emptyList());
        }

        // 5. Category / Semantic intent matching (e.g. "banking app", "ride app")
        MatchResult catResult = resolveCategoryQuery(apps, query);
        if (catResult != null && catResult.status != MatchStatus.NOT_FOUND) {
            return catResult;
        }

        // 6. Confident Partial Matching (never auto-launched unless exactly one confident match)
        List<AppEntry> partial = new ArrayList<>();
        for (AppEntry app : apps) {
            if (isConfidentPartialMatch(query, app, requestedName)) {
                partial.add(app);
            }
        }

        if (partial.size() == 1) {
            return new MatchResult(MatchStatus.MATCH, partial.get(0), partial);
        }
        if (partial.size() > 1) {
            return new MatchResult(MatchStatus.AMBIGUOUS, null, partial);
        }

        return new MatchResult(
                MatchStatus.NOT_FOUND, null,
                Collections.emptyList());
    }

    /**
     * Launch an AppEntry safely with Intent flags.
     */
    public static boolean launch(Context context, AppEntry app) {
        if (app == null) return false;

        PackageManager pm = context.getPackageManager();
        Intent launchIntent = pm.getLaunchIntentForPackage(app.packageName);

        if (launchIntent == null) return false;

        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);

        try {
            context.startActivity(launchIntent);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * Standard integration entrypoint for explicit app opening requests.
     */
    public static void handleOpenAppRequest(
            Context context,
            String extractedAppName,
            AppLaunchCallback callback) {

        MatchResult result = resolve(context, extractedAppName);

        switch (result.status) {
            case MATCH:
                boolean launched = launch(context, result.app);
                if (launched) {
                    if (callback != null) callback.onLaunched(result.app);
                } else {
                    if (callback != null) callback.onError("App was found, but could not be launched.");
                }
                break;

            case AMBIGUOUS:
                if (callback != null) callback.onAmbiguous(result.candidates);
                break;

            case NOT_FOUND:
            default:
                // An explicit app-opening request must not silently fall back
                // to a generic web search. Direct to Play Store.
                openPlayStoreSearch(context, extractedAppName);
                if (callback != null) callback.onNotFound(extractedAppName);
                break;
        }
    }

    public static void openPlayStoreSearch(Context context, String appName) {
        String query = Uri.encode(appName);
        Intent market = new Intent(
                Intent.ACTION_VIEW,
                Uri.parse("market://search?q=" + query));

        market.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        try {
            if (market.resolveActivity(context.getPackageManager()) != null) {
                context.startActivity(market);
                return;
            }
        } catch (Exception ignored) {}

        Intent web = new Intent(
                Intent.ACTION_VIEW,
                Uri.parse("https://play.google.com/store/search?q=" + query + "&c=apps"));

        web.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        try {
            context.startActivity(web);
        } catch (Exception ignored) {}
    }

    private static String resolveAlias(String query) {
        switch (query) {
            case "hitheme":
            case "hi theme":
            case "hithemes":
            case "transsiontheme":
            case "themes":
                return "theme";
            case "indrive":
            case "in drive":
            case "indriver":
            case "in driver":
                return "indrive";
            case "fb":
            case "face book":
                return "facebook";
            case "insta":
                return "instagram";
            case "yt":
                return "youtube";
            case "wa":
                return "whatsapp";
            case "rd":
            case "rd client":
            case "rdclient":
                return "remotedesktop";
            case "speed":
            case "speed test":
                return "speedtest";
            case "calc":
                return "calculator";
            case "cam":
                return "camera";
            case "map":
            case "gmaps":
                return "maps";
            case "nav":
            case "navi":
                return "navigation";
            case "play":
            case "playstore":
                return "googleplaystore";
            default:
                return query;
        }
    }

    private static String normalize(String value) {
        if (TextUtils.isEmpty(value)) return "";

        String normalized = Normalizer.normalize(
                value.trim().toLowerCase(Locale.ROOT),
                Normalizer.Form.NFD);

        return normalized
                .replaceAll("\\p{M}", "")
                .replaceAll("[^\\p{L}\\p{N}]", "");
    }
}
