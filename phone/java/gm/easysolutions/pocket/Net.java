package gm.easysolutions.pocket;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.NoRouteToHostException;
import java.net.URL;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Iterator;
import java.util.List;
import java.util.Map;

import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSession;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * The way to the box. Near: its address on this network, where only the certificate it showed the first time is good. Away: its TapTap address, with the usual
 * public certificates and this phone's own key. Nothing of Android is in here, so it is tested on a computer against a real box (phone/test).
 */
final class Net {
    /** What is remembered. On the phone it is sealed with a key of the phone's keystore. */
    interface Keep { String get(String k); void put(String k, String v); }
    interface Ear { void line(String line); }

    static final class Res { int status; byte[] body = new byte[0]; HttpURLConnection raw; JSONObject json() { try { return new JSONObject(new String(body, "UTF-8")); } catch (Exception e) { return new JSONObject(); } } }
    static class Off extends IOException { Off() { super("Your box does not answer."); } }
    static final class No extends IOException { final boolean changed; final int status; No(String s, int status, boolean changed) { super(s); this.status = status; this.changed = changed; } }

    final Keep keep; final String agent; Ear ear; private String line = "off"; private long fine, soft; private final Object turn = new Object();
    Net(Keep keep, String agent) { this.keep = keep; this.agent = agent; }

    private String g(String k) { String v = keep.get(k); return v == null ? "" : v; }
    String near() { return g("near"); }
    String away() { return g("away"); }
    String line() { return line; }
    /** Whose box it is, for names of things kept on the phone. Nothing secret. */
    String secretless() { return g("aid") + "|" + g("username") + "|"; }
    boolean known() { return !near().isEmpty() || !away().isEmpty(); }
    boolean in() { return !g("user").isEmpty() && !g("c.ehs_session").isEmpty(); }

    // ------------------------------------------------------------ one request
    private static String hex(byte[] b) { StringBuilder s = new StringBuilder(); for (byte x : b) s.append(Character.forDigit((x >> 4) & 15, 16)).append(Character.forDigit(x & 15, 16)); return s.toString(); }
    static String sha(byte[] b) { try { return hex(MessageDigest.getInstance("SHA-256").digest(b)); } catch (Exception e) { throw new IllegalStateException(e); } }
    static String hexOf(MessageDigest d) { return hex(d.digest()); }

