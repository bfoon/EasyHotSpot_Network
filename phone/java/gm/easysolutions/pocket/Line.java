package gm.easysolutions.pocket;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/** Keeps EHS Chat's line open while the app is closed, with a small sign that Android asks for. During a call it also keeps the microphone. */
public class Line extends Service {
    static volatile boolean on, call; private PowerManager.WakeLock lock;
    static void start(Context c) { Hub h = Hub.of(c); if (!h.chat || !h.net.in() || !call && !Ears.how(h).equals("line")) return; try { c.startForegroundService(new Intent(c, Line.class)); } catch (RuntimeException e) { /* from behind Android may say no: every 15 minutes the timer asks */ } }
    static void stop(Context c) { c.stopService(new Intent(c, Line.class)); }
    static void call(Context c, boolean v) { call = v; if (v || Ears.how(Hub.of(c)).equals("line")) start(c); else stop(c); }
    @Override public int onStartCommand(Intent in, int f, int id) {
        Ears.channels(this); Notification n = new Notification.Builder(this, "line").setSmallIcon(R.drawable.sign).setContentTitle(call ? "In a call" : "The line to your box is open").setContentIntent(PendingIntent.getActivity(this, 0, new Intent(this, Main.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)).setOngoing(true).build(); boolean mic = call && checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED;
        try { if (Build.VERSION.SDK_INT >= 34) startForeground(8, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE | (mic ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0)); else if (Build.VERSION.SDK_INT >= 30 && mic) startForeground(8, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE); else startForeground(8, n); } catch (RuntimeException e) { stopSelf(); return START_NOT_STICKY; }
        on = true; if (lock == null) { lock = ((PowerManager) getSystemService(POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ehs:call"); lock.setReferenceCounted(false); } if (call) lock.acquire(4 * 3600000L); else if (lock.isHeld()) lock.release(); Ears.of(Hub.of(this)).start(); return START_STICKY;
    }
    @Override public void onDestroy() { on = false; if (lock != null && lock.isHeld()) lock.release(); if (!Ears.front) Ears.of(Hub.of(this)).stop(); super.onDestroy(); }
    @Override public IBinder onBind(Intent i) { return null; }
}
