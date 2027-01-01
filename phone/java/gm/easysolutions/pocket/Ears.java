package gm.easysolutions.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Person;
import android.app.RemoteInput;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * EHS Chat's open line to the box (apps/chat/server.py). While the app is open its events go to the screens. While it is closed they become signs at the top of
 * the phone: messages that can be answered there, and calls that ring. The words come from the box itself: no other company is asked to wake this phone.
 */
final class Ears {
    private static Ears one; static synchronized Ears of(Hub h) { if (one == null) one = new Ears(h); return one; }
    static volatile boolean front;                       // the person looks at the app
    private final Hub h; private volatile Thread t; private volatile HttpURLConnection c; private volatile int me; private volatile boolean keep; private Ears(Hub h) { this.h = h; }

    /** How the person wants to hear: "line" at once, "slow" every 15 minutes, "off". */
    static String how(Hub h) { return h.plain.getString("how", "line"); }
    JSONObject state() throws Exception { return new JSONObject().put("how", how(h)).put("hide", h.plain.getBoolean("hide", false)).put("awake", ((android.os.PowerManager) h.c.getSystemService(Context.POWER_SERVICE)).isIgnoringBatteryOptimizations(h.c.getPackageName())); }

    /** Opened, or laid aside: the line begins anew, because the box tells others who is here. */
    void look(boolean on) { front = on; keep = on || Line.on; if (Line.call) return; if (keep && h.net.in()) { start(); drop(); } else stop(); }        // nothing breaks a call
    synchronized void start() { keep = true; if (t != null && t.isAlive()) return; t = new Thread("ears") { @Override public void run() { Ears.this.run(); } }; t.start(); }
    void stop() { keep = false; Thread x = t; drop(); if (x != null) x.interrupt(); }
    void drop() { final HttpURLConnection x = c; if (x != null) new Thread() { @Override public void run() { try { x.disconnect(); } catch (RuntimeException e) { /* it was gone */ } } }.start(); }

    private void run() {
        int bad = 0;
        while (keep && h.net.in()) {
            long began = System.currentTimeMillis();
            try {
                JSONObject k = Net.ok(h.net.call("GET", "/api/v1/pocket/chat/ticket", null)).json(); me = k.optInt("u"); c = h.net.stream("/api/v1/pocket/line/ears?t=" + Net.enc(k.getString("ticket")) + "&bg=" + (front || Line.call ? 0 : 1), null); if (c.getResponseCode() != 200) throw new IOException("" + c.getResponseCode());
                c.setReadTimeout(110000); BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8")); up(true); String s; if (!front) news(h, false);            // what came while nobody listened
                while (keep && (s = r.readLine()) != null) if (s.startsWith("data: ")) { bad = 0; try { heard(new JSONObject(s.substring(6))); } catch (org.json.JSONException e) { /* the next one */ } }
            } catch (Net.No e) { if (e.status == 401 || e.status == 403) { up(false); return; } } catch (Exception e) { /* again, a little later */ } finally { HttpURLConnection x = c; c = null; if (x != null) try { x.disconnect(); } catch (RuntimeException e) { /* it was gone */ } up(false); }
            if (System.currentTimeMillis() - began > 60000) bad = 0; try { Thread.sleep(front ? 1200 + 800L * Math.min(bad, 5) : Math.min(240000L, 2000L << Math.min(bad, 7))); } catch (InterruptedException e) { if (!keep) return; } bad++;
        }
    }
    /** Another network: no need to wait out the pause. */
    void again() { Thread x = t; if (x != null && c == null) x.interrupt(); }
    private void up(boolean on) { try { h.tell("up", new JSONObject().put("on", on)); } catch (Exception e) { /* never */ } }

