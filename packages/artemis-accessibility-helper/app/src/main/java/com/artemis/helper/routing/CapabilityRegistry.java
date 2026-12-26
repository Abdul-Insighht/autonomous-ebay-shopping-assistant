package com.artemis.helper.routing;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Log;

import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Registry of device capabilities and installed applications for local fast-path execution.
 */
public class CapabilityRegistry {

    private static final String TAG = "CapabilityRegistry";
    private static volatile CapabilityRegistry instance;

    // Static mapping of common voice aliases to canonical package names
    private final Map<String, String[]> commonAliases = new HashMap<>();

    private CapabilityRegistry() {
        initAliases();
    }

    public static CapabilityRegistry getInstance() {
        if (instance == null) {
            synchronized (CapabilityRegistry.class) {
                if (instance == null) {
                    instance = new CapabilityRegistry();
                }
            }
        }
        return instance;
    }

    private void initAliases() {
        commonAliases.put("youtube", new String[]{"com.google.android.youtube"});
        commonAliases.put("chrome", new String[]{"com.android.chrome"});
        commonAliases.put("browser", new String[]{"com.android.chrome", "org.mozilla.firefox", "com.opera.browser"});
        commonAliases.put("settings", new String[]{"com.android.settings"});
        commonAliases.put("camera", new String[]{"com.google.android.GoogleCamera", "com.android.camera", "com.sec.android.app.camera"});
        commonAliases.put("calculator", new String[]{"com.google.android.calculator", "com.android.calculator2", "com.sec.android.app.popupcalculator"});
        commonAliases.put("clock", new String[]{"com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage"});
        commonAliases.put("maps", new String[]{"com.google.android.apps.maps"});
        commonAliases.put("whatsapp", new String[]{"com.whatsapp"});
        commonAliases.put("daraz", new String[]{"pk.daraz.android", "com.daraz.android"});
        commonAliases.put("foodpanda", new String[]{"com.global.foodpanda.android"});
        commonAliases.put("spotify", new String[]{"com.spotify.music"});
        commonAliases.put("gmail", new String[]{"com.google.android.gm"});
        commonAliases.put("play store", new String[]{"com.android.vending"});
        commonAliases.put("gallery", new String[]{"com.google.android.apps.photos", "com.android.gallery3d", "com.sec.android.gallery3d"});
        commonAliases.put("photos", new String[]{"com.google.android.apps.photos"});
        commonAliases.put("contacts", new String[]{"com.google.android.contacts", "com.android.contacts"});
        commonAliases.put("dialer", new String[]{"com.google.android.dialer", "com.android.dialer"});
        commonAliases.put("phone", new String[]{"com.google.android.dialer", "com.android.dialer"});
        commonAliases.put("messages", new String[]{"com.google.android.apps.messaging", "com.android.mms"});
    }

    /**
     * Finds a launch Intent for the requested app name (by alias or user-visible app label).
     */
    public Intent findLaunchIntent(Context context, String queryName) {
        if (context == null || queryName == null) return null;
        String cleanQuery = queryName.trim().toLowerCase(Locale.ROOT);
        PackageManager pm = context.getPackageManager();

        // 1. Check known aliases first
        if (commonAliases.containsKey(cleanQuery)) {
            String[] candidatePackages = commonAliases.get(cleanQuery);
            if (candidatePackages != null) {
                for (String pkg : candidatePackages) {
                    Intent intent = pm.getLaunchIntentForPackage(pkg);
                    if (intent != null) {
                        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        return intent;
                    }
                }
            }
        }

        // Special system intents
        if ("camera".equals(cleanQuery)) {
            Intent cameraIntent = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            if (cameraIntent.resolveActivity(pm) != null) {
                cameraIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                return cameraIntent;
            }
        } else if ("settings".equals(cleanQuery)) {
            Intent settingsIntent = new Intent(Settings.ACTION_SETTINGS);
            settingsIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            return settingsIntent;
        }

        // 2. Dynamic lookup through all installed launcher activities
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null);
        mainIntent.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> activities = pm.queryIntentActivities(mainIntent, 0);

        // Exact match
        for (ResolveInfo ri : activities) {
            String label = ri.loadLabel(pm).toString().toLowerCase(Locale.ROOT);
            if (label.equals(cleanQuery)) {
                Intent intent = pm.getLaunchIntentForPackage(ri.activityInfo.packageName);
                if (intent != null) {
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    return intent;
                }
            }
        }

        // Prefix/Contains match
        for (ResolveInfo ri : activities) {
            String label = ri.loadLabel(pm).toString().toLowerCase(Locale.ROOT);
            if (label.contains(cleanQuery) || cleanQuery.contains(label)) {
                Intent intent = pm.getLaunchIntentForPackage(ri.activityInfo.packageName);
                if (intent != null) {
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    return intent;
                }
            }
        }

        Log.d(TAG, "No launch intent found for: " + queryName);
        return null;
    }

    /**
     * Checks if a specific package is installed on the device.
     */
    public boolean isPackageInstalled(Context context, String packageName) {
        if (context == null || packageName == null) return false;
        try {
            context.getPackageManager().getPackageInfo(packageName, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }
}
