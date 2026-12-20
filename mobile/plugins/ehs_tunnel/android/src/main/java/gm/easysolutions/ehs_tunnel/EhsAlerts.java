package gm.easysolutions.ehs_tunnel;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.util.Log;

import androidx.annotation.NonNull;

import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/**
 * The file server chat's alerts (channel "gm.easysolutions/ehs_alerts"):
 *
 *   sound {soft}             the phone's own notification sound (soft: quieter, no vibration) — nothing in silent
 *                            mode, only a vibration in vibrate mode. Answers "sound", "vibrate" or "silent".
 *   notify {id,title,text}   a notification in the "Chat messages" channel (its sound is the phone's), for when the
 *                            app is in the background; a tap opens the app. false when notifications are not allowed.
 *   cancel {id}              takes a chat's notification away (the chat was opened).
 */
class EhsAlerts implements MethodChannel.MethodCallHandler {
    private static final String TAG = "EhsAlerts";
    private static final String CHANNEL = "ehs_chat";
    private final Context context;

    EhsAlerts(Context context) {
        this.context = context;
    }

    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        try {
            switch (call.method) {
                case "sound":
                    result.success(sound(Boolean.TRUE.equals(call.argument("soft"))));
                    break;
                case "notify":
                    result.success(notify(str(call.argument("id")), str(call.argument("title")), str(call.argument("text"))));
                    break;
                case "cancel":
                    NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
                    if (nm != null) nm.cancel(CHANNEL, str(call.argument("id")).hashCode());
                    result.success(true);
                    break;
                default:
                    result.notImplemented();
            }
        } catch (Throwable t) {
            Log.w(TAG, call.method, t);
            result.success(null);                 // an alert never breaks the chat
        }
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    private String sound(boolean soft) {
        AudioManager am = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        int mode = am == null ? AudioManager.RINGER_MODE_NORMAL : am.getRingerMode();
        if (mode == AudioManager.RINGER_MODE_SILENT) return "silent";
        if (mode == AudioManager.RINGER_MODE_NORMAL) {
            Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
            Ringtone r = uri == null ? null : RingtoneManager.getRingtone(context, uri);
            if (r != null) {
                r.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
                if (Build.VERSION.SDK_INT >= 28 && soft) r.setVolume(0.35f);
                r.play();
            }
        }
        if (!soft) vibrate();
        return mode == AudioManager.RINGER_MODE_NORMAL ? "sound" : "vibrate";
    }

    @SuppressWarnings("deprecation")
    private void vibrate() {
        Vibrator v = (Vibrator) context.getSystemService(Context.VIBRATOR_SERVICE);
        if (v == null || !v.hasVibrator()) return;
        long[] pattern = {0, 90, 70, 90};
        if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createWaveform(pattern, -1));
        else v.vibrate(pattern, -1);
    }

    @SuppressWarnings("deprecation")
    private boolean notify(String id, String title, String text) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return false;
        if (Build.VERSION.SDK_INT >= 33
                && context.checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Chat messages", NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("New messages in the file server chat");
            ch.enableVibration(true);
            nm.createNotificationChannel(ch);        // the same channel again changes nothing
            b = new Notification.Builder(context, CHANNEL);
        } else {
            b = new Notification.Builder(context)
                    .setPriority(Notification.PRIORITY_HIGH)
                    .setDefaults(Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE);
        }
        b.setSmallIcon(context.getApplicationInfo().icon)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setAutoCancel(true)
                .setWhen(System.currentTimeMillis())
                .setShowWhen(true);
        Intent open = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
        if (open != null) {
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            b.setContentIntent(PendingIntent.getActivity(context, id.hashCode(), open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
        }
        nm.notify(CHANNEL, id.hashCode(), b.build());
        return true;
    }
}
