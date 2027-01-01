package gm.easysolutions.pocket;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Photos go to the box: the newest first, each once, by the rules its owner set. On mobile data a small copy goes at once and the original follows on Wi-Fi. */
final class Sync {
    private final Hub h; private final Gallery g; private static Sync one; static synchronized Sync of(Context c) { if (one == null) one = new Sync(Hub.of(c)); return one; }
    private volatile boolean run, stop; int left, total; String say = "";
    private Sync(Hub h) { this.h = h; g = Gallery.of(h.c); }

    JSONObject rules() throws JSONException { JSONObject s = new JSONObject(h.plain.getString("rules", "{}")); if (!s.has("first")) s.put("first", true); if (!s.has("video")) s.put("video", true); if (!s.has("mb")) s.put("mb", 100); return s; }
    JSONObject set(JSONObject d) throws JSONException { JSONObject s = Net.join(rules(), d); if (d.has("off")) { int n = s.getJSONArray("off").length(); s.put("dirsay", n == 0 ? "All of them" : n + (n == 1 ? " stays" : " stay") + " on the phone"); } h.plain.edit().putString("rules", s.toString()).apply(); Timer.plan(h.c); return s; }
    JSONObject state() throws JSONException { return new JSONObject().put("state", run ? "run" : "idle").put("left", left).put("total", Math.max(total, left)).put("say", say).put("at", h.plain.getLong("at", 0) == 0 ? JSONObject.NULL : h.plain.getLong("at", 0)); }
    void tell() { try { h.tell("sync", state()); } catch (JSONException e) { /* never */ } Work.say(h.c, run ? left : 0); }
    private Set<String> off() throws JSONException { Set<String> o = new HashSet<String>(); JSONArray a = rules().optJSONArray("off"); for (int i = 0; a != null && i < a.length(); i++) o.add(a.getString(i)); return o; }
    private String where(boolean dear, boolean small) throws JSONException { StringBuilder w = new StringBuilder("WHERE st<>'bad' AND (box=''" + (dear && small ? "" : " OR small=1") + ")"); if (!rules().optBoolean("video", true) || (dear && small)) w.append(" AND v=0"); for (String d : off()) w.append(" AND dir<>").append(android.database.DatabaseUtils.sqlEscapeString(d)); return w + " ORDER BY t DESC"; }
    private boolean plugged() { Intent i = h.c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED)); return i != null && i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0; }
    private long used() { String d = new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date()); return d.equals(h.plain.getString("day", "")) ? h.plain.getLong("used", 0) : 0; }
    private void used(long n) { String d = new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date()); h.plain.edit().putLong("used", used() + n).putString("day", d).apply(); }
    void stop() { stop = true; }
    boolean running() { return run; }

    private static final class Halt extends IOException { Halt(String s) { super(s); } }
    private void ask(boolean hand) throws IOException, JSONException { if (stop) throw new Halt("Paused."); if (!rules().optBoolean("on")) throw new Halt(""); if (!hand && rules().optBoolean("charge") && !plugged()) throw new Halt("Waits for the charger."); }

    /** One round. Returns false when something is left that can go later. */
    boolean go(boolean hand) {
        synchronized (this) { if (run) return true; run = true; } stop = false; boolean clean = true; String end = "";
        try { if (!h.net.in() || !rules().optBoolean("on")) return true; g.scan(); ask(hand); JSONObject r = rules(); boolean dear = h.dear(), small = dear && !r.optBoolean("mobile"); if (small && !r.optBoolean("first")) { left = g.some(where(false, false), 0).size(); throw new Halt("Waits for Wi-Fi."); }
            List<Gallery.Pic> l = g.some(where(dear, small), 0); left = total = l.size(); say = ""; tell(); if (l.isEmpty()) { if (small && !g.some("WHERE small=1", 1).isEmpty()) end = "The originals follow on Wi-Fi."; return true; } h.net.base(); h.net.key(Hub.phone());
            JSONObject bs = Net.ok(h.net.call("POST", "/api/v1/pocket/phone", new JSONObject().put("name", Hub.phone()).put("device", h.device()))).json().getJSONObject("backup"); String set = bs.getString("id"); int sent = 0;
            for (int i = 0; i < l.size(); i += 40) { List<Gallery.Pic> part = new ArrayList<Gallery.Pic>(l.subList(i, Math.min(l.size(), i + 40))); JSONArray it = new JSONArray(); for (Gallery.Pic p : part) { ask(hand); if (p.sha.isEmpty()) try { p.sha = sha(p); g.set(p); } catch (IOException e) { miss(p); continue; } it.put(new JSONObject().put("key", p.key()).put("sha", p.sha).put("size", p.size).put("mtime", p.t / 1000)); }
                JSONObject have = Net.ok(h.net.call("POST", "/api/v1/pocket/known", new JSONObject().put("backup", set).put("items", it))).json().getJSONObject("have");
                for (Gallery.Pic p : part) { ask(hand); String b = have.optString(p.key()); if (!b.isEmpty()) { p.box = b; p.small = false; p.st = "ok"; g.set(p); left--; continue; } if (p.sha.isEmpty()) { left--; continue; } boolean now = h.dear(); if (now != dear) return false;                             // the network changed: begin again with its rules
                    try { if (small) { if (p.box.isEmpty()) tiny(p, set); } else { if (dear && r.optInt("mb") > 0 && used() + p.size > r.optInt("mb") * 1000000L) { if (r.optBoolean("first") && p.box.isEmpty() && !p.video) tiny(p, set); else { left--; clean = false; continue; } } else whole(p, set, dear); } sent++; }
                    catch (Net.No e) { if (e.status == 401 || e.status == 423 || e.status == 403) throw e; miss(p); clean = false; } left--; if (sent % 3 == 0 || left < 5) tell(); } }
            h.net.call("POST", "/api/v1/files/backups/" + set, new JSONObject().put("action", "report").put("sent", sent)); h.plain.edit().putLong("at", System.currentTimeMillis()).apply(); if (small || !g.some("WHERE small=1", 1).isEmpty()) end = "The originals follow on Wi-Fi."; return clean;
        } catch (Halt e) { end = String.valueOf(e.getMessage()); return true; } catch (Net.Off e) { end = "Your box does not answer now. It goes on by itself."; return false; } catch (Net.No e) { end = e.getMessage(); return e.status == 401; } catch (IOException e) { end = "The line broke. It goes on by itself."; return false; } catch (JSONException e) { end = "The box answered oddly."; return false; } catch (RuntimeException e) { end = "Something went wrong: " + e; return false; }
        finally { run = false; say = end; try { left = g.some(where(false, false), 0).size(); } catch (Exception e) { left = 0; } total = Math.max(total, left); tell(); }
    }
    private void miss(Gallery.Pic p) { p.tries++; if (p.tries >= 5) p.st = "bad"; g.set(p); }
    String sha(Gallery.Pic p) throws IOException { try { MessageDigest d = MessageDigest.getInstance("SHA-256"); InputStream i = g.open(p); byte[] b = new byte[262144]; long n = 0; int k; try { while ((k = i.read(b)) > 0) { d.update(b, 0, k); n += k; } } finally { i.close(); } p.size = n; return Net.hexOf(d); } catch (java.security.NoSuchAlgorithmException e) { throw new IOException(e); } }
    private JSONObject about(Gallery.Pic p, String set) throws JSONException { Date d = new Date(p.t); return new JSONObject().put("backup", set).put("key", p.key()).put("name", p.name).put("mtime", p.t / 1000).put("rel", new SimpleDateFormat("yyyy/yyyy-MM", Locale.US).format(d) + " " + p.dir.replace('/', ' ')); }
    private void whole(final Gallery.Pic p, String set, boolean dear) throws IOException, JSONException { JSONObject f = h.net.put(new Net.Source() { public InputStream open() throws IOException { return g.open(p); } }, p.size, about(p, set).put("sha256", p.sha), new Net.Step() { public void at(long n) throws IOException { if (stop) throw new Halt("Paused."); } }); if (dear) used(p.size); p.box = f.getString("id"); p.small = false; p.st = "ok"; p.tries = 0; g.set(p); }
    private void tiny(Gallery.Pic p, String set) throws IOException, JSONException { final byte[] b = g.fit(p, 1600, 78); JSONObject m = about(p, set); String n = p.name.toLowerCase(); if (!n.endsWith(".jpg") && !n.endsWith(".jpeg")) return; JSONObject f = h.net.put(new Net.Source() { public InputStream open() { return new java.io.ByteArrayInputStream(b); } }, b.length, m, null); Net.ok(h.net.call("POST", "/api/v1/pocket/small", new JSONObject().put("file", f.getString("id")))); used(b.length); p.box = f.getString("id"); p.small = true; p.st = "small"; g.set(p); }
}
