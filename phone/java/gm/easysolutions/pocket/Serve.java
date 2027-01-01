package gm.easysolutions.pocket;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.ThumbnailUtils;
import android.net.Uri;
import android.provider.MediaStore;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** What the screens load: themselves from inside the app, files and answers of the box, pictures of the phone. Nothing comes from anywhere else. */
final class Serve {
    static final String HOST = "app.ehs.internal", HOME = "https://" + HOST + "/"; private final Hub h; private final File seen; private static File shot;
    Serve(Hub h) { this.h = h; seen = new File(h.c.getCacheDir(), "seen"); seen.mkdirs(); }
    static void shot(File f) { shot = f; }
    private static WebResourceResponse say(int st, String type, InputStream in, Map<String, String> more) { Map<String, String> m = new HashMap<String, String>(); m.put("X-Content-Type-Options", "nosniff"); if (more != null) m.putAll(more); return new WebResourceResponse(type, type.startsWith("text/") || type.contains("json") || type.contains("script") ? "utf-8" : null, st, st < 300 ? "OK" : "No", m, in); }
    private static WebResourceResponse no(int st, boolean off) { Map<String, String> m = new HashMap<String, String>(); if (off) m.put("X-Off", "1"); return say(st, "application/json", new ByteArrayInputStream("{\"error\":\"It is not there.\"}".getBytes()), m); }

    WebResourceResponse answer(WebResourceRequest q) {
        Uri u = q.getUrl(); if (!HOST.equals(u.getHost())) return no(403, false); String p = u.getPath() == null ? "/" : u.getPath(), range = q.getRequestHeaders().get("Range"); if (range == null) range = q.getRequestHeaders().get("range");
        try { if (p.startsWith("/box/")) return box(u.toString().substring(HOME.length() + 3), range); if (p.startsWith("/phone/")) return phone(p.substring(7), u, range); return asset(p.equals("/") ? "index.html" : p.substring(1)); }
        catch (Net.Off e) { return no(503, true); } catch (IOException e) { return no(404, false); } catch (RuntimeException e) { return no(404, false); }
    }
    private WebResourceResponse asset(String p) throws IOException { if (p.contains("..")) return no(404, false); String t = p.endsWith(".js") ? "text/javascript" : p.endsWith(".css") ? "text/css" : p.endsWith(".html") ? "text/html" : p.endsWith(".png") ? "image/png" : p.endsWith(".webp") ? "image/webp" : "application/octet-stream"; Map<String, String> m = new HashMap<String, String>(); m.put("Cache-Control", "no-cache"); if (p.endsWith(".html")) m.put("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob: data:; font-src 'self' data: blob:; connect-src 'self' blob: data:; worker-src 'self' blob:; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"); return say(200, t, h.c.getAssets().open("web/" + p), m); }

    private WebResourceResponse box(String path, String range) throws IOException {
        if (!(path.startsWith("/api/v1/") || path.startsWith("/f/sign/") || path.startsWith("/files/flows/"))) return no(403, false); boolean small = path.contains("/thumb"); File k = small ? new File(seen, Net.sha((h.net.secretless() + path).getBytes("UTF-8")).substring(0, 40)) : null;
        if (small && k.length() > 0) { k.setLastModified(System.currentTimeMillis()); return say(200, "image/webp", new FileInputStream(k), age()); }
        final HttpURLConnection c = h.net.stream(path, range); int st = c.getResponseCode(); if (st >= 300 && st < 400) { c.disconnect(); return no(401, false); } String t = c.getContentType() == null ? "application/octet-stream" : c.getContentType().split(";")[0].trim(); if (t.equals("text/html") || t.contains("svg") && !path.contains("qr.svg")) t = "text/plain"; InputStream in = st >= 400 ? c.getErrorStream() : c.getInputStream(); if (in == null) in = new ByteArrayInputStream(new byte[0]);
        if (small && st == 200) { byte[] b = Net.all(in); File x = new File(seen, k.getName() + ".part" + Thread.currentThread().getId()); FileOutputStream o = new FileOutputStream(x); try { o.write(b); } finally { o.close(); } x.renameTo(k); return say(200, t, new ByteArrayInputStream(b), age()); }
        Map<String, String> m = new HashMap<String, String>(); for (String n : new String[]{"Content-Range", "Accept-Ranges", "Content-Length"}) if (c.getHeaderField(n) != null) m.put(n, c.getHeaderField(n)); return say(st, t, new FilterInputStream(in) { @Override public void close() throws IOException { try { super.close(); } finally { c.disconnect(); } } }, m);
    }
    private static Map<String, String> age() { Map<String, String> m = new HashMap<String, String>(); m.put("Cache-Control", "max-age=86400"); return m; }
    /** Small pictures seen before stay, up to 500 MB, so the timeline is there without the box. */
    void tidy() { File[] f = seen.listFiles(); if (f == null || f.length < 200) return; long all = 0; for (File x : f) all += x.length(); if (all < 500000000L) return; final Map<File, Long> t = new HashMap<File, Long>(); for (File x : f) t.put(x, x.lastModified()); Arrays.sort(f, new Comparator<File>() { public int compare(File a, File b) { return Long.compare(t.get(a), t.get(b)); } }); for (File x : f) { if (all < 400000000L) break; all -= x.length(); x.delete(); } }
    void forget() { File[] f = seen.listFiles(); if (f != null) for (File x : f) x.delete(); }

