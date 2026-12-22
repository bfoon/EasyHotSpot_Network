package gm.easysolutions.ehs_sos_guard;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.net.DhcpInfo;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;

import androidx.annotation.NonNull;

import java.util.HashMap;
import java.util.Map;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/**
 * Channel "gm.easysolutions/ehs_sos_guard" (lib/ehs_sos_guard.dart):
 *
 *   start {base, token, area, ua}   background alerts on (the service; again after a restart)
 *   stop                            background alerts off
 *   status                          {running, on, state, last, notifications, battery, fullScreen}
 *   ring {id, level}                the app saw a new alert first: rings once (false: already rung)
 *   siren {on, seconds}             the siren on / off (also "Test the siren")
 *   opened                          the alert a notification was tapped for (once), or null
 *   cancel {id}                     takes an alert's notification away
 *   askBattery / fullScreenSettings Android's own pages for "run in the background" and "full screen alerts"
 *   gateway                         the Wi-Fi's gateway address (the box, most of the time)
 *   wifi                            talk to the box over the Wi-Fi, also when Android sends the internet over mobile
 *                                   data (SosNet) — true: on the Wi-Fi now
 *   hints                           what the Wi-Fi says: {ip, gateway, dhcp, dns [..], portal} (where the box may be)
 *   dial {number}                   the phone's dialler with the number (no permission needed)
 *   view {url}                      a geo: link in the phone's map app (false: no map app)
 */
