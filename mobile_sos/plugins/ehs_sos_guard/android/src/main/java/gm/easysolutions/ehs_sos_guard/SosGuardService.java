package gm.easysolutions.ehs_sos_guard;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

import org.json.JSONObject;

/**
 * Background alerts: a foreground service that listens to the box while the phone is in a pocket.
 *
 * Every 3 seconds (5 with the screen off) it reads the box's pulse — a tiny file nginx answers by itself
 * (/sos/pulse: {"v": version}) — and only when it changed (or every 2 minutes, so the box counts this phone as
 * listening) it asks for the feed and lets SosAlerts ring. Away from the Wi-Fi it waits longer and says so in its
 * notification. A short wake lock, renewed on every round, keeps it going with the screen off; Android's battery
 * optimisation must allow the app (the app asks) or Doze would pause it.
 */
public class SosGuardService extends Service {
    private static final String TAG = "EhsSosGuard";
    static volatile boolean running = false;
    private volatile boolean stopping = false;
    private Thread worker;
    private PowerManager.WakeLock wake;
    private String shown = "";

    static void start(Context c) {
        Intent i = new Intent(c, SosGuardService.class);
        if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
        else c.startService(i);
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, SosGuardService.class));
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        SosNet.follow(this);                                // started at boot: the app's screens may never open
        Notification n = SosNotify.guard(this, Store.area(this), "Connecting to the box…");
        try {
            if (Build.VERSION.SDK_INT >= 34) startForeground(SosNotify.GUARD_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            else startForeground(SosNotify.GUARD_ID, n);
        } catch (Throwable t) {                             // Android 12+ refused it from the background
            Log.w(TAG, "startForeground", t);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!Store.on(this) || Store.token(this).isEmpty() || Store.base(this).isEmpty()) {
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (worker == null || !worker.isAlive()) {
            stopping = false;
            worker = new Thread(this::loop, "ehs-sos-guard");
            worker.start();
        }
        running = true;
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopping = true;
        running = false;
        if (worker != null) worker.interrupt();
        if (wake != null && wake.isHeld()) wake.release();
        Store.prefs(this).edit().putString("state", "off").apply();
        super.onDestroy();
    }

    private void loop() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm != null) {
            wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ehs:sos-guard");
            wake.setReferenceCounted(false);
        }
        long lastV = Long.MIN_VALUE, lastFeed = 0;
        int fails = 0;
        String lastBase = "";
        while (!stopping) {
            long wait;
            SharedPreferences p = Store.prefs(this);
            String base = Store.base(this), area = Store.area(this);
            if (!base.equals(lastBase)) {                    // another box (the app moved): start afresh
                lastBase = base;
                lastV = Long.MIN_VALUE;
            }
            try {
                if (wake != null) wake.acquire(2 * 60 * 1000L);
                JSONObject pulse = Http.get(this, "/sos/pulse", false, 5000);
                long v = pulse.optLong("v", 0);
                long now = System.currentTimeMillis();
                fails = 0;
                if (v != lastV || now - lastFeed > 2 * 60 * 1000L) {
                    JSONObject feed = Http.get(this, "/sos/api/feed", true, 10000);
                    boolean primed = p.getBoolean("primed:" + base, false);
                    SosAlerts.handle(this, feed, primed);
                    if (!primed) p.edit().putBoolean("primed:" + base, true).apply();
                    lastV = v;
                    lastFeed = now;
                }
                p.edit().putString("state", "listening").putLong("last", now).apply();
                show(area, "Alerts ring here, even with the screen off.");
                wait = pm != null && pm.isInteractive() ? 3000 : 5000;
            } catch (Http.SignedOut so) {
                p.edit().putString("state", "signin").apply();
                show(area, "Open the SOS app once to reconnect.");
                wait = 60 * 1000L;
            } catch (Throwable t) {
                fails++;
                p.edit().putString("state", "away").apply();
                show(area, "Waiting for the Wi-Fi of " + (area.isEmpty() ? "the box" : area) + "…");
                wait = Math.min(30 * 1000L, 4000L * fails);
            }
            try {
                Thread.sleep(wait);
            } catch (InterruptedException e) {
                break;
            }
        }
        if (wake != null && wake.isHeld()) wake.release();
    }

    private void show(String area, String text) {
        String key = area + "|" + text;
        if (key.equals(shown)) return;
        shown = key;
        NotificationManager m = SosNotify.nm(this);
        if (m != null) m.notify(SosNotify.GUARD_ID, SosNotify.guard(this, area, text));
    }
}
