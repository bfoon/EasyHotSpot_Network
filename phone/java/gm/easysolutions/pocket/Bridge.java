package gm.easysolutions.pocket;

import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.provider.MediaStore;
import android.util.Base64;
import android.webkit.JavascriptInterface;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** What the screens may ask of the phone. Only the app's own screens get this: they come from inside the app, and no other page ever opens in this window. */
final class Bridge {
    private final Main m; private final Hub h; private final ExecutorService work = Executors.newFixedThreadPool(6); Bridge(Main m) { this.m = m; h = Hub.of(m); }
    @JavascriptInterface public void ask(final int id, final String op, final String json) { work.execute(new Runnable() { public void run() { try { Object r = go(id, op, new JSONObject(json)); if (r != LATER) m.back(id, true, r == null ? "{}" : r.toString()); } catch (Throwable e) { fail(id, e); } } }); }
    static final Object LATER = new Object();
    void fail(int id, Throwable e) { JSONObject o = new JSONObject(); try { o.put("error", e instanceof JSONException ? "The box answered oddly." : e.getMessage() == null ? "That did not work." : e.getMessage()); if (e instanceof Net.Off) o.put("off", true); if (e instanceof Net.No) o.put("changed", ((Net.No) e).changed).put("status", ((Net.No) e).status); } catch (JSONException x) { /* never */ } m.back(id, false, o.toString()); }

    private JSONObject state() throws JSONException { JSONObject o = new JSONObject().put("in", h.net.in()).put("line", h.net.line().equals("off") && h.net.in() ? "near" : h.net.line()).put("username", h.net.keep.get("username")).put("files", !h.photos && !h.protect && !h.chat && !h.meet && Disk.of(h).may()); if (h.net.known()) o.put("box", new JSONObject().put("name", h.net.keep.get("name")).put("away", h.net.near().isEmpty())); return o; }