    private static final class Pin implements X509TrustManager {
        final String want; String seen = ""; Pin(String want) { this.want = want; }
        public void checkClientTrusted(X509Certificate[] c, String a) throws CertificateException { throw new CertificateException("no"); }
        public void checkServerTrusted(X509Certificate[] c, String a) throws CertificateException { seen = sha(c[0].getEncoded()); if (want != null && !want.equals(seen)) throw new CertificateException("Another certificate"); }
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    }
    private static void pin(HttpURLConnection c, Pin p) throws IOException {
        if (!(c instanceof HttpsURLConnection)) return;
        try { SSLContext x = SSLContext.getInstance("TLS"); x.init(null, new TrustManager[]{p}, new SecureRandom()); ((HttpsURLConnection) c).setSSLSocketFactory(x.getSocketFactory()); } catch (Exception e) { throw new IOException(e); }
        ((HttpsURLConnection) c).setHostnameVerifier(new HostnameVerifier() { public boolean verify(String h, SSLSession s) { return true; } });   // the certificate itself was compared
    }
    /** The secret of this phone for the door goes to the TapTap address only. */
    String cookies(boolean far) {
        StringBuilder s = new StringBuilder(); for (String k : new String[]{"ehs_session", "ehs_csrf"}) if (!g("c." + k).isEmpty()) s.append(k).append('=').append(g("c." + k)).append("; ");
        if (far) { if (!g("door").isEmpty()) s.append("__Host-ehs_door=").append(g("door")).append("; "); if (!g("knock").isEmpty()) s.append("__Host-ehs_knock=").append(g("knock")).append("; "); }
        return s.length() > 2 ? s.substring(0, s.length() - 2) : "";
    }
    private void taste(HttpURLConnection c, boolean far) {
        for (Map.Entry<String, List<String>> h : c.getHeaderFields().entrySet()) { if (h.getKey() == null || !h.getKey().equalsIgnoreCase("Set-Cookie")) continue; for (String v : h.getValue()) { String p = v.split(";", 2)[0]; int i = p.indexOf('='); if (i < 1) continue; String n = p.substring(0, i).trim(), x = p.substring(i + 1).trim(); if (x.equals("\"\"")) x = ""; if (n.equals("ehs_session") || n.equals("ehs_csrf")) keep.put("c." + n, x); else if (far && n.equals("__Host-ehs_door") && !x.isEmpty()) keep.put("door", x); else if (far && n.equals("__Host-ehs_knock")) keep.put("knock", x); } }
    }
    private HttpURLConnection open(String base, String method, String path, int connect, int read) throws IOException {
        boolean far = base.equals(away()); HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection(); if (!far && !g("pin").isEmpty()) pin(c, new Pin(g("pin"))); c.setInstanceFollowRedirects(false); c.setConnectTimeout(connect); c.setReadTimeout(read); c.setRequestMethod(method); c.setRequestProperty("User-Agent", agent); c.setRequestProperty("Accept", "application/json"); String k = cookies(far); if (!k.isEmpty()) c.setRequestProperty("Cookie", k);
        if (!method.equals("GET") && !method.equals("HEAD")) { c.setRequestProperty("X-CSRFToken", g("c.ehs_csrf")); c.setRequestProperty("Referer", base + "/"); } return c;
    }
    static byte[] all(InputStream in) throws IOException { ByteArrayOutputStream o = new ByteArrayOutputStream(); byte[] b = new byte[16384]; int n; if (in != null) try { while ((n = in.read(b)) > 0) o.write(b, 0, n); } finally { in.close(); } return o.toByteArray(); }
    private Res done(HttpURLConnection c, String base) throws IOException { Res r = new Res(); r.status = c.getResponseCode(); taste(c, base.equals(away())); r.body = all(r.status >= 400 ? c.getErrorStream() : c.getInputStream()); return r; }
    private static void send(HttpURLConnection c, String type, byte[] b, int off, int n) throws IOException { c.setDoOutput(true); c.setRequestProperty("Content-Type", type); c.setFixedLengthStreamingMode(n); OutputStream o = c.getOutputStream(); try { o.write(b, off, n); } finally { o.close(); } }

    // ------------------------------------------------------------ near, away, or off
    private void set(String l) { if (!l.equals(line)) { line = l; if (ear != null) ear.line(l); } }
    /** Another network, or the phone woke up: look again at the next question. */
    void again() { fine = 0; soft = 0; }
    private int probe(String base, int connect, int read) {            // 1 yes, 0 late, -1 no
        try { HttpURLConnection c = open(base, "GET", "/api/v1/desktop/hello", connect, read); Res r = done(c, base); if (r.status != 200) return -1; JSONObject j = r.json(); String a = g("aid"); if (!"easyhotspot".equals(j.optString("app")) || (!a.isEmpty() && !j.optString("aid").isEmpty() && !a.equals(j.optString("aid")))) return -1; return 1; }
        catch (ConnectException e) { return -1; } catch (NoRouteToHostException e) { return -1; } catch (UnknownHostException e) { return -1; } catch (java.net.SocketTimeoutException e) { return String.valueOf(e.getMessage()).contains("onnect") ? -1 : 0; } catch (IOException e) { return -1; }
    }
    /** Where the box answers now → its address. A busy box that answers late is not gone: that takes two misses. */
    String base() throws Off {
        synchronized (turn) {
            long now = System.nanoTime() / 1000000; if (fine > 0 && now - fine < 20000 && !line.equals("off")) return line.equals("near") ? near() : away(); if (line.equals("off") && fine < 0 && now + fine < 4000) throw new Off();
            int n = near().isEmpty() ? -1 : probe(near(), 3000, 9000); if (n == 1) { fine = now; soft = 0; set("near"); return near(); } if (n == 0 && line.equals("near") && soft++ == 0) return near();
            if (!away().isEmpty() && !g("door").isEmpty() && probe(away(), 8000, 15000) == 1) { fine = System.nanoTime() / 1000000; soft = 0; set("away"); return away(); }
            fine = -now; set("off"); throw new Off();
        }
    }
    private void good() { if (!line.equals("off")) fine = System.nanoTime() / 1000000; }