public class SosGuardPlugin implements FlutterPlugin, MethodChannel.MethodCallHandler, ActivityAware,
        PluginRegistry.NewIntentListener {
    private static final String TAG = "EhsSosGuard";
    private MethodChannel channel;
    private Context context;
    private Activity activity;
    private ActivityPluginBinding binding;

    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding b) {
        context = b.getApplicationContext();
        channel = new MethodChannel(b.getBinaryMessenger(), "gm.easysolutions/ehs_sos_guard");
        channel.setMethodCallHandler(this);
        SosNotify.channels(context);
        SosNet.follow(context);                             // before the app's first request for the box
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding b) {
        if (channel != null) channel.setMethodCallHandler(null);
        channel = null;
    }

    @Override
    public void onAttachedToActivity(@NonNull ActivityPluginBinding b) {
        binding = b;
        activity = b.getActivity();
        b.addOnNewIntentListener(this);
        remember(activity.getIntent());
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() {
        onDetachedFromActivity();
    }

    @Override
    public void onReattachedToActivityForConfigChanges(@NonNull ActivityPluginBinding b) {
        onAttachedToActivity(b);
    }

    @Override
    public void onDetachedFromActivity() {
        if (binding != null) binding.removeOnNewIntentListener(this);
        binding = null;
        activity = null;
    }

    @Override
    public boolean onNewIntent(@NonNull Intent intent) {
        remember(intent);
        return false;
    }

    /** A notification was tapped: the app opens on that alert (it asks with "opened"). */
    private void remember(Intent i) {
        if (i == null || context == null) return;
        String id = i.getStringExtra(SosNotify.EXTRA_ALERT);
        if (id == null || id.isEmpty()) return;
        Store.prefs(context).edit().putString("opened", id).apply();
        i.removeExtra(SosNotify.EXTRA_ALERT);
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        try {
            switch (call.method) {
                case "start":
                    Store.prefs(context).edit()
                            .putString("base", str(call.argument("base")))
                            .putString("token", str(call.argument("token")))
                            .putString("area", str(call.argument("area")))
                            .putString("ua", str(call.argument("ua")))
                            .putBoolean("on", true)
                            .apply();
                    SosGuardService.start(context);
                    result.success(true);
                    break;
                case "stop":
                    Store.prefs(context).edit().putBoolean("on", false).apply();
                    SosGuardService.stop(context);
                    result.success(true);
                    break;
                case "status":
                    result.success(status());
                    break;
                case "ring": {
                    String id = str(call.argument("id"));
                    String level = str(call.argument("level"));
                    boolean first = !id.isEmpty() && Store.first(context, "a:" + id);
                    if (first) SosSiren.play(context, "drill".equals(level) ? 8 : 90, !"drill".equals(level));
                    result.success(first);
                    break;
                }
                case "siren":
                    if (Boolean.TRUE.equals(call.argument("on"))) {
                        Object s = call.argument("seconds");
                        SosSiren.play(context, s instanceof Number ? ((Number) s).intValue() : 60, true);
                    } else {
                        SosSiren.stop();
                    }
                    result.success(true);
                    break;
                case "opened": {
                    String id = Store.prefs(context).getString("opened", null);
                    if (id != null) Store.prefs(context).edit().remove("opened").apply();
                    result.success(id);
                    break;
                }
                case "cancel":
                    SosNotify.cancel(context, str(call.argument("id")));
                    result.success(true);
                    break;
                case "askBattery":
                    askBattery();
                    result.success(true);
                    break;
                case "fullScreenSettings":
                    open(Build.VERSION.SDK_INT >= 34 ? Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT
                            : Settings.ACTION_APP_NOTIFICATION_SETTINGS, true);
                    result.success(true);
                    break;
                case "gateway":
                    result.success(gateway());
                    break;
                case "wifi":
                    result.success(SosNet.follow(context));
                    break;
                case "hints":
                    result.success(hints());
                    break;
                case "view": {                              // a geo: link → the phone's map app
                    String url = str(call.argument("url"));
                    if (!url.startsWith("geo:")) {
                        result.success(false);
                        break;
                    }
                    Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    try {
                        context.startActivity(i);
                        result.success(true);
                    } catch (Throwable t) {                 // no map app on the phone
                        result.success(false);
                    }
                    break;
                }
                case "dial": {
                    Intent i = new Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(str(call.argument("number")))));
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    context.startActivity(i);
                    result.success(true);
                    break;
                }
                default:
                    result.notImplemented();
            }
        } catch (Throwable t) {
            Log.w(TAG, call.method, t);
            result.error("sos", String.valueOf(t.getMessage()), null);
        }
    }

    private Map<String, Object> status() {
        Map<String, Object> m = new HashMap<>();
        m.put("running", SosGuardService.running);
        m.put("on", Store.on(context));
        m.put("state", Store.prefs(context).getString("state", "off"));
        m.put("last", Store.prefs(context).getLong("last", 0));
        NotificationManager nm = SosNotify.nm(context);
        m.put("notifications", nm == null || nm.areNotificationsEnabled());
        PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        m.put("battery", pm == null || pm.isIgnoringBatteryOptimizations(context.getPackageName()));
        m.put("fullScreen", Build.VERSION.SDK_INT < 34 || nm == null || nm.canUseFullScreenIntent());
        m.put("siren", SosSiren.playing());
        return m;
    }

    private void askBattery() {
        PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        if (pm != null && pm.isIgnoringBatteryOptimizations(context.getPackageName())) return;
        try {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + context.getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(i);
        } catch (Throwable t) {                             // some phones hide that page: the list instead
            open(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS, false);
        }
    }

    private void open(String action, boolean withPackage) {
        Intent i = new Intent(action);
        if (withPackage) {
            if (Settings.ACTION_APP_NOTIFICATION_SETTINGS.equals(action)) {
                i.putExtra(Settings.EXTRA_APP_PACKAGE, context.getPackageName());
            } else {
                i.setData(Uri.parse("package:" + context.getPackageName()));
            }
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            context.startActivity(i);
        } catch (Throwable t) {
            Intent s = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + context.getPackageName()));
            s.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(s);
        }
    }

    /** SosNet.hints, with what WifiManager says on Android before 11 (the DHCP server, DNS). */
    @SuppressWarnings("deprecation")
    private Map<String, Object> hints() {
        Map<String, Object> out = SosNet.hints(context);
        WifiManager wm = (WifiManager) context.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        DhcpInfo d = wm == null ? null : wm.getDhcpInfo();
        if (d != null) {
            if (!out.containsKey("dhcp") && d.serverAddress != 0) out.put("dhcp", ip(d.serverAddress));
            if (!out.containsKey("gateway") && d.gateway != 0) out.put("gateway", ip(d.gateway));
            if (!out.containsKey("ip") && d.ipAddress != 0) out.put("ip", ip(d.ipAddress));
            Object have = out.get("dns");
            if (!(have instanceof java.util.List) || ((java.util.List<?>) have).isEmpty()) {
                java.util.List<String> dns = new java.util.ArrayList<>();
                if (d.dns1 != 0) dns.add(ip(d.dns1));
                if (d.dns2 != 0) dns.add(ip(d.dns2));
                out.put("dns", dns);
            }
        }
        return out;
    }

    private static String ip(int g) {
        return (g & 0xff) + "." + ((g >> 8) & 0xff) + "." + ((g >> 16) & 0xff) + "." + ((g >> 24) & 0xff);
    }

    @SuppressWarnings("deprecation")
    private String gateway() {
        WifiManager wm = (WifiManager) context.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        if (wm == null) return null;
        DhcpInfo d = wm.getDhcpInfo();
        if (d == null || d.gateway == 0) return null;
        int g = d.gateway;
        return (g & 0xff) + "." + ((g >> 8) & 0xff) + "." + ((g >> 16) & 0xff) + "." + ((g >> 24) & 0xff);
    }
}
