package gm.easysolutions.ehs_sos_guard;

import android.content.Context;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

/**
 * What the feed from the box means for this phone — the web app's rules (static/panic/app.js on the box):
 * a new alert rings when it is active, not this phone's own, less than 30 minutes old, and (a check-in) not yet
 * answered. Emergencies and warnings: the siren and the alarm notification. Check-ins, all-clear and information:
 * the phone's own sound. A drill: a short siren, no vibration. New voice notes from others: a notification.
 */
final class SosAlerts {
    private static final String TAG = "EhsSosAlerts";
    private static final long FRESH = 30 * 60 * 1000L, VOICE_FRESH = 15 * 60 * 1000L;

    private SosAlerts() {
    }

    /** The box's isoformat() times, all in UTC ("2026-12-21T10:04:22.378123+00:00") → ms, or -1. */
    static long time(String iso) {
        if (iso == null || iso.length() < 19) return -1;
        try {
            SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US);
            f.setTimeZone(TimeZone.getTimeZone("UTC"));
            Date d = f.parse(iso.substring(0, 19));
            return d == null ? -1 : d.getTime();
        } catch (Exception e) {
            return -1;
        }
    }

    private static boolean alarmKind(JSONObject a) {
        String kind = SosNotify.s(a, "kind"), level = SosNotify.s(a, "level");
        return !"checkin".equals(kind) && !"clear".equals(kind) && !"info".equals(level);
    }

    static void handle(Context c, JSONObject feed, boolean primed) {
        long now = time(SosNotify.s(feed, "now"));
        JSONArray alerts = feed.optJSONArray("alerts");
        boolean ringing = false;
        if (alerts != null) {
            for (int i = 0; i < alerts.length(); i++) {
                JSONObject a = alerts.optJSONObject(i);
                if (a == null) continue;
                String id = SosNotify.s(a, "id");
                if (id.isEmpty()) continue;
                if (!"active".equals(SosNotify.s(a, "status"))) {
                    if (Store.known(c, "a:" + id)) SosNotify.cancel(c, id);      // over: its notification goes
                    continue;
                }
                if (a.optBoolean("mine")) continue;
                if (Store.known(c, "a:" + id)) {
                    if (alarmKind(a)) ringing = true;
                    continue;
                }
                if ("checkin".equals(SosNotify.s(a, "kind")) && !SosNotify.s(a, "answer").isEmpty()) continue;
                long at = time(SosNotify.s(a, "at"));
                if (now > 0 && at > 0 && now - at > FRESH) continue;
                if (!Store.first(c, "a:" + id)) continue;
                seen(c, id);
                if ("clear".equals(SosNotify.s(a, "kind"))) {
                    SosSiren.stop();
                    SosNotify.info(c, a);
                } else if (!alarmKind(a)) {
                    SosNotify.info(c, a);
                } else {
                    boolean drill = "drill".equals(SosNotify.s(a, "level"));
                    SosNotify.alarm(c, a);
                    SosSiren.play(c, drill ? 8 : 90, !drill);
                    ringing = true;
                }
            }
        }
        if (!ringing && SosSiren.playing()) SosSiren.stop();                     // every alarm ended or was answered
        JSONArray voice = feed.optJSONArray("voice");
        if (voice != null) {
            for (int i = 0; i < voice.length(); i++) {
                JSONObject v = voice.optJSONObject(i);
                if (v == null) continue;
                String id = SosNotify.s(v, "id");
                if (id.isEmpty() || !Store.first(c, "v:" + id)) continue;
                long at = time(SosNotify.s(v, "at"));
                if (!primed || v.optBoolean("mine") || (now > 0 && at > 0 && now - at > VOICE_FRESH)) continue;
                SosNotify.voice(c, v);
            }
        }
    }

    /** Tells the box this phone got the alert (the staff see how many were reached). */
    private static void seen(Context c, String id) {
        try {
            JSONObject b = new JSONObject();
            b.put("action", "seen");
            Http.post(c, "/sos/api/alerts/" + id, b, 5000);
        } catch (Exception e) {
            Log.d(TAG, "seen: " + e);
        }
    }
}