    private WebResourceResponse phone(String p, Uri u, String range) throws IOException {
        if (h.protect) return p.equals("icon") ? say(200, "image/png", new ByteArrayInputStream(Look.icon(h.c, u.getQueryParameter("p"))), age()) : no(404, false);
        if (p.equals("shot")) { if (shot == null) return no(404, false); return say(200, "image/jpeg", new FileInputStream(shot), null); }
        if (p.startsWith("thumb/") || p.startsWith("full/")) { if (!h.photos) return no(404, false); Gallery g = Gallery.of(h.c); Gallery.Pic x = g.find(p.substring(p.indexOf('/') + 1)); if (x == null) return no(404, false); if (p.startsWith("thumb/")) return say(200, "image/jpeg", new ByteArrayInputStream(g.thumb(x, 360)), age()); if (x.video) return part(h.c.getContentResolver().openInputStream(x.uri()), x.size, Give.mime(x.name), range); return say(200, "image/jpeg", new ByteArrayInputStream(g.fit(x, 2400, 90)), age()); }
        if (h.photos) return no(404, false); File f = Disk.of(h).in(u.getQueryParameter("p"));
        if (p.equals("small")) { Bitmap b; if (Give.mime(f.getName()).startsWith("video/")) b = ThumbnailUtils.createVideoThumbnail(f.getPath(), MediaStore.Video.Thumbnails.MINI_KIND); else { BitmapFactory.Options o = new BitmapFactory.Options(); o.inJustDecodeBounds = true; BitmapFactory.decodeFile(f.getPath(), o); int s = 1; while (Math.max(o.outWidth, o.outHeight) / (s * 2) >= 200) s *= 2; o = new BitmapFactory.Options(); o.inSampleSize = s; b = BitmapFactory.decodeFile(f.getPath(), o); } if (b == null) return no(404, false); return say(200, "image/jpeg", new ByteArrayInputStream(Gallery.jpg(Gallery.shrink(b, 200), 82)), age()); }
        if (p.equals("path")) { String t = Give.mime(f.getName()); if (!(t.startsWith("image/") && !t.contains("svg") || t.startsWith("video/") || t.startsWith("audio/") || t.equals("application/pdf"))) t = "text/plain"; return part(new FileInputStream(f), f.length(), t, range); } return no(404, false);
    }
    /** Films want to jump: "bytes=100-" */
    private static WebResourceResponse part(InputStream in, long size, String type, String range) throws IOException {
        if (in == null) return no(404, false); Map<String, String> m = new HashMap<String, String>(); m.put("Accept-Ranges", "bytes"); if (range == null || !range.matches("bytes=\\d+-\\d*") || size <= 0) { if (size > 0) m.put("Content-Length", "" + size); return say(200, type, in, m); }
        String[] s = range.substring(6).split("-", 2); long a = Long.parseLong(s[0]), z = s[1].isEmpty() ? size - 1 : Math.min(size - 1, Long.parseLong(s[1])); if (a > z) { in.close(); return no(416, false); } long k = a; while (k > 0) { long n = in.skip(k); if (n <= 0) break; k -= n; } final long most = z - a + 1; m.put("Content-Range", "bytes " + a + "-" + z + "/" + size); m.put("Content-Length", "" + most);
        return say(206, type, new FilterInputStream(in) { long left = most; @Override public int read() throws IOException { if (left <= 0) return -1; int b = super.read(); if (b >= 0) left--; return b; } @Override public int read(byte[] b, int o, int n) throws IOException { if (left <= 0) return -1; int k = super.read(b, o, (int) Math.min(n, left)); if (k > 0) left -= k; return k; } @Override public int available() throws IOException { return (int) Math.min(left, super.available()); } }, m);
    }
}
