package gm.easysolutions.ehs_sos_guard;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;

import org.json.JSONObject;

/**
 * The guard's notifications, in three channels the user can tune in Android's settings:
 *   ehs_sos_alarm  "Emergency alerts" — on the lock screen, full screen when allowed; the siren is played by SosSiren
 *                  (the channel itself is silent, so the sound is never doubled and never cut short);
 *   ehs_sos_info   "Check-ins and voice notes" — the phone's notification sound;
 *   ehs_sos_guard  "Listening" — quiet, always there while background alerts are on (Android requires it).
 */
final class SosNotify {
    static final String EXTRA_ALERT = "ehs_sos_alert";
    static final int GUARD_ID = 4711;
    private static final String ALARM = "ehs_sos_alarm", INFO = "ehs_sos_info", GUARD = "ehs_sos_guard";
    private static final int RED = 0xFFC81E1E;

    private SosNotify() {
    }

    static NotificationManager nm(Context c) {
        return (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
    }

    static void channels(Context c) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager m = nm(c);
        if (m == null) return;
        NotificationChannel a = new NotificationChannel(ALARM, "Emergency alerts", NotificationManager.IMPORTANCE_HIGH);
        a.setDescription("A neighbour pressed SOS, or the staff sent an emergency. The siren plays on the alarm volume.");
        a.setSound(null, null);
        a.enableVibration(false);                           // SosSiren vibrates, in its own rhythm
        a.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        a.setBypassDnd(true);
        a.enableLights(true);
        a.setLightColor(RED);
        m.createNotificationChannel(a);
        NotificationChannel i = new NotificationChannel(INFO, "Check-ins and voice notes", NotificationManager.IMPORTANCE_HIGH);
        i.setDescription("“Are you safe?”, all clear, information and voice notes from your neighbours.");
        i.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION), new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_NOTIFICATION).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        i.enableVibration(true);
        i.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        m.createNotificationChannel(i);
        NotificationChannel g = new NotificationChannel(GUARD, "Listening for alerts", NotificationManager.IMPORTANCE_LOW);
        g.setDescription("Shown while the app listens with the screen off. You can hide it here; alerts still come.");
        g.setShowBadge(false);
        m.createNotificationChannel(g);
    }

    @SuppressWarnings("deprecation")
    private static Notification.Builder builder(Context c, String channel, boolean loud) {
        channels(c);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(c, channel) : new Notification.Builder(c);
        if (Build.VERSION.SDK_INT < 26) {
            b.setPriority(loud ? Notification.PRIORITY_MAX : Notification.PRIORITY_LOW);
            if (INFO.equals(channel)) b.setDefaults(Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE);
        }
        return b.setSmallIcon(R.drawable.ehs_sos_stat).setColor(RED).setShowWhen(true).setWhen(System.currentTimeMillis());
    }

    /** Opens the app (on the alert when [alert] is given). */
    static PendingIntent open(Context c, String alert) {
        Intent i = c.getPackageManager().getLaunchIntentForPackage(c.getPackageName());
        if (i == null) i = new Intent();
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (alert != null) i.putExtra(EXTRA_ALERT, alert);
        return PendingIntent.getActivity(c, ("open:" + alert).hashCode(), i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static PendingIntent act(Context c, String alert, String what) {
        Intent i = new Intent(c, SosActionReceiver.class).setAction(SosActionReceiver.ACTION)
                .putExtra("id", alert).putExtra("act", what);
        return PendingIntent.getBroadcast(c, (what + ":" + alert).hashCode(), i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static Notification.Action button(Context c, String alert, String what, String label) {
        return new Notification.Action.Builder(Icon.createWithResource(c, R.drawable.ehs_sos_stat), label, act(c, alert, what)).build();
    }

    /** A text field of the box's JSON: "" for missing or null. */
    static String s(JSONObject o, String key) {
        if (o == null || o.isNull(key)) return "";
        String v = o.optString(key, "");
        return "null".equals(v) ? "" : v;
    }

    static String where(JSONObject a) {
        StringBuilder b = new StringBuilder();
        String net = s(a, "network"), partner = s(a, "partner");
        for (String part : new String[]{s(a, "place"), net.isEmpty() ? "" : net + " Wi-Fi", partner.isEmpty() ? "" : "at " + partner}) {
            if (part.isEmpty()) continue;
            if (b.length() > 0) b.append(" · ");
            b.append(part);
        }
        return b.toString();
    }

    /** "I'm safe / I need help" (a check-in, an official emergency) — else "I'm coming". */
    static boolean asksSafe(JSONObject a) {
        String kind = a.optString("kind"), level = a.optString("level");
        return "checkin".equals(kind) || (a.optBoolean("official") && !"clear".equals(kind)
                && ("emergency".equals(level) || "warning".equals(level)));
    }

    static String title(JSONObject a) {
        String lead = "drill".equals(s(a, "level")) ? "DRILL — " : "";
        String icon = s(a, "icon"), title = s(a, "title");
        return lead + (icon.isEmpty() ? "🆘" : icon) + " " + (title.isEmpty() ? "Emergency" : title);
    }

    static String body(JSONObject a) {
        StringBuilder b = new StringBuilder(where(a));
        String text = s(a, "text"), from = s(a, "from");
        if (!text.isEmpty()) b.append(b.length() > 0 ? "\n" : "").append(text);
        if (!from.isEmpty()) b.append(b.length() > 0 ? "\n" : "").append("From ").append(from);
        return b.length() > 0 ? b.toString() : "Open the SOS app";
    }

    /** An emergency: on the lock screen (full screen when Android allows it), with the answers as buttons. */
    static void alarm(Context c, JSONObject a) {
        NotificationManager m = nm(c);
        if (m == null) return;
        String id = a.optString("id");
        Notification.Builder b = builder(c, ALARM, true)
                .setContentTitle(title(a))
                .setContentText(body(a))
                .setStyle(new Notification.BigTextStyle().bigText(body(a)))
                .setCategory(Notification.CATEGORY_ALARM)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(open(c, id))
                .setFullScreenIntent(open(c, id), true)
                .setDeleteIntent(act(c, id, "silence"));
        if (asksSafe(a)) {
            b.addAction(button(c, id, "safe", "✅ I'm safe"));
            b.addAction(button(c, id, "need", "🆘 I need help"));
        } else if (!"clear".equals(a.optString("kind"))) {
            b.addAction(button(c, id, "coming", "🏃 I'm coming"));
        }
        b.addAction(button(c, id, "silence", "🔇 Silence"));
        m.notify(ALARM, id.hashCode(), b.build());
    }

    /** A check-in, an all-clear, information: the phone's own sound, answers as buttons when there are any. */
    static void info(Context c, JSONObject a) {
        NotificationManager m = nm(c);
        if (m == null) return;
        String id = a.optString("id");
        Notification.Builder b = builder(c, INFO, true)
                .setContentTitle(title(a))
                .setContentText(body(a))
                .setStyle(new Notification.BigTextStyle().bigText(body(a)))
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .setContentIntent(open(c, id));
        if (asksSafe(a)) {
            b.addAction(button(c, id, "safe", "✅ I'm safe"));
            b.addAction(button(c, id, "need", "🆘 I need help"));
        }
        m.notify(ALARM, id.hashCode(), b.build());
    }

    /** After an answer from the notification: the alert stays, quietly, with what was answered. */
    static void answered(Context c, String id, String said, boolean ok) {
        NotificationManager m = nm(c);
        if (m == null) return;
        Notification.Builder b = builder(c, INFO, false)
                .setContentTitle(ok ? "✓ " + said : "Not sent — open the app")
                .setContentText(ok ? "The others see it in the app." : "The box did not answer. Call the numbers in the app.")
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(open(c, id));
        m.notify(ALARM, id.hashCode(), b.build());
    }

    static void voice(Context c, JSONObject v) {
        NotificationManager m = nm(c);
        if (m == null) return;
        String from = s(v, "from");
        Notification.Builder b = builder(c, INFO, true)
                .setContentTitle("🎙 Voice note" + (from.isEmpty() ? "" : " from " + from))
                .setContentText("Tap to listen · deleted after 24 hours")
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setAutoCancel(true)
                .setContentIntent(open(c, "voice"));
        m.notify("ehs_sos_voice", 1, b.build());           // one at a time: the newest replaces the older
    }

    static void cancel(Context c, String id) {
        NotificationManager m = nm(c);
        if (m != null) m.cancel(ALARM, id.hashCode());
    }

    static Notification guard(Context c, String area, String text) {
        Intent off = new Intent(c, SosActionReceiver.class).setAction(SosActionReceiver.ACTION).putExtra("act", "off");
        PendingIntent offPi = PendingIntent.getBroadcast(c, 4712, off, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return builder(c, GUARD, false)
                .setContentTitle("SOS is listening" + (area.isEmpty() ? "" : " · " + area))
                .setContentText(text)
                .setOngoing(true)
                .setShowWhen(false)
                .setCategory(Notification.CATEGORY_SERVICE)
                .setContentIntent(open(c, null))
                .addAction(new Notification.Action.Builder(Icon.createWithResource(c, R.drawable.ehs_sos_stat), "Turn off", offPi).build())
                .build();
    }
}
