package gm.easysolutions.pocket;

import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.StatFs;
import android.os.storage.StorageManager;
import android.os.storage.StorageVolume;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;

/** The files of this phone. */
final class Disk {
    private final Hub h; private static Disk one; static synchronized Disk of(Hub h) { if (one == null) one = new Disk(h); return one; }
    private Disk(Hub h) { this.h = h; }
    static final String BIN = ".ehs-bin", FROM = ".ehs-from"; static final class Bad extends IOException { Bad(String s) { super(s); } }

    boolean may() { return Build.VERSION.SDK_INT >= 30 ? Environment.isExternalStorageManager() : h.c.checkSelfPermission("android.permission.WRITE_EXTERNAL_STORAGE") == android.content.pm.PackageManager.PERMISSION_GRANTED; }
    List<File> tops() { List<File> l = new ArrayList<File>(); l.add(Environment.getExternalStorageDirectory()); if (Build.VERSION.SDK_INT >= 30) for (StorageVolume v : ((StorageManager) h.c.getSystemService(android.content.Context.STORAGE_SERVICE)).getStorageVolumes()) { File d = v.getDirectory(); if (d != null && !l.contains(d)) l.add(d); } else for (File f : h.c.getExternalFilesDirs(null)) if (f != null) { int i = f.getPath().indexOf("/Android/"); if (i > 0 && !l.contains(new File(f.getPath().substring(0, i)))) l.add(new File(f.getPath().substring(0, i))); } return l; }
    /** A path of the phone's storage, and nothing outside it. */
    File in(String p) throws IOException { if (p == null) throw new Bad("That is not there."); File f = new File(p).getCanonicalFile(); for (File t : tops()) { String r = t.getCanonicalPath(); if (f.getPath().equals(r) || f.getPath().startsWith(r + "/")) return f; } throw new Bad("That is not on this phone."); }
    private File top(File f) throws IOException { for (File t : tops()) if (f.getPath().startsWith(t.getCanonicalPath() + "/")) return t; throw new Bad("That is not on this phone."); }
    static String name(String n) throws Bad { n = n == null ? "" : n.trim(); if (n.isEmpty() || n.equals(".") || n.equals("..") || n.contains("/") || n.contains("\0") || n.length() > 200) throw new Bad("That name is not possible."); return n; }
    static File free(File d, String n) { File f = new File(d, n); if (!f.exists()) return f; int i = n.lastIndexOf('.'); String a = i > 0 ? n.substring(0, i) : n, e = i > 0 ? n.substring(i) : ""; for (int k = 2; ; k++) { f = new File(d, a + " (" + k + ")" + e); if (!f.exists()) return f; } }
    File own() { File f = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "EHS"); f.mkdirs(); return f; }
    private void seen(File f) { android.media.MediaScannerConnection.scanFile(h.c, new String[]{f.getPath()}, null, null); }

    JSONObject roots() throws JSONException { JSONArray a = new JSONArray(); int n = 0; for (File t : tops()) { StatFs s = new StatFs(t.getPath()); a.put(new JSONObject().put("path", t.getPath()).put("name", n++ == 0 ? "This phone" : "Memory card").put("free", s.getAvailableBytes()).put("total", s.getTotalBytes())); } String r = Environment.getExternalStorageDirectory().getPath(); String[][] P = {{"Camera", "/DCIM/Camera"}, {"Download", "/Download"}, {"Documents", "/Documents"}, {"Pictures", "/Pictures"}, {"WhatsApp", "/Android/media/com.whatsapp/WhatsApp/Media"}, {"Music", "/Music"}}; for (String[] p : P) { File f = new File(r + p[1]); String[] in = f.isDirectory() ? f.list() : null; if (in != null) a.put(new JSONObject().put("path", f.getPath()).put("name", p[0]).put("n", in.length)); } return new JSONObject().put("roots", a); }
    JSONObject list(String p) throws IOException, JSONException { File[] in = in(p).listFiles(); if (in == null) throw new Bad("Android does not show what is in this folder."); JSONArray d = new JSONArray(), f = new JSONArray(); for (File x : in) { if (x.getName().equals(BIN)) continue; if (x.isDirectory()) { String[] k = x.list(); d.put(new JSONArray().put(x.getName()).put(k == null ? 0 : k.length).put(x.lastModified())); } else f.put(new JSONArray().put(x.getName()).put(x.length()).put(x.lastModified())); } return new JSONObject().put("dirs", d).put("files", f); }
    void mkdir(String p, String n) throws IOException { File f = new File(in(p), name(n)); if (f.exists()) throw new Bad("That name is there already."); if (!f.mkdir()) throw new Bad("The folder could not be made here."); }
    void rename(String p, String n) throws IOException { File f = in(p), t = new File(f.getParentFile(), name(n)); if (t.exists() && !t.getCanonicalPath().equalsIgnoreCase(f.getPath())) throw new Bad("That name is there already."); if (!f.renameTo(t)) throw new Bad("It could not get that name."); seen(f); seen(t); }
    void carry(JSONArray ps, String to, boolean move) throws IOException, JSONException { File d = in(to); if (!d.isDirectory()) throw new Bad("That folder is gone."); for (int i = 0; i < ps.length(); i++) { File f = in(ps.getString(i)); if ((d.getPath() + "/").startsWith(f.getPath() + "/")) throw new Bad("A folder cannot go into itself."); if (move && f.getParentFile().equals(d)) continue; File t = free(d, f.getName()); if (move && f.renameTo(t)) { seen(f); seen(t); continue; } copy(f, t); if (move) drop(f); seen(t); } }
    private void copy(File f, File t) throws IOException { if (f.isDirectory()) { if (!t.mkdirs() && !t.isDirectory()) throw new Bad("There is no room there."); File[] in = f.listFiles(); if (in != null) for (File x : in) copy(x, new File(t, x.getName())); return; } InputStream i = new FileInputStream(f); File part = new File(t.getPath() + ".part"); try { OutputStream o = new FileOutputStream(part); try { pour(i, o); } finally { o.close(); } } catch (IOException e) { part.delete(); throw new Bad("It could not be copied. Is there enough room?"); } finally { i.close(); } if (part.length() != f.length() || !part.renameTo(t)) { part.delete(); throw new Bad("It could not be copied."); } t.setLastModified(f.lastModified()); }
    static void pour(InputStream i, OutputStream o) throws IOException { byte[] b = new byte[262144]; int n; while ((n = i.read(b)) > 0) o.write(b, 0, n); }
    private static void drop(File f) throws IOException { boolean link = !f.getCanonicalPath().equals(f.getAbsolutePath()); if (f.isDirectory() && !link) { File[] in = f.listFiles(); if (in != null) for (File x : in) drop(x); } f.delete(); }

    // ------------------------------------------------------------ the bin: on the same disk, so nothing is copied; for 30 days
    void trash(JSONArray ps) throws IOException, JSONException { for (int i = 0; i < ps.length(); i++) { File f = in(ps.getString(i)); for (File t : tops()) if (f.equals(t.getCanonicalFile())) throw new Bad("Not the whole storage."); File b = new File(new File(top(f), BIN), System.currentTimeMillis() + "-" + i); if (!b.mkdirs()) throw new Bad("The bin could not be opened."); File no = new File(b.getParentFile(), ".nomedia"); if (!no.exists()) no.createNewFile(); write(new File(b, FROM), f.getPath().getBytes("UTF-8")); if (!f.renameTo(new File(b, f.getName()))) { drop(b); throw new Bad(f.getName() + " could not be moved to the bin."); } seen(f); } }
    private static File inside(File b) { File[] l = b.listFiles(); if (l != null) for (File x : l) if (!x.getName().equals(FROM)) return x; return null; }
    JSONObject bin() throws JSONException { JSONArray a = new JSONArray(); for (File t : tops()) { File[] l = new File(t, BIN).listFiles(); if (l != null) for (File b : l) { if (!b.isDirectory()) continue; long at = Long.parseLong(b.getName().split("-")[0].replaceAll("[^0-9]", "0")); File f = inside(b); try { if (f == null || System.currentTimeMillis() - at > 30L * 86400000) { drop(b); continue; } } catch (IOException e) { continue; } a.put(new JSONArray().put(b.getPath()).put(f.getName()).put(f.isDirectory() ? 0 : f.length()).put(at)); } } return new JSONObject().put("rows", a); }
    void back(String id) throws IOException { File b = in(id), f = inside(b); if (!b.getParentFile().getName().equals(BIN) || f == null) throw new Bad("That is gone."); File to = new File(new String(Net.all(new FileInputStream(new File(b, FROM))), "UTF-8")); in(to.getPath()); to.getParentFile().mkdirs(); File t = free(to.getParentFile(), to.getName()); if (!f.renameTo(t)) throw new Bad("It could not go back."); drop(b); seen(t); }
    void empty() throws IOException { for (File t : tops()) { File[] l = new File(t, BIN).listFiles(); if (l != null) for (File b : l) if (b.isDirectory()) drop(b); } }

    static void write(File f, byte[] b) throws IOException { File p = new File(f.getPath() + ".part"); OutputStream o = new FileOutputStream(p); try { o.write(b); } finally { o.close(); } if (!p.renameTo(f)) { p.delete(); throw new Bad("It could not be saved."); } }
    void write(String path, String name, String data) throws IOException { byte[] b = Base64.decode(data, Base64.DEFAULT); File f = path.isEmpty() ? free(own(), Give.safe(name)) : in(path); write(f, b); seen(f); }

    // ------------------------------------------------------------ zip
    void zip(JSONArray ps, String to) throws IOException, JSONException { File f = in(ps.getString(0)), t = free(in(to), (ps.length() == 1 ? f.getName().replaceAll("\\.[^.]{1,5}$", "") : "Files") + ".zip"), part = new File(t.getPath() + ".part"); ZipOutputStream z = new ZipOutputStream(new BufferedOutputStream(new FileOutputStream(part))); try { for (int i = 0; i < ps.length(); i++) { File x = in(ps.getString(i)); add(z, x, x.getName()); } } catch (IOException e) { z.close(); part.delete(); throw e; } z.close(); if (!part.renameTo(t)) throw new Bad("It could not be saved."); }
    private void add(ZipOutputStream z, File f, String n) throws IOException { if (f.isDirectory()) { File[] in = f.listFiles(); if (in == null || in.length == 0) { z.putNextEntry(new ZipEntry(n + "/")); z.closeEntry(); } else for (File x : in) add(z, x, n + "/" + x.getName()); return; } ZipEntry e = new ZipEntry(n); e.setTime(f.lastModified()); z.putNextEntry(e); InputStream i = new FileInputStream(f); try { pour(i, z); } finally { i.close(); } z.closeEntry(); }
    void unzip(String p) throws IOException { File f = in(p), d = free(f.getParentFile(), f.getName().replaceAll("(?i)\\.zip$", "")); unpack(new BufferedInputStream(new FileInputStream(f)), d, new StatFs(f.getParent()).getAvailableBytes() - 200000000L); seen(d); }
    /** Names in a zip may point outside ("../../x"), and a small one may unpack to more than the phone holds. */
    static void unpack(InputStream in, File d, long room) throws IOException { String r = d.getCanonicalPath() + "/"; ZipInputStream z = new ZipInputStream(in); try { ZipEntry e; int n = 0; byte[] b = new byte[65536]; while ((e = z.getNextEntry()) != null) { if (++n > 50000) throw new Bad("There are too many files in it."); File t = new File(d, e.getName().replace('\\', '/')); if (!(t.getCanonicalPath() + "/").startsWith(r)) throw new Bad("This zip wants to write outside its folder. It was stopped."); if (e.isDirectory()) { t.mkdirs(); continue; } t.getParentFile().mkdirs(); OutputStream o = new FileOutputStream(t); try { int k; while ((k = z.read(b)) > 0) { room -= k; if (room < 0) throw new Bad("There is not enough room for what is in it."); o.write(b, 0, k); } } finally { o.close(); } } if (n == 0) throw new Bad("That is no zip, or it is damaged."); } finally { z.close(); } }

    // ------------------------------------------------------------ finding, and what fills the phone
    JSONObject find(String q) throws JSONException { String[] w = q.toLowerCase().trim().split("\\s+"); JSONArray a = new JSONArray(); long end = System.currentTimeMillis() + 8000; for (File t : tops()) { ArrayDeque<File> d = new ArrayDeque<File>(); d.add(t); while (!d.isEmpty() && a.length() < 200 && System.currentTimeMillis() < end) { File[] in = d.poll().listFiles(); if (in != null) for (File f : in) { String n = f.getName().toLowerCase(); if (n.startsWith(".")) continue; boolean ok = true; for (String x : w) if (!n.contains(x)) { ok = false; break; } if (ok) a.put(new JSONArray().put(f.getPath()).put(f.length()).put(f.lastModified()).put(f.isDirectory() ? 1 : 0)); if (f.isDirectory() && !f.getPath().endsWith("/Android/data") && !f.getPath().endsWith("/Android/obb")) d.add(f); } } } return new JSONObject().put("rows", a); }
    private static JSONArray row(File f) { return new JSONArray().put(f.getPath()).put(f.length()).put(f.lastModified()); }
    JSONObject weigh() throws JSONException {
        File top = Environment.getExternalStorageDirectory(); StatFs s = new StatFs(top.getPath()); Map<String, Long> w = new HashMap<String, Long>(); Map<Long, List<File>> by = new HashMap<Long, List<File>>(); List<File> big = new ArrayList<File>(), old = new ArrayList<File>(), apk = new ArrayList<File>(); long now = System.currentTimeMillis();
        ArrayDeque<Object[]> d = new ArrayDeque<Object[]>(); d.add(new Object[]{top, ""}); int n = 0; while (!d.isEmpty() && n < 400000) { Object[] q = d.poll(); File[] in = ((File) q[0]).listFiles(); if (in == null) continue; for (File f : in) { n++; String k = (String) q[1]; if (f.getName().equals(BIN)) continue; if (f.isDirectory()) { d.add(new Object[]{f, k.isEmpty() ? f.getName() : k}); continue; } long z = f.length(); String g = k.isEmpty() ? "Loose files" : k; w.put(g, (w.containsKey(g) ? w.get(g) : 0L) + z); String low = f.getName().toLowerCase(); if (low.endsWith(".apk")) { apk.add(f); continue; } if (z > 100000000L) big.add(f); if (k.equals("Download") && now - f.lastModified() > 90L * 86400000 && z > 200000) old.add(f); if (z > 300000) { List<File> l = by.get(z); if (l == null) by.put(z, l = new ArrayList<File>()); l.add(f); } } }
        JSONArray t = new JSONArray(), same = new JSONArray(); List<Map.Entry<String, Long>> e = new ArrayList<Map.Entry<String, Long>>(w.entrySet()); Collections.sort(e, new Comparator<Map.Entry<String, Long>>() { public int compare(Map.Entry<String, Long> a, Map.Entry<String, Long> b) { return Long.compare(b.getValue(), a.getValue()); } }); for (Map.Entry<String, Long> x : e) t.put(new JSONObject().put("name", x.getKey()).put("size", x.getValue()).put("path", x.getKey().equals("Loose files") ? top.getPath() : top.getPath() + "/" + x.getKey()));
        long end = now + 45000; for (List<File> l : by.values()) { if (l.size() < 2 || System.currentTimeMillis() > end) continue; Map<String, List<File>> g = new HashMap<String, List<File>>(); for (File f : l) { String k; try { k = hash(f, 65536); } catch (IOException x) { continue; } if (!g.containsKey(k)) g.put(k, new ArrayList<File>()); g.get(k).add(f); } for (List<File> m : g.values()) { if (m.size() < 2) continue; Map<String, List<File>> full = new HashMap<String, List<File>>(); for (File f : m) { String k; try { k = hash(f, Long.MAX_VALUE); } catch (IOException x) { continue; } if (!full.containsKey(k)) full.put(k, new ArrayList<File>()); full.get(k).add(f); } for (List<File> r : full.values()) if (r.size() > 1) { Collections.sort(r, new Comparator<File>() { public int compare(File a, File b) { return Long.compare(a.lastModified(), b.lastModified()); } }); JSONArray j = new JSONArray(); for (File f : r) j.put(row(f)); same.put(j); } } }
        return new JSONObject().put("free", s.getAvailableBytes()).put("total", s.getTotalBytes()).put("top", t).put("same", same).put("big", rows(big)).put("old", rows(old)).put("apk", rows(apk));
    }
    private static JSONArray rows(List<File> l) { Collections.sort(l, new Comparator<File>() { public int compare(File a, File b) { return Long.compare(b.length(), a.length()); } }); JSONArray a = new JSONArray(); for (File f : l.subList(0, Math.min(300, l.size()))) a.put(row(f)); return a; }
    private static String hash(File f, long most) throws IOException { try { MessageDigest d = MessageDigest.getInstance("SHA-256"); InputStream i = new FileInputStream(f); byte[] b = new byte[65536]; int n; try { while (most > 0 && (n = i.read(b, 0, (int) Math.min(b.length, most))) > 0) { d.update(b, 0, n); most -= n; } } finally { i.close(); } return Net.hexOf(d); } catch (java.security.NoSuchAlgorithmException e) { throw new IOException(e); } }

    // ------------------------------------------------------------ the safe
    private File safe() { File f = new File(h.c.getFilesDir(), "safe"); f.mkdirs(); return f; }
    private byte[] key() { String k = h.secret("safe"); if (k.isEmpty()) { if (safe().list() != null && safe().list().length > 0) throw new IllegalStateException("The key of the safe is gone."); k = Base64.encodeToString(Seal.newKey(), Base64.NO_WRAP); h.secret("safe", k); } return Base64.decode(k, Base64.NO_WRAP); }
    void vaultIn(JSONArray ps) throws IOException, JSONException { byte[] k = key(); for (int i = 0; i < ps.length(); i++) { File f = in(ps.getString(i)); if (f.isDirectory()) throw new Bad("Pack the folder as a zip first."); String id = System.currentTimeMillis() + "-" + i; File t = new File(safe(), id + ".part"), ok = new File(safe(), id); InputStream r = new FileInputStream(f); OutputStream o = new BufferedOutputStream(new FileOutputStream(t)); try { Seal.shut(r, o, k); } finally { r.close(); o.close(); } String had = hash(f, Long.MAX_VALUE); final MessageDigest d; try { d = MessageDigest.getInstance("SHA-256"); } catch (Exception e) { throw new IOException(e); } InputStream c = new BufferedInputStream(new FileInputStream(t)); try { Seal.open(c, new OutputStream() { public void write(int b) { d.update((byte) b); } public void write(byte[] b, int s, int n) { d.update(b, s, n); } }, k); } finally { c.close(); } if (!had.equals(Net.hexOf(d))) { t.delete(); throw new Bad("It could not be sealed. Your file is where it was."); } JSONObject n = names(); n.put(id, new JSONArray().put(f.getName()).put(f.length())); h.secret("names", n.toString()); if (!t.renameTo(ok)) throw new Bad("It could not be sealed. Your file is where it was."); f.delete(); seen(f); } }
    private JSONObject names() throws JSONException { String s = h.secret("names"); return new JSONObject(s.isEmpty() ? "{}" : s); }
    JSONObject vaultList() throws JSONException { JSONArray a = new JSONArray(); JSONObject n = names(); String[] l = safe().list(); if (l != null) { Arrays.sort(l); for (String id : l) if (n.has(id)) a.put(new JSONArray().put(id).put(n.getJSONArray(id).getString(0)).put(n.getJSONArray(id).getLong(1))); } return new JSONObject().put("rows", a); }
    File vaultOut(String id, File to) throws IOException, JSONException { if (!id.matches("\\d+-\\d+")) throw new Bad("That is gone."); String n = Give.safe(names().getJSONArray(id).getString(0)); File f = to == null ? Give.lent(h.c, n) : free(to, n); InputStream i = new BufferedInputStream(new FileInputStream(new File(safe(), id))); OutputStream o = new BufferedOutputStream(new FileOutputStream(f)); try { Seal.open(i, o, key()); } catch (IOException e) { o.close(); f.delete(); throw e; } finally { i.close(); o.close(); } if (to != null) { seen(f); vaultDel(id); } return f; }
    void vaultDel(String id) throws JSONException { if (!id.matches("\\d+-\\d+")) return; new File(safe(), id).delete(); JSONObject n = names(); n.remove(id); h.secret("names", n.toString()); }
}