    Res call(String method, String path, JSONObject body) throws IOException { try { return bytes(method, path, body == null ? null : body.toString().getBytes("UTF-8"), "application/json", 90000); } catch (java.io.UnsupportedEncodingException e) { throw new IOException(e); } }
    Res bytes(String method, String path, byte[] body, String type, int read) throws IOException { return part(method, path, body, 0, body == null ? 0 : body.length, type, read); }
    Res part(String method, String path, byte[] body, int off, int n, String type, int read) throws IOException {
        String b = base(); try { HttpURLConnection c = open(b, method, path, 8000, read); if (body != null) send(c, type, body, off, n); Res r = done(c, b); good(); return r; }
        catch (IOException e) { again(); if (method.equals("GET")) { String q = base(); HttpURLConnection c = open(q, method, path, 8000, read); Res r = done(c, q); good(); return r; } base(); throw e; }
    }
    /** A body that streams: photos, videos. The caller reads and closes it. */
    HttpURLConnection stream(String path, String range) throws IOException { String b = base(); try { return stream(b, path, range); } catch (IOException e) { again(); return stream(base(), path, range); } }
    private HttpURLConnection stream(String b, String path, String range) throws IOException { HttpURLConnection c = open(b, "GET", path, 8000, 60000); c.setRequestProperty("Accept", "*/*"); c.setRequestProperty("Accept-Encoding", "identity"); if (range != null) c.setRequestProperty("Range", range); c.getResponseCode(); good(); return c; }
    /** What the box answered, in words that say what to do. */
    static String said(Res r) { String e = r.json().optString("error"); if (e.equals("module_off")) return "The file server is switched off on this box. An admin switches it on under System, Modules."; if (!e.isEmpty()) return e; if (r.status == 401 || r.status == 302) return "Sign in again."; if (r.status >= 502 && r.status <= 504) return "The box is starting or repairing itself. Try again in a minute."; return "The box could not do that (" + r.status + ")."; }
    static Res ok(Res r) throws No { if (r.status >= 300) throw new No(said(r), r.status, false); return r; }
    static String enc(String s) { try { return URLEncoder.encode(s, "UTF-8"); } catch (Exception e) { return s; } }

