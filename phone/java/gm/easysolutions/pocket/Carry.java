package gm.easysolutions.pocket;

import android.net.Uri;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** Files between the phone and the box, one after the other, also while the app is not on the screen. */
final class Carry {
    private final Hub h; private final ExecutorService line = Executors.newSingleThreadExecutor(); private final AtomicInteger wait = new AtomicInteger(); private static Carry one; static synchronized Carry of(Hub h) { if (one == null) one = new Carry(h); return one; }
    private Carry(Hub h) { this.h = h; }
    private abstract class Load implements Runnable { final int no = (int) (System.nanoTime() & 0xfffffff); String name; long total; private long told; Load(String n, long t) { name = n; total = t; wait.incrementAndGet(); Work.start(h.c); tell("run", 0, ""); }
        void tell(String st, long done, String say) { long n = System.currentTimeMillis(); if (st.equals("run") && done > 0 && n - told < 350) return; told = n; try { h.tell("job", new JSONObject().put("id", no).put("name", name).put("total", total).put("done", done).put("state", st).put("say", say)); } catch (JSONException e) { /* never */ } Work.say(h.c, wait.get()); }
        abstract void go() throws IOException, JSONException;
        public void run() { try { for (int i = 0; ; i++) try { go(); break; } catch (Net.Off e) { if (i >= 20) throw e; try { Thread.sleep(6000); } catch (InterruptedException x) { throw e; } } tell("done", total, ""); } catch (IOException e) { tell("bad", 0, name + ": " + e.getMessage()); } catch (JSONException e) { tell("bad", 0, name + ": the box answered oddly."); } catch (RuntimeException e) { tell("bad", 0, name + ": " + e.getMessage()); } finally { if (wait.decrementAndGet() == 0) { h.main.postDelayed(new Runnable() { public void run() { if (wait.get() == 0) Work.stop(h.c); } }, 1500); } } } }

    private String up(final File f, String folder, final Load l) throws IOException, JSONException { JSONObject r = h.net.put(new Net.Source() { public InputStream open() throws IOException { return new FileInputStream(f); } }, f.length(), new JSONObject().put("name", f.getName()).put("folder", folder).put("mtime", f.lastModified() / 1000), new Net.Step() { public void at(long n) { if (l != null) l.tell("run", n, ""); } }); return r.getString("id"); }
    private void tree(File f, String folder, Load l) throws IOException, JSONException { if (!f.isDirectory()) { l.name = f.getName(); up(f, folder, l); return; } String d = Net.ok(h.net.call("POST", "/api/v1/files/folders", new JSONObject().put("parent", folder).put("name", f.getName()))).json().getJSONObject("folder").getString("id"); File[] in = f.listFiles(); if (in != null) for (File x : in) tree(x, d, l); }
    private static long weight(File f) { if (!f.isDirectory()) return f.length(); long n = 0; File[] in = f.listFiles(); if (in != null) for (File x : in) n += weight(x); return n; }
    void up(List<File> fs, final String folder, final boolean move) { for (final File f : fs) line.execute(new Load(f.getName(), weight(f)) { private boolean sent; void go() throws IOException, JSONException { if (f.isDirectory()) { if (sent) throw new Net.No("The line broke in the middle of a folder. Look which files are missing in the box.", 0, false); sent = true; } tree(f, folder, this); if (move) Disk.of(h).trash(new JSONArray().put(f.getPath())); } }); }
    JSONArray upNow(List<File> fs, String folder) throws IOException, JSONException { JSONArray a = new JSONArray(); for (File f : fs) a.put(up(f, folder, null)); return a; }

    /** From the box into a file. It gets its name only when it is complete. */
    void down(String id, File to, Load l) throws IOException { if (!id.matches("[0-9a-fA-F-]{32,36}")) throw new Net.No("That is not there.", 0, false); HttpURLConnection c = h.net.stream("/api/v1/files/files/" + id + "/content", null); try { if (c.getResponseCode() != 200) throw new Net.No("The box does not give it.", c.getResponseCode(), false); long size = c.getContentLengthLong(); if (l != null) l.total = Math.max(0, size); File p = new File(to.getPath() + ".part"); InputStream i = c.getInputStream(); OutputStream o = new FileOutputStream(p); long n = 0; try { byte[] b = new byte[131072]; int k; while ((k = i.read(b)) > 0) { o.write(b, 0, k); n += k; if (l != null) l.tell("run", n, ""); } } finally { o.close(); i.close(); } if (size >= 0 && n != size) { p.delete(); throw new IOException("The line broke."); } if (!p.renameTo(to)) { p.delete(); throw new IOException("It could not be saved."); } } finally { c.disconnect(); } }
    void down(JSONArray items, final File dir) throws JSONException { for (int i = 0; i < items.length(); i++) { final String id = items.getJSONArray(i).getString(0), n = Give.safe(items.getJSONArray(i).getString(1)); line.execute(new Load(n, 0) { void go() throws IOException { File t = Disk.free(dir, n); down(id, t, this); android.media.MediaScannerConnection.scanFile(h.c, new String[]{t.getPath()}, null, null); } }); } }
    /** Photos of the box back into the phone's gallery. */
    void gallery(JSONArray items) throws JSONException { for (int i = 0; i < items.length(); i++) { final String id = items.getJSONArray(i).getString(0), n = Give.safe(items.getJSONArray(i).getString(1)); final long t = items.getJSONArray(i).getLong(2); line.execute(new Load(n, 0) { void go() throws IOException { File f = Give.fresh(h.c, n); down(id, f, this); String m = Give.mime(n); boolean v = m.startsWith("video/"); android.content.ContentValues x = new android.content.ContentValues(); x.put("_display_name", n); x.put("mime_type", m); x.put("datetaken", t); Uri base = v ? android.provider.MediaStore.Video.Media.EXTERNAL_CONTENT_URI : android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI; if (android.os.Build.VERSION.SDK_INT >= 29) { x.put("relative_path", v ? "Movies/EHS Photos" : Gallery.where()); x.put("is_pending", 1); } Uri u = h.c.getContentResolver().insert(base, x); if (u == null) throw new IOException("The phone did not take it."); OutputStream o = h.c.getContentResolver().openOutputStream(u); InputStream in = new FileInputStream(f); try { Disk.pour(in, o); } finally { in.close(); o.close(); } if (android.os.Build.VERSION.SDK_INT >= 29) { x.clear(); x.put("is_pending", 0); h.c.getContentResolver().update(u, x, null, null); } f.delete(); } }); } }
}