    private Object go(final int id, String op, final JSONObject d) throws Exception {
        Net n = h.net;
        switch (op) {
            case "state": return state();
            case "http": { String p = d.getString("path"); if (!p.startsWith("/api/v1/") && !p.startsWith("/files/flows/api/") && !p.startsWith("/f/sign/")) throw new IOException("No."); String k = d.getString("method"); Net.Res r = d.has("raw") ? n.bytes(k, p, Base64.decode(d.getString("raw"), Base64.DEFAULT), "application/octet-stream", 120000) : n.call(k, p, d.isNull("body") ? (k.equals("GET") ? null : new JSONObject()) : d.getJSONObject("body")); return "{\"status\":" + r.status + ",\"body\":" + r.json() + "}"; }
            case "seek": Seek.go(h); return null;
            case "open": return n.meet(d.getString("host"), d.optBoolean("fresh"));
            case "knock": return new JSONObject().put("number", n.knock(d.optString("name") + ", " + Hub.phone()));
            case "knocked": n.knocked(); return null;
            case "login": { String was = h.plain.getString("who", ""); n.login(d.getString("username"), d.getString("password")); String now = n.keep.get("aid") + "|" + n.keep.get("username"); if (!now.equals(was)) { if (h.photos) Gallery.of(h.c).forget(); m.serve.forget(); h.plain.edit().putString("who", now).remove("told").apply(); } Timer.plan(h.c); if (h.chat) { Ears.of(h).look(true); Line.start(m); } return null; }
            case "leave": if (h.meet) Hear.on(m, false); if (h.chat) { Line.stop(m); Ears.of(h).stop(); Ears.none(m); h.plain.edit().remove("since").remove("locks").apply(); } if (h.photos) Sync.of(h.c).stop(); Timer.stop(h.c); n.leave(); n.forget(); m.serve.forget(); h.plain.edit().putString("who", "").remove("rules").remove("told").apply(); android.webkit.CookieManager.getInstance().removeAllCookies(null); h.secret("pin", ""); return null;
            case "home": m.runOnUiThread(new Runnable() { public void run() { m.moveTaskToBack(true); } }); return null;
            case "page": m.startActivity(new Intent(m, Page.class).putExtra("path", d.getString("path"))); return null;
            case "secret": if (d.has("v")) h.secret("js." + d.getString("k").replaceAll("[^a-z]", ""), d.getString("v")); return new JSONObject().put("v", h.secret("js." + d.getString("k").replaceAll("[^a-z]", "")));
            case "bio": m.finger(id, d.optString("why"), d.optBoolean("soft")); return LATER;
            case "biokeep": h.secret("pin", d.getString("pin")); return null;
            case "sharetext": m.startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, d.getString("text")), null)); return null;
            case "sharedata": { File f = Give.fresh(m, d.getString("name")); FileOutputStream o = new FileOutputStream(f); try { o.write(Base64.decode(d.getString("data"), Base64.DEFAULT)); } finally { o.close(); } List<File> l = new ArrayList<File>(); l.add(f); send(l); return null; }
            case "share": { List<File> l = new ArrayList<File>(); JSONArray a = d.getJSONArray("items"); for (int i = 0; i < Math.min(50, a.length()); i++) { JSONObject x = a.getJSONObject(i); File f = Give.fresh(m, x.optString("n")); if (h.photos && !x.optString("p").isEmpty() && !x.optString("p").equals("0")) { Gallery.Pic p = Gallery.of(m).find(x.getString("p")); if (p == null) continue; copy(Gallery.of(m).open(p), f); } else if (!h.photos && !x.optString("path").isEmpty()) copy(new FileInputStream(Disk.of(h).in(x.getString("path"))), f); else Carry.of(h).down(x.getString("id"), f, null); l.add(f); } if (l.isEmpty()) throw new IOException("There is nothing to share."); send(l); return null; }
            default: return h.photos ? photos(id, op, d) : h.protect ? protect(id, op, d) : h.chat ? chat(op, d) : h.meet ? meet(op, d) : files(id, op, d);
        }
    }
    private static void copy(java.io.InputStream i, File f) throws IOException { FileOutputStream o = new FileOutputStream(f); try { Disk.pour(i, o); } finally { i.close(); o.close(); } }
    private void send(List<File> l) { Intent i; if (l.size() == 1) i = new Intent(Intent.ACTION_SEND).setType(Give.mime(l.get(0).getName())).putExtra(Intent.EXTRA_STREAM, Give.uri(m, l.get(0))); else { ArrayList<Uri> u = new ArrayList<Uri>(); for (File f : l) u.add(Give.uri(m, f)); i = new Intent(Intent.ACTION_SEND_MULTIPLE).setType("*/*").putParcelableArrayListExtra(Intent.EXTRA_STREAM, u); } ClipData c = null; for (File f : l) { if (c == null) c = ClipData.newRawUri("", Give.uri(m, f)); else c.addItem(new ClipData.Item(Give.uri(m, f))); } i.setClipData(c); i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION); m.startActivity(Intent.createChooser(i, null)); }

    private Object photos(final int id, String op, JSONObject d) throws Exception {
        final Gallery g = Gallery.of(m); Sync s = Sync.of(m);
        switch (op) {
            case "photos": { if (!g.may()) { if (h.plain.getBoolean("asked", false)) return new JSONObject().put("rows", new JSONArray()); h.plain.edit().putBoolean("asked", true).apply(); m.permit(Gallery.wants()); } g.scan(); StringBuilder b = new StringBuilder("{\"rows\":["); String c = ""; for (Gallery.Pic p : g.some("ORDER BY t DESC", 0)) { b.append(c).append("[\"").append(Gallery.ref(p)).append("\",").append(p.t).append(',').append(p.w).append(',').append(p.h).append(',').append(p.video ? 1 : 0).append(',').append(p.dur / 1000.0).append(',').append(p.size).append(',').append(JSONObject.quote(p.name)).append(',').append(JSONObject.quote(p.dir)).append(',').append(JSONObject.quote(p.box)).append(",\"").append(p.st).append("\"]"); c = ","; } return b.append("]}"); }
            case "settings": return new JSONObject().put("set", s.rules()).put("sync", s.state());
            case "set": { if (d.optBoolean("on") && !g.may()) { m.permit(Gallery.wants()); if (!g.may()) throw new IOException("Without your photos there is nothing to send. Allow them in the settings of the phone."); } JSONObject r = s.set(d); if (r.optBoolean("on")) Work.start(m); else s.stop(); h.tell("gallery", new JSONObject()); return r; }
            case "sync": Work.start(m); return null;
            case "stop": s.stop(); return null;
            case "dirs": { java.util.LinkedHashMap<String, long[]> k = new java.util.LinkedHashMap<String, long[]>(); for (Gallery.Pic p : g.some("ORDER BY t DESC", 0)) { long[] v = k.get(p.dir); if (v == null) k.put(p.dir, v = new long[2]); v[0]++; v[1] += p.size; } String off = String.valueOf(s.rules().optJSONArray("off")); JSONArray a = new JSONArray(); for (java.util.Map.Entry<String, long[]> e : k.entrySet()) a.put(new JSONObject().put("name", e.getKey()).put("n", e.getValue()[0]).put("size", e.getValue()[1]).put("off", off.contains(JSONObject.quote(e.getKey())))); return new JSONObject().put("dirs", a); }
            case "shas": { JSONObject o = new JSONObject(); JSONArray a = d.getJSONArray("ids"); for (int i = 0; i < a.length(); i++) { Gallery.Pic p = g.find(a.getString(i)); if (p == null) continue; try { o.put(a.getString(i), new JSONArray().put(s.sha(p)).put(p.size)); } catch (IOException e) { /* this one stays */ } } return o; }    // read again now: what is in the list may be old
            case "delete": { List<Uri> u = new ArrayList<Uri>(); JSONArray a = d.getJSONArray("ids"); for (int i = 0; i < a.length(); i++) { Gallery.Pic p = g.find(a.getString(i)); if (p != null) u.add(p.uri()); } if (u.isEmpty()) return null; if (Build.VERSION.SDK_INT >= 30) { m.sender(MediaStore.createDeleteRequest(m.getContentResolver(), u).getIntentSender()); g.scan(); return null; } int no = 0; for (Uri x : u) try { m.getContentResolver().delete(x, null, null); } catch (SecurityException e) { if (Build.VERSION.SDK_INT == 29 && e instanceof android.app.RecoverableSecurityException) { m.sender(((android.app.RecoverableSecurityException) e).getUserAction().getActionIntent().getIntentSender()); try { m.getContentResolver().delete(x, null, null); } catch (SecurityException y) { no++; } } else no++; } g.scan(); if (no > 0) throw new IOException(no + " stayed: the phone did not allow it."); return null; }
            case "save": Carry.of(h).gallery(d.getJSONArray("items")); return null;
        }
        throw new IOException("What?");
    }
    private Object meet(String op, final JSONObject d) throws Exception {
        switch (op) {
            case "allow": if (!m.may("RECORD_AUDIO")) m.permit(new String[]{"android.permission.RECORD_AUDIO"}); if (!m.may("RECORD_AUDIO")) throw new IOException("Without the microphone it cannot listen. Allow it in the settings of the phone."); return null;
            case "hear": final boolean on = d.optBoolean("on"); m.runOnUiThread(new Runnable() { public void run() { try { Hear.on(m, on); } catch (RuntimeException e) { /* behind another app: it listens while the screen is on */ } } }); return null;
        }
        throw new IOException("What?");
    }
    private Object chat(String op, final JSONObject d) throws Exception {
        final Ears e = Ears.of(h);
        switch (op) {
            case "ears": if (Build.VERSION.SDK_INT >= 33 && !h.plain.getBoolean("asked", false)) { h.plain.edit().putBoolean("asked", true).apply(); m.permit(new String[]{"android.permission.POST_NOTIFICATIONS"}); } e.look(Ears.front); Line.start(m); return null;
            case "alert": if (d.optBoolean("awake")) m.startActivity(new Intent(android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + m.getPackageName()))); if (d.has("hide")) h.plain.edit().putBoolean("hide", d.getBoolean("hide")).apply(); if (d.has("how")) { h.plain.edit().putString("how", d.getString("how")).apply(); if (d.getString("how").equals("line")) Line.start(m); else Line.stop(m); Timer.stop(m); Timer.plan(m); } return e.state();
            case "locks": { java.util.HashSet<String> s = new java.util.HashSet<String>(); JSONArray a = d.getJSONArray("ids"); for (int i = 0; i < a.length(); i++) s.add(a.getString(i)); h.plain.edit().putStringSet("locks", s).apply(); return null; }
            case "badge": if (d.optInt("n") == 0) Ears.none(m); return null;
            case "allow": { List<String> p = new ArrayList<String>(); if (!m.may("RECORD_AUDIO")) p.add("android.permission.RECORD_AUDIO"); if (d.optBoolean("video") && !m.may("CAMERA")) p.add("android.permission.CAMERA"); if (!p.isEmpty()) m.permit(p.toArray(new String[0])); return null; }
            case "incall": Line.call(m, d.optBoolean("on")); flag(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON, d.optBoolean("on")); if (!d.optBoolean("on") && Build.VERSION.SDK_INT >= 27) m.runOnUiThread(new Runnable() { public void run() { m.setShowWhenLocked(false); } }); return null;
            case "noshot": flag(android.view.WindowManager.LayoutParams.FLAG_SECURE, d.optBoolean("on")); return null;
            case "web": { Uri u = Uri.parse(d.getString("url")); if (!"https".equals(u.getScheme()) && !"http".equals(u.getScheme())) throw new IOException("That is not an address."); try { m.startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (android.content.ActivityNotFoundException x) { throw new IOException("No app on this phone opens that."); } return null; }
            case "given": { String s = m.text, w = m.where; m.text = m.where = ""; return new JSONObject().put("text", s).put("go", w); }
            case "where": if (!m.may("ACCESS_FINE_LOCATION") && !m.may("ACCESS_COARSE_LOCATION")) m.permit(new String[]{"android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION"}); return where();
            case "camera": if (!m.may("CAMERA")) m.permit(new String[]{"android.permission.CAMERA"}); if (!m.may("CAMERA")) throw new IOException("Without the camera there is no picture. Allow it in the settings of the phone."); return files(0, op, d);
            case "openfile": case "incoming": case "tobox": return files(0, op, d);
        }
        throw new IOException("What?");
    }
    private void flag(final int f, final boolean on) { m.runOnUiThread(new Runnable() { public void run() { if (on) m.getWindow().addFlags(f); else m.getWindow().clearFlags(f); } }); }
    private JSONObject where() throws Exception {
        if (!m.may("ACCESS_FINE_LOCATION") && !m.may("ACCESS_COARSE_LOCATION")) throw new IOException("Allow the place first, in the settings of the phone."); final android.location.LocationManager l = (android.location.LocationManager) m.getSystemService(android.content.Context.LOCATION_SERVICE); final android.location.Location[] best = {null}; final java.util.concurrent.CountDownLatch w = new java.util.concurrent.CountDownLatch(1);
        final android.location.LocationListener e = new android.location.LocationListener() { @Override public void onLocationChanged(android.location.Location x) { synchronized (best) { if (best[0] == null || x.getAccuracy() < best[0].getAccuracy()) best[0] = x; } if (x.getAccuracy() < 40) w.countDown(); } @Override public void onStatusChanged(String p, int s, android.os.Bundle b) { } @Override public void onProviderEnabled(String p) { } @Override public void onProviderDisabled(String p) { } };
        boolean any = false; for (String p : l.getProviders(true)) { if (p.equals("passive")) continue; try { l.requestLocationUpdates(p, 500, 0, e, android.os.Looper.getMainLooper()); any = true; } catch (RuntimeException x) { /* not this one */ } } if (!any) throw new IOException("The place is switched off on this phone.");
        try { w.await(12, java.util.concurrent.TimeUnit.SECONDS); } finally { l.removeUpdates(e); } android.location.Location x = best[0]; if (x == null) for (String p : l.getProviders(true)) try { android.location.Location y = l.getLastKnownLocation(p); if (y != null && System.currentTimeMillis() - y.getTime() < 600000 && (x == null || y.getAccuracy() < x.getAccuracy())) x = y; } catch (SecurityException z) { /* not this one */ } if (x == null) throw new IOException("The phone does not know where it is. Try it near a window or outside."); return new JSONObject().put("la", x.getLatitude()).put("lo", x.getLongitude()).put("near", Math.round(x.getAccuracy()));
    }
    private Object protect(final int id, String op, JSONObject d) throws Exception {
        switch (op) {
            case "guard": if (!d.optBoolean("on")) { Guard.stop(m); return Guard.state(h); } { Intent i = android.net.VpnService.prepare(m); if (i != null && m.result(i) != -1) throw new IOException("Without your yes the gate cannot be watched."); } if (Build.VERSION.SDK_INT >= 33 && !h.plain.getBoolean("asked", false)) { h.plain.edit().putBoolean("asked", true).apply(); m.permit(new String[]{"android.permission.POST_NOTIFICATIONS"}); } Guard.start(m, d.optBoolean("shut")); for (int i = 0; i < 30 && (Guard.one == null || !Guard.state(h).optBoolean("on")); i++) Thread.sleep(100); return Guard.state(h);
            case "guardstate": return Guard.state(h); case "log": return new JSONObject().put("rows", Guard.log());
            case "guardset": { JSONObject r = Guard.rules(h); boolean ads = d.optBoolean("ads") && !r.optBoolean("ads"); h.plain.edit().putString("guard", Net.join(r, d).toString()).apply(); if (ads && Guard.ads.size() == 0) Guard.fetch(h); Guard.changed(); return Guard.state(h); }
            case "listnow": Guard.fetch(h); return Guard.state(h);
            case "name": { String k = d.optBoolean("let") ? "let" : "mine", n = d.getString("name").toLowerCase().trim(); if (!n.matches("[a-z0-9_-]+(\\.[a-z0-9_-]+)+")) throw new IOException("That is not a name like example.com."); java.util.HashSet<String> s = new java.util.HashSet<String>(h.plain.getStringSet(k, new java.util.HashSet<String>())), o = new java.util.HashSet<String>(h.plain.getStringSet(k.equals("let") ? "mine" : "let", new java.util.HashSet<String>())); if (d.optBoolean("off")) s.remove(n); else { s.add(n); o.remove(n); } h.plain.edit().putStringSet(k, s).putStringSet(k.equals("let") ? "mine" : "let", o).apply(); Guard.changed(); return Guard.state(h); }
            case "names": { java.util.HashSet<String> s = new java.util.HashSet<String>(h.plain.getStringSet("mine", new java.util.HashSet<String>())); JSONArray a = d.getJSONArray("names"); for (int i = 0; i < Math.min(2000, a.length()); i++) if (!h.plain.getStringSet("let", new java.util.HashSet<String>()).contains(a.getString(i))) s.add(a.getString(i)); h.plain.edit().putStringSet("mine", s).apply(); Guard.changed(); return null; }
            case "openapps": { java.util.HashSet<String> s = new java.util.HashSet<String>(); if (d.has("apps")) { JSONArray a = d.getJSONArray("apps"); for (int i = 0; i < a.length(); i++) s.add(a.getString(i)); h.plain.edit().putStringSet("open", s).apply(); } return new JSONObject().put("apps", new JSONArray(h.plain.getStringSet("open", s))); }
            case "netcheck": return Look.net(h, null); case "phonecheck": return Look.phone(h); case "apps": return Look.apps(h); case "peek": { JSONObject r = Look.peek(d.getString("url")); JSONArray w = r.getJSONArray("way"); Guard.state(h); for (int i = 0; i < w.length(); i++) try { if (Guard.danger.has(new java.net.URL(w.getString(i)).getHost().toLowerCase())) r.put("listed", new java.net.URL(w.getString(i)).getHost()); } catch (java.net.MalformedURLException e) { /* not one */ } return r; }
            case "given": { String s = m.text, w = m.where; m.text = m.where = ""; return new JSONObject().put("text", s).put("go", w); }
            case "paste": { final String[] s = {""}; final java.util.concurrent.CountDownLatch l = new java.util.concurrent.CountDownLatch(1); m.runOnUiThread(new Runnable() { public void run() { ClipData c = ((android.content.ClipboardManager) m.getSystemService(android.content.Context.CLIPBOARD_SERVICE)).getPrimaryClip(); if (c != null && c.getItemCount() > 0) s[0] = String.valueOf(c.getItemAt(0).coerceToText(m)); l.countDown(); } }); l.await(); return new JSONObject().put("text", s[0]); }
            case "fix": m.startActivity(Look.fix(m, d.getString("k"))); return null;
            case "appopen": m.startActivity(new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + d.getString("pkg")))); return null;
            case "appgone": m.startActivity(new Intent(Intent.ACTION_DELETE, Uri.parse("package:" + d.getString("pkg")))); return null;
        }
        throw new IOException("What?");
    }
    private Object files(final int id, String op, JSONObject d) throws Exception {
        Disk k = Disk.of(h); Carry c = Carry.of(h);
        switch (op) {
            case "badge": if (d.optInt("n") == 0) ((android.app.NotificationManager) m.getSystemService(android.content.Context.NOTIFICATION_SERVICE)).cancelAll(); return null;
            case "grant": m.allFiles(); return null;
            case "incoming": return new JSONObject().put("files", m.given());
            case "incomingkeep": for (File f : m.given) copy(new FileInputStream(f), Disk.free(k.own(), f.getName())); m.given.clear(); return null;
            case "camera": { final File f = Give.fresh(m, "page.jpg"); f.createNewFile(); Uri u = Give.uri(m, f); Intent i = new Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, u); i.setClipData(ClipData.newRawUri("", u)); i.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION); boolean ok = m.result(i) == -1 && f.length() > 0; if (ok) Serve.shot(f); return new JSONObject().put("ok", ok); }
            case "openfile": { File f = Give.fresh(m, d.optString("name", "file")); if (!d.optString("path").isEmpty()) copy(new FileInputStream(k.in(d.getString("path"))), f); else c.down(d.getString("id"), f, null); view(f); return null; }
            case "tobox": { List<File> l = new ArrayList<File>(); if (d.optBoolean("incoming")) { l.addAll(m.given); m.given.clear(); } else { JSONArray a = d.getJSONArray("paths"); for (int i = 0; i < a.length(); i++) l.add(k.in(a.getString(i))); } if (l.isEmpty()) throw new IOException("There is nothing to send."); if (d.optBoolean("wait")) return new JSONObject().put("ids", c.upNow(l, d.getString("folder"))); c.up(l, d.getString("folder"), d.optBoolean("move")); return null; }
            case "frombox": { File to = d.optString("dir").isEmpty() ? k.own() : k.in(d.getString("dir")); c.down(d.getJSONArray("items"), to); return null; }
        }
        if (!k.may()) throw new IOException("This app may not see the files of the phone yet.");
        switch (op) {
            case "roots": return k.roots(); case "list": return k.list(d.getString("path")); case "mkdir": k.mkdir(d.getString("path"), d.getString("name")); return null; case "rename": k.rename(d.getString("path"), d.getString("name")); return null; case "copy": k.carry(d.getJSONArray("paths"), d.getString("to"), false); return null; case "move": k.carry(d.getJSONArray("paths"), d.getString("to"), true); return null;
            case "trash": k.trash(d.getJSONArray("paths")); return null; case "binlist": return k.bin(); case "binback": k.back(d.getString("id")); return null; case "binempty": k.empty(); return null; case "write": k.write(d.optString("path"), d.optString("name"), d.getString("data")); return null; case "zip": k.zip(d.getJSONArray("paths"), d.getString("to")); return null; case "unzip": k.unzip(d.getString("path")); return null;
            case "findfiles": return k.find(d.getString("q")); case "weigh": return k.weigh();
            case "vaultlist": locked(); return k.vaultList(); case "vaultin": k.vaultIn(d.getJSONArray("paths")); return null; case "vaultsee": locked(); view(k.vaultOut(d.getString("id"), null)); return null; case "vaultout": locked(); k.vaultOut(d.getString("id"), k.own()); return null; case "vaultdel": locked(); k.vaultDel(d.getString("id")); return null;
        }
        throw new IOException("What?");
    }
    /** The safe stays open for five minutes after the finger. */
    private void locked() throws IOException { if (android.os.SystemClock.elapsedRealtime() - m.opened > 300000 || m.opened == 0) throw new IOException("Open the safe with your finger first."); }
    private void view(File f) throws IOException { Uri u = Give.uri(m, f); try { m.startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(u, Give.mime(f.getName())).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)); } catch (android.content.ActivityNotFoundException e) { throw new IOException("No app on this phone opens that kind of file."); } }
}