    // ------------------------------------------------------------ the first time: which box
    private static String clean(String h) { h = h.trim().replaceAll("^[a-zA-Z]+://", "").replaceAll("/.*$", ""); return h.matches("[A-Za-z0-9.\\-]{1,200}(:\\d{1,5})?") || h.matches("\\[[0-9a-fA-F:]+\\](:\\d{1,5})?") ? h : ""; }
    /** → {name, door, away}. fresh: the person said that the box was installed again. */
    JSONObject meet(String host, boolean fresh) throws IOException, JSONException {
        host = clean(host); if (host.isEmpty()) throw new No("That is not an address.", 0, false); String b = "https://" + host; JSONObject out = new JSONObject();
        try { HttpURLConnection c = (HttpURLConnection) new URL(b + "/api/v1/desktop/hello").openConnection(); c.setConnectTimeout(6000); c.setReadTimeout(12000); c.setInstanceFollowRedirects(false); c.setRequestProperty("User-Agent", agent); c.setRequestProperty("Accept", "application/json"); int st = c.getResponseCode(); String t = new String(all(st >= 400 ? c.getErrorStream() : c.getInputStream()), "UTF-8");      // a public certificate: its TapTap address
            if (st == 401 && t.contains("has no key")) { if (!b.equals(away())) { forget(); keep.put("away", b); } again(); if (!g("door").isEmpty() && probe(b, 8000, 15000) == 1) return out.put("name", g("name")).put("away", true).put("door", false); return out.put("name", "Your box").put("away", true).put("door", true); }
            if (st == 200 && t.contains("easyhotspot")) return take(new JSONObject(t), b, "", fresh); } catch (javax.net.ssl.SSLException e) { /* its own certificate: below */ } catch (IOException e) { /* below */ }
        Pin p = new Pin(null); JSONObject j = null; String use = b;
        try { HttpURLConnection c = (HttpURLConnection) new URL(b + "/api/v1/desktop/hello").openConnection(); pin(c, p); c.setConnectTimeout(5000); c.setReadTimeout(12000); c.setRequestProperty("User-Agent", agent); if (c.getResponseCode() == 200) j = new JSONObject(new String(all(c.getInputStream()), "UTF-8")); } catch (Exception e) { /* no https there */ }
        if (j == null) try { HttpURLConnection c = (HttpURLConnection) new URL("http://" + host + "/api/v1/desktop/hello").openConnection(); c.setConnectTimeout(5000); c.setReadTimeout(12000); c.setInstanceFollowRedirects(false); c.setRequestProperty("User-Agent", agent); if (c.getResponseCode() == 200) { j = new JSONObject(new String(all(c.getInputStream()), "UTF-8")); use = "http://" + host; } } catch (Exception e) { /* nobody */ }
        if (j == null || !"easyhotspot".equals(j.optString("app"))) throw new No("No EasyHotSpot box answers there.", 0, false);
        if (j.optBoolean("new")) throw new No("This box is new. Open it in a browser first and finish its first steps.", 0, false);
        if (use.startsWith("http:") && j.optBoolean("https")) throw new No("The safe line of this box does not answer. Try again in a minute.", 0, false);      // never a password without it
        if (!p.seen.isEmpty() && !j.optString("fp").isEmpty() && !p.seen.equals(j.optString("fp"))) throw new No("Somebody stands between this phone and the box. Do not sign in on this network.", 0, false);
        return take(j, use, p.seen, fresh);
    }
    private JSONObject take(JSONObject j, String b, String fp, boolean fresh) throws IOException, JSONException {
        String aid = j.optString("aid"), had = g("aid"); boolean same = !aid.isEmpty() && aid.equals(had); if (!fresh && !g("pin").isEmpty() && !g("pin").equals(fp) && (same || b.equals(near()))) throw new No("Another certificate answers there.", 0, true);
        if (!same && !(had.isEmpty() && !away().isEmpty() && near().isEmpty())) forget(); keep.put("near", b); keep.put("pin", fp); keep.put("aid", aid); keep.put("name", j.optString("name")); again(); return new JSONObject().put("name", j.optString("name")).put("door", false).put("away", false);
    }
    /** The box was seen on this network under another address. */
    void moved(String aid, String from, String fp) { if (!aid.isEmpty() && aid.equals(g("aid")) && (g("pin").equals(fp) || g("pin").isEmpty()) && !fp.isEmpty()) { String b = "https://" + from; if (!b.equals(near())) { keep.put("near", b); keep.put("pin", fp); again(); } } }
    void forget() { for (String k : new String[]{"near", "pin", "aid", "name", "away", "door", "knock", "user", "username", "c.ehs_session", "c.ehs_csrf", "until"}) keep.put(k, ""); line = "off"; again(); }

    private Res form(String base, String path, String... kv) throws IOException { StringBuilder s = new StringBuilder(); for (int i = 0; i < kv.length; i += 2) s.append(i > 0 ? "&" : "").append(enc(kv[i])).append('=').append(enc(kv[i + 1])); byte[] b = s.toString().getBytes("UTF-8"); HttpURLConnection c = open(base, "POST", path, 8000, 30000); send(c, "application/x-www-form-urlencoded", b, 0, b.length); return done(c, base); }
    /** Knock at the door → the number to tell somebody at the box */
    int knock(String name) throws IOException { done(open(away(), "GET", "/outside/door/", 8000, 20000), away()); Res r = form(away(), "/outside/door/knock/", "name", name); ok(r); return r.json().optInt("number"); }
    void knocked() throws IOException { for (int i = 0; i < 110; i++) { try { Thread.sleep(2000); } catch (InterruptedException e) { throw new IOException("Stopped."); } Res r; try { r = form(away(), "/outside/door/wait/"); } catch (IOException e) { continue; } JSONObject j = r.json(); if (j.optBoolean("in")) { again(); return; } String s = j.optString("state"); if (s.equals("no")) throw new No("They did not let you in.", 0, false); if (s.equals("gone")) break; } throw new No("Nobody came to the door. Knock again.", 0, false); }

