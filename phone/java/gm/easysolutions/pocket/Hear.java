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
import android.os.PowerManager;

/** While Meeting Notes listens: the microphone stays with the app when the screen goes dark, and a sign at the top says so to everybody who holds the phone. */
public class Hear extends Service {
    private PowerManager.WakeLock lock;
    static void on(Context c, boolean v) { Intent i = new Intent(c, Hear.class); if (v) c.startForegroundService(i); else c.stopService(i); }
    @Override public int onStartCommand(Intent in, int f, int id) {
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).createNotificationChannel(new NotificationChannel("hear", "Listening to a meeting", NotificationManager.IMPORTANCE_LOW));
        Notification n = new Notification.Builder(this, "hear").setSmallIcon(R.drawable.sign).setColor(0xff4d6b08).setContentTitle("Listening to the meeting").setContentText("What is said becomes text. No sound is kept").setUsesChronometer(true).setWhen(System.currentTimeMillis()).setOngoing(true).setContentIntent(PendingIntent.getActivity(this, 0, new Intent(this, Main.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)).build();
        try { if (Build.VERSION.SDK_INT >= 30) startForeground(9, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE); else startForeground(9, n); } catch (RuntimeException e) { stopSelf(); return START_NOT_STICKY; }
        if (lock == null) { lock = ((PowerManager) getSystemService(POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ehs:meeting"); lock.setReferenceCounted(false); } lock.acquire(10 * 3600000L); return START_NOT_STICKY;
    }
    @Override public void onTaskRemoved(Intent i) { stopSelf(); }          // swiped away: the page is gone, so nobody listens any more
    @Override public void onDestroy() { if (lock != null && lock.isHeld()) lock.release(); super.onDestroy(); }
    @Override public IBinder onBind(Intent i) { return null; }
}