    private void heard(JSONObject e) throws org.json.JSONException {
        String k = e.optString("k"); h.tell("ev", e); if (k.equals("r") && e.optInt("u") == me) quiet(h.c, e.optString("c"));
        if (k.equals("cu")) { JSONObject x = e.getJSONObject("call"); if (!x.optString("ended").isEmpty() || has(x.optJSONArray("here")) || has(x.optJSONArray("declined"))) note(h.c).cancel("call", 2); return; }
        if (front) return; if (k.equals("c") && !e.getJSONObject("call").optString("kind").equals("air")) ring(e); if (k.equals("news") || k.equals("m") && e.optBoolean("new") && e.optInt("by") != me) news(h, true);
    }
    private boolean has(JSONArray a) { for (int i = 0; a != null && i < a.length(); i++) if (a.optInt(i) == me) return true; return false; }

    // ------------------------------------------------------------ signs at the top of the phone
    private static NotificationManager note(Context c) { return (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE); }
    static void channels(Context c) { NotificationManager m = note(c); m.createNotificationChannel(new NotificationChannel("line", "The open line to your box", NotificationManager.IMPORTANCE_MIN)); m.createNotificationChannel(new NotificationChannel("msg", "Messages", NotificationManager.IMPORTANCE_HIGH)); m.createNotificationChannel(new NotificationChannel("hush", "Messages without a sound", NotificationManager.IMPORTANCE_LOW)); NotificationChannel k = new NotificationChannel("call", "Calls", NotificationManager.IMPORTANCE_HIGH); k.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE), new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).build()); k.enableVibration(true); k.setVibrationPattern(new long[]{0, 700, 500, 700, 500, 700}); k.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC); m.createNotificationChannel(k); }
    private static PendingIntent open(Context c, String go) { return PendingIntent.getActivity(c, go.hashCode(), new Intent(c, Main.class).setAction("go." + go).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT); }
    private static PendingIntent act(Context c, String what, String id, String cid, boolean words) { return PendingIntent.getBroadcast(c, (what + id + cid).hashCode(), new Intent(c, Said.class).setAction(what).putExtra("id", id).putExtra("c", cid), (words && Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : words ? 0 : PendingIntent.FLAG_IMMUTABLE) | PendingIntent.FLAG_UPDATE_CURRENT); }

    private static final Map<String, List<JSONObject>> lines = new HashMap<String, List<JSONObject>>();
    static void quiet(Context c, String chat) { synchronized (lines) { lines.remove(chat); } note(c).cancel(chat, 3); }
    static void none(Context c) { List<String> l; synchronized (lines) { l = new ArrayList<String>(lines.keySet()); lines.clear(); } for (String k : l) note(c).cancel(k, 3); }

    /** Ask the box what is new, and show it. The box knows what this person muted. */
    static synchronized void news(Hub h, boolean sound) {
        try {
            String since = h.plain.getString("since", ""); JSONObject d = Net.ok(h.net.call("GET", "/api/v1/pocket/chat/news" + (since.isEmpty() ? "" : "?since=" + Net.enc(since)), null)).json(); h.plain.edit().putString("since", d.getString("now")).apply(); if (front) return; channels(h.c); JSONArray a = d.getJSONArray("rows"); java.util.LinkedHashMap<String, Boolean> now = new java.util.LinkedHashMap<String, Boolean>();
            for (int i = 0; i < a.length(); i++) { JSONObject x = a.getJSONObject(i); String k = x.getString("c"); synchronized (lines) { List<JSONObject> l = lines.get(k); if (l == null) lines.put(k, l = new ArrayList<JSONObject>()); boolean had = false; for (JSONObject y : l) had |= y.optString("id").equals(x.optString("id")); if (had) continue; l.add(x); if (l.size() > 7) l.remove(0); } Boolean w = now.get(k); now.put(k, (w != null && w) || !x.optBoolean("hush")); }
            for (Map.Entry<String, Boolean> e : now.entrySet()) show(h, e.getKey(), e.getValue() && sound ? "msg" : "hush");
        } catch (Exception e) { /* the next time */ }
    }
    private static void show(Hub h, String chat, String channel) {
        Context c = h.c; List<JSONObject> l; synchronized (lines) { l = lines.get(chat) == null ? new ArrayList<JSONObject>() : new ArrayList<JSONObject>(lines.get(chat)); } if (l.isEmpty()) return; JSONObject last = l.get(l.size() - 1); boolean hide = h.plain.getBoolean("hide", false), locked = h.plain.getStringSet("locks", new java.util.HashSet<String>()).contains(chat); String title = last.optString("title");
        Notification.Builder b = new Notification.Builder(c, channel).setSmallIcon(R.drawable.sign).setColor(0xff3d43c6).setContentTitle(hide ? "EHS Chat" : title).setContentText(hide || locked ? "New message" : last.optString("text")).setContentIntent(open(c, "c:" + chat)).setAutoCancel(true).setWhen(System.currentTimeMillis()).setShowWhen(true).setCategory(Notification.CATEGORY_MESSAGE).setVisibility(Notification.VISIBILITY_PRIVATE).setNumber(l.size());
        if (!hide && !locked) {
            if (Build.VERSION.SDK_INT >= 28) { Notification.MessagingStyle s = new Notification.MessagingStyle(new Person.Builder().setName("You").build()); boolean group = false; for (JSONObject x : l) { boolean g = !x.optString("who").isEmpty() && !x.optString("who").equals(title); group |= g; String who = x.optString("who").isEmpty() ? title : x.optString("who"), t = x.optString("text"); if (g && t.startsWith(who + ": ")) t = t.substring(who.length() + 2); s.addMessage(t, System.currentTimeMillis(), new Person.Builder().setName(who).build()); } if (group) s.setConversationTitle(title).setGroupConversation(true); b.setStyle(s); }
            if (!last.optString("id").startsWith("r")) { b.addAction(new Notification.Action.Builder(null, "Answer", act(c, "say", "", chat, true)).addRemoteInput(new RemoteInput.Builder("text").setLabel("Write to " + title).build()).build()); b.addAction(new Notification.Action.Builder(null, "Read", act(c, "read", "", chat, false)).build()); }
        }
        note(c).notify(chat, 3, b.build());
    }
    private void ring(JSONObject e) throws org.json.JSONException {
        JSONObject k = e.getJSONObject("call"); channels(h.c); String id = k.getString("id"), chat = k.getString("c"); PendingIntent go = open(h.c, "call:" + chat); String title = h.plain.getBoolean("hide", false) ? "EHS Chat" : e.optString("title", "EHS Chat"), what = k.optString("kind").equals("video") ? "Video call" : "Voice call";
        Notification.Builder b = new Notification.Builder(h.c, "call").setSmallIcon(R.drawable.sign).setColor(0xff3d43c6).setContentTitle(title).setContentText(what).setContentIntent(go).setFullScreenIntent(go, true).setCategory(Notification.CATEGORY_CALL).setOngoing(true).setAutoCancel(true).setTimeoutAfter(60000).setVisibility(Notification.VISIBILITY_PUBLIC);
        if (Build.VERSION.SDK_INT >= 31) b.setStyle(Notification.CallStyle.forIncomingCall(new Person.Builder().setName(title).setImportant(true).build(), act(h.c, "no", id, chat, false), go)); else b.addAction(new Notification.Action.Builder(null, "Not now", act(h.c, "no", id, chat, false)).build()).addAction(new Notification.Action.Builder(null, "Answer", go).build());
        Notification n = b.build(); n.flags |= Notification.FLAG_INSISTENT; note(h.c).notify("call", 2, n);
    }
    static void silent(Context c) { note(c).cancel("call", 2); }
    static void failed(Context c, String chat) { note(c).notify(chat, 3, new Notification.Builder(c, "msg").setSmallIcon(R.drawable.sign).setContentTitle("It did not go").setContentText("The box did not answer. Press to open the chat").setContentIntent(open(c, "c:" + chat)).setAutoCancel(true).build()); }
}