    private void lost(String why, int status) throws No { keep.put("c.ehs_session", ""); throw new No(why, status, false); }
    void login(String username, String password) throws IOException, JSONException {
        Res r = call("POST", "/api/v1/desktop/login", new JSONObject().put("username", username).put("password", password)); ok(r); String e = r.json().optString("enter"); if (!e.startsWith("/desktop/enter/")) throw new No("The box answered oddly.", 0, false); keep.put("c.ehs_session", ""); bytes("GET", e, null, null, 30000); if (g("c.ehs_session").isEmpty()) throw new No("The box did not let this phone in.", 0, false);
        Res q = call("GET", "/api/v1/pocket/hello", null); if (q.status == 404 && q.json().optString("error").isEmpty()) lost("Your password is right. But this box does not have the part for this app yet. Open System, Updates on the box, install the newest update, and sign in again.", 404); if (q.status == 500) lost("Your password is right. But the part for this app has a fault on the box (500). Install the newest update under System, Updates, and sign in again.", 500);
        JSONObject h = ok(q).json(); keep.put("username", username); keep.put("user", h.getJSONObject("user").optString("name", username)); if (!h.getJSONObject("box").optString("name").isEmpty()) keep.put("name", h.getJSONObject("box").optString("name"));
        JSONObject x = h.getJSONObject("box"); if (g("aid").isEmpty()) { keep.put("aid", x.optString("aid")); if (near().isEmpty()) keep.put("pin", x.optString("fp")); } key("phone");
    }
    /** At the box: this phone's own key for the way through TapTap. Renewed by itself. */
    void key(String name) { try { if (!line.equals("near") && !(line.equals("away") && g("until").isEmpty())) return; Res r = form(base(), "/api/v1/desktop/away", "name", name, "have", g("door")); JSONObject j = r.json(); if (r.status == 200 && j.optString("url").startsWith("https://")) { keep.put("away", j.optString("url")); keep.put("door", j.optString("key")); keep.put("until", j.optString("until")); } } catch (IOException e) { /* the next time */ } }
    void leave() { try { if (!g("door").isEmpty()) form(base(), "/api/v1/desktop/away", "drop", g("door")); } catch (IOException e) { /* it ends by itself */ } try { form(base(), "/logout/"); } catch (IOException e) { /* the same */ } for (String k : new String[]{"c.ehs_session", "c.ehs_csrf", "user", "door", "until"}) keep.put(k, ""); }

    // ------------------------------------------------------------ files go up in pieces, and go on where they broke off
    interface Source { InputStream open() throws IOException; }
    interface Step { void at(long done) throws IOException; }
    JSONObject put(Source src, long size, JSONObject meta, Step step) throws IOException, JSONException {
        Res r = ok(call("POST", "/api/v1/files/uploads", meta.put("size", size))); String id = r.json().getJSONObject("upload").getString("id"); if (size == 0) return r.json().getJSONObject("file");
        long at = 0; int bad = 0; byte[] buf = null;
        while (at < size) {
            InputStream in = src.open();
            try { long skip = at; while (skip > 0) { long k = in.skip(skip); if (k <= 0) { if (in.read() < 0) throw new No("The file changed meanwhile.", 0, false); k = 1; } skip -= k; }
                while (at < size) { int n = "near".equals(line) ? 4194304 : 786432; if (buf == null || buf.length < n) buf = new byte[n]; int have = 0, k; while (have < n && (k = in.read(buf, have, n - have)) > 0) have += k; if (have == 0) throw new No("The file changed meanwhile.", 0, false); if (at + have > size) throw new No("The file changed meanwhile.", 0, false); if (step != null) step.at(at); ok(part("PUT", "/api/v1/files/uploads/" + id + "?offset=" + at, buf, 0, have, "application/octet-stream", 120000)); at += have; bad = 0; } }
            catch (No e) { throw e; } catch (IOException e) { if (++bad > 6) throw e; try { Thread.sleep(1500L * bad); } catch (InterruptedException x) { throw e; } at = ok(call("GET", "/api/v1/files/uploads/" + id, null)).json().getJSONObject("upload").getLong("received"); } finally { in.close(); }
        }
        if (step != null) step.at(size); for (int i = 0; i < 400; i++) { r = ok(call("POST", "/api/v1/files/uploads/" + id + "/finish", new JSONObject())); JSONObject j = r.json(); if (!"processing".equals(j.getJSONObject("upload").optString("state"))) { if (j.isNull("file")) throw new No("The box did not keep the file.", 0, false); return j.getJSONObject("file"); } try { Thread.sleep(2000); } catch (InterruptedException e) { throw new IOException("Stopped."); } } throw new IOException("The box takes too long.");
    }
    static JSONObject join(JSONObject a, JSONObject b) throws JSONException { for (Iterator<String> i = b.keys(); i.hasNext(); ) { String k = i.next(); a.put(k, b.get(k)); } return a; }
}
