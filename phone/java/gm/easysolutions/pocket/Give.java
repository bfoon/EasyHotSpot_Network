package gm.easysolutions.pocket;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;

/** Files this app lends to another one (Share, the camera, a viewer). Only what was put into its "give" folder, and only with the permission that goes with the address. */
public class Give extends ContentProvider {
    static File room(Context c) { File f = new File(c.getCacheDir(), "give"); f.mkdirs(); return f; }
    /** A fresh folder inside for one thing, so names never clash. What is older than a day goes. */
    static File fresh(Context c, String name) { File[] old = room(c).listFiles(); if (old != null) for (File f : old) if (System.currentTimeMillis() - f.lastModified() > 86400000L) { File[] in = f.listFiles(); if (in != null) for (File x : in) x.delete(); f.delete(); } File d = new File(room(c), java.util.UUID.randomUUID().toString().substring(0, 8)); d.mkdirs(); return new File(d, safe(name)); }
    /** What comes out of the safe to be looked at. It is wiped when the person is back in this app. */
    static File lent(Context c, String name) { File d = new File(room(c), "5afe" + java.util.UUID.randomUUID().toString().substring(0, 4)); d.mkdirs(); return new File(d, safe(name)); }
    static void wipe(Context c) { File[] l = room(c).listFiles(); if (l != null) for (File d : l) if (d.getName().startsWith("5afe")) { File[] in = d.listFiles(); if (in != null) for (File x : in) x.delete(); d.delete(); } }
    static String safe(String n) { n = (n == null ? "" : n).replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_").trim(); while (n.startsWith(".")) n = n.substring(1); if (n.length() > 120) { int i = n.lastIndexOf('.'); String e = i > 0 && n.length() - i < 12 ? n.substring(i) : ""; n = n.substring(0, 110) + e; } return n.isEmpty() ? "file" : n; }
    static Uri uri(Context c, File f) { return new Uri.Builder().scheme("content").authority(c.getPackageName() + ".give").appendPath(f.getParentFile().getName()).appendPath(f.getName()).build(); }
    static String mime(String n) { int i = n.lastIndexOf('.'); String m = i < 0 ? null : MimeTypeMap.getSingleton().getMimeTypeFromExtension(n.substring(i + 1).toLowerCase()); return m == null ? "application/octet-stream" : m; }

    private File at(Uri u) throws FileNotFoundException { java.util.List<String> p = u.getPathSegments(); if (p.size() != 2 || !p.get(0).matches("[0-9a-f]{8}") || p.get(1).contains("/") || p.get(1).contains("..")) throw new FileNotFoundException(); File f = new File(new File(room(getContext()), p.get(0)), p.get(1)); return f; }
    @Override public boolean onCreate() { return true; }
    @Override public ParcelFileDescriptor openFile(Uri u, String mode) throws FileNotFoundException { return ParcelFileDescriptor.open(at(u), ParcelFileDescriptor.parseMode(mode)); }
    @Override public String getType(Uri u) { return mime(u.getLastPathSegment()); }
    @Override public Cursor query(Uri u, String[] want, String s, String[] a, String o) { try { File f = at(u); if (want == null) want = new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}; MatrixCursor c = new MatrixCursor(want); Object[] r = new Object[want.length]; for (int i = 0; i < want.length; i++) r[i] = OpenableColumns.DISPLAY_NAME.equals(want[i]) ? f.getName() : OpenableColumns.SIZE.equals(want[i]) ? (Object) f.length() : null; c.addRow(r); return c; } catch (FileNotFoundException e) { return null; } }
    @Override public Uri insert(Uri u, ContentValues v) { return null; }
    @Override public int delete(Uri u, String s, String[] a) { return 0; }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { return 0; }
}
