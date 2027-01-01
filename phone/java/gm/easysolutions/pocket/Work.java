package gm.easysolutions.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/** Keeps the app at work, with a sign at the top of the phone, while photos or files are on their way that somebody asked for. */
public class Work extends Service {
    static volatile boolean on; private static long told;
    static void channels(Context c) { NotificationManager m = (NotificationManager) c.getSystemService(NOTIFICATION_SERVICE); m.createNotificationChannel(new NotificationChannel("work", "On the way to your box", NotificationManager.IMPORTANCE_LOW)); m.createNotificationChannel(new NotificationChannel("desk", "Waits for your name", NotificationManager.IMPORTANCE_DEFAULT)); }
    static void start(Context c) { if (on) return; try { c.startForegroundService(new Intent(c, Work.class)); } catch (RuntimeException e) { /* from behind Android does not allow it: the timer does the work */ } }
    static void stop(Context c) { c.stopService(new Intent(c, Work.class)); }
    private static Notification note(Context c, String s) { channels(c); PendingIntent i = PendingIntent.getActivity(c, 0, new Intent(c, Main.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE); return new Notification.Builder(c, "work").setSmallIcon(R.drawable.sign).setContentTitle("On the way to your box").setContentText(s).setContentIntent(i).setOngoing(true).setOnlyAlertOnce(true).build(); }
    static void say(Context c, int left) { long t = System.currentTimeMillis(); if (!on || left <= 0 || t - told < 1500) return; told = t; ((NotificationManager) c.getSystemService(NOTIFICATION_SERVICE)).notify(7, note(c, left == 1 ? "1 to go" : left + " to go")); }
    @Override public int onStartCommand(Intent in, int f, int id) {
        Notification n = note(this, "One moment"); if (Build.VERSION.SDK_INT >= 29) startForeground(7, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC); else startForeground(7, n); on = true; final Hub h = Hub.of(this);
        if (h.photos) new Thread() { @Override public void run() { try { Sync s = Sync.of(Work.this); while (s.running()) { Thread.sleep(400); } for (int i = 0; i < 3 && !s.go(true); i++) Thread.sleep(4000); } catch (InterruptedException e) { /* ended */ } finally { stopSelf(); } } }.start(); return START_NOT_STICKY;
    }
    /** Android 15 gives such work six hours a day; then the timer goes on. */
    public void onTimeout(int id, int type) { Sync.of(this).stop(); stopSelf(); }
    @Override public void onDestroy() { on = false; super.onDestroy(); }
    @Override public IBinder onBind(Intent i) { return null; }
}
