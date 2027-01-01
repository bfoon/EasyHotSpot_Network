package gm.easysolutions.pocket;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.graphics.Bitmap;
import android.graphics.ImageDecoder;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Size;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** The photos of this phone, and what became of each one: waiting, a small copy in the box, in the box. */
final class Gallery extends SQLiteOpenHelper {
    static final class Pic { long id, t, dur, size; int w, h; boolean video, small; String name = "", dir = "", sha = "", box = "", st = ""; int tries; Uri uri() { return ContentUris.withAppendedId(video ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI : MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id); } String key() { return dir + "/" + name + "|" + t / 1000; } }
    private final Context c; private static Gallery one; static synchronized Gallery of(Context c) { if (one == null) one = new Gallery(c.getApplicationContext()); return one; }
    private Gallery(Context c) { super(c, "gallery", null, 1); this.c = c; }
    @Override public void onCreate(SQLiteDatabase d) { d.execSQL("CREATE TABLE p(id INTEGER, v INTEGER, t INTEGER, w INTEGER, h INTEGER, dur INTEGER, size INTEGER, name TEXT, dir TEXT, sha TEXT DEFAULT '', box TEXT DEFAULT '', st TEXT DEFAULT '', small INTEGER DEFAULT 0, tries INTEGER DEFAULT 0, PRIMARY KEY(id, v))"); d.execSQL("CREATE INDEX wait ON p(box, small, t)"); }
    @Override public void onUpgrade(SQLiteDatabase d, int a, int b) { }

    static String[] wants() { List<String> l = new ArrayList<String>(); if (Build.VERSION.SDK_INT >= 33) { l.add("android.permission.READ_MEDIA_IMAGES"); l.add("android.permission.READ_MEDIA_VIDEO"); } else { l.add("android.permission.READ_EXTERNAL_STORAGE"); if (Build.VERSION.SDK_INT < 29) l.add("android.permission.WRITE_EXTERNAL_STORAGE"); } if (Build.VERSION.SDK_INT >= 34) l.add("android.permission.READ_MEDIA_VISUAL_USER_SELECTED"); if (Build.VERSION.SDK_INT >= 29) l.add("android.permission.ACCESS_MEDIA_LOCATION"); if (Build.VERSION.SDK_INT >= 33) l.add("android.permission.POST_NOTIFICATIONS"); return l.toArray(new String[0]); }
    boolean may() { if (Build.VERSION.SDK_INT >= 33) return c.checkSelfPermission("android.permission.READ_MEDIA_IMAGES") == PackageManager.PERMISSION_GRANTED || (Build.VERSION.SDK_INT >= 34 && c.checkSelfPermission("android.permission.READ_MEDIA_VISUAL_USER_SELECTED") == PackageManager.PERMISSION_GRANTED); return c.checkSelfPermission("android.permission.READ_EXTERNAL_STORAGE") == PackageManager.PERMISSION_GRANTED; }

    /** What the phone has now goes into the list; what it has no more leaves it. */
    synchronized void scan() {
        if (!may()) return; SQLiteDatabase d = getWritableDatabase(); Map<String, String> had = new HashMap<String, String>(); Cursor k = d.rawQuery("SELECT id,v,size,t FROM p", null); while (k.moveToNext()) had.put(k.getLong(0) + ":" + k.getInt(1), k.getLong(2) + ":" + k.getLong(3)); k.close(); Set<String> now = new HashSet<String>(); d.beginTransaction();
        try { for (int v = 0; v < 2; v++) { Uri u = v == 1 ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI : MediaStore.Images.Media.EXTERNAL_CONTENT_URI; List<String> f = new ArrayList<String>(); String dir = Build.VERSION.SDK_INT >= 29 ? "bucket_display_name" : "_data"; java.util.Collections.addAll(f, "_id", "_display_name", "_size", "date_modified", "width", "height", dir, "datetaken"); if (v == 1) f.add("duration"); String w = Build.VERSION.SDK_INT >= 29 ? "is_pending=0" : null; if (Build.VERSION.SDK_INT >= 30) w += " AND is_trashed=0";
                Cursor q = c.getContentResolver().query(u, f.toArray(new String[0]), w, null, null); if (q == null) return; try { while (q.moveToNext()) { long size = q.getLong(2), t = q.getLong(7); if (size <= 0) continue; if (t <= 0) t = q.getLong(3) * 1000; String key = q.getLong(0) + ":" + v; now.add(key); String is = size + ":" + t; if (is.equals(had.get(key))) continue; ContentValues x = new ContentValues(); x.put("id", q.getLong(0)); x.put("v", v); x.put("t", t); x.put("w", q.getInt(4)); x.put("h", q.getInt(5)); x.put("dur", v == 1 ? q.getLong(8) : 0); x.put("size", size); x.put("name", q.getString(1)); String n = q.getString(6); if (n == null) n = "Phone"; if (Build.VERSION.SDK_INT < 29) { int i = n.lastIndexOf('/'), j = i > 0 ? n.lastIndexOf('/', i - 1) : -1; n = i > 0 ? n.substring(j + 1, i) : "Phone"; } x.put("dir", n); d.insertWithOnConflict("p", null, x, SQLiteDatabase.CONFLICT_REPLACE); } } finally { q.close(); } }
            for (String key : had.keySet()) if (!now.contains(key)) { String[] s = key.split(":"); d.execSQL("DELETE FROM p WHERE id=? AND v=?", new Object[]{Long.parseLong(s[0]), Integer.parseInt(s[1])}); } d.setTransactionSuccessful(); } finally { d.endTransaction(); }
    }
    private static final String F = "SELECT id,v,t,w,h,dur,size,name,dir,sha,box,st,small,tries FROM p ";
    List<Pic> some(String where, int most, String... a) { List<Pic> l = new ArrayList<Pic>(); Cursor q = getReadableDatabase().rawQuery(F + where + (most > 0 ? " LIMIT " + most : ""), a); while (q.moveToNext()) { Pic p = new Pic(); p.id = q.getLong(0); p.video = q.getInt(1) == 1; p.t = q.getLong(2); p.w = q.getInt(3); p.h = q.getInt(4); p.dur = q.getLong(5); p.size = q.getLong(6); p.name = q.getString(7) == null ? "photo" : q.getString(7); p.dir = q.getString(8); p.sha = q.getString(9); p.box = q.getString(10); p.st = q.getString(11); p.small = q.getInt(12) == 1; p.tries = q.getInt(13); l.add(p); } q.close(); return l; }
    /** "v12" is the video with the number 12, "12" the photo. */
    static String ref(Pic p) { return (p.video ? "v" : "") + p.id; }
    Pic find(String ref) { boolean v = ref.startsWith("v"); List<Pic> l = some("WHERE id=? AND v=?", 1, (v ? ref.substring(1) : ref).replaceAll("[^0-9]", ""), v ? "1" : "0"); return l.isEmpty() ? null : l.get(0); }
    void set(Pic p) { ContentValues x = new ContentValues(); x.put("sha", p.sha); x.put("box", p.box); x.put("st", p.st); x.put("small", p.small ? 1 : 0); x.put("tries", p.tries); getWritableDatabase().update("p", x, "id=? AND v=?", new String[]{"" + p.id, p.video ? "1" : "0"}); }
    /** Another account or another box: nothing is there yet. */
    void forget() { getWritableDatabase().execSQL("UPDATE p SET box='',small=0,st='',tries=0"); }

    /** The original, with the place where it was taken still in it. */
    InputStream open(Pic p) throws IOException { Uri u = p.uri(); ContentResolver r = c.getContentResolver(); if (Build.VERSION.SDK_INT >= 29 && c.checkSelfPermission("android.permission.ACCESS_MEDIA_LOCATION") == PackageManager.PERMISSION_GRANTED) try { InputStream i = r.openInputStream(MediaStore.setRequireOriginal(u)); if (i != null) return i; } catch (Exception e) { /* as it is */ } InputStream i; try { i = r.openInputStream(u); } catch (SecurityException e) { throw new IOException("This photo may not be read."); } if (i == null) throw new IOException("The photo is gone."); return i; }
    static byte[] jpg(Bitmap b, int q) { ByteArrayOutputStream o = new ByteArrayOutputStream(); b.compress(Bitmap.CompressFormat.JPEG, q, o); return o.toByteArray(); }
    static Bitmap shrink(Bitmap b, int px) { int m = Math.max(b.getWidth(), b.getHeight()); return m <= px ? b : Bitmap.createScaledBitmap(b, Math.max(1, b.getWidth() * px / m), Math.max(1, b.getHeight() * px / m), true); }
    byte[] thumb(Pic p, int px) throws IOException { if (Build.VERSION.SDK_INT >= 29) return jpg(c.getContentResolver().loadThumbnail(p.uri(), new Size(px, px), null), 84); Bitmap b = p.video ? MediaStore.Video.Thumbnails.getThumbnail(c.getContentResolver(), p.id, MediaStore.Video.Thumbnails.MINI_KIND, null) : MediaStore.Images.Thumbnails.getThumbnail(c.getContentResolver(), p.id, MediaStore.Images.Thumbnails.MINI_KIND, null); if (b == null) throw new IOException("none"); return jpg(b, 84); }
    /** A picture that fits a screen; also of kinds the page cannot show itself (HEIC). */
    byte[] fit(Pic p, final int px, int q) throws IOException { if (Build.VERSION.SDK_INT >= 28) { Bitmap b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(c.getContentResolver(), p.uri()), new ImageDecoder.OnHeaderDecodedListener() { public void onHeaderDecoded(ImageDecoder d, ImageDecoder.ImageInfo i, ImageDecoder.Source s) { int w = i.getSize().getWidth(), h = i.getSize().getHeight(), m = Math.max(w, h); d.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE); if (m > px) d.setTargetSize(Math.max(1, w * px / m), Math.max(1, h * px / m)); } }); return jpg(b, q); }
        BitmapFactory.Options o = new BitmapFactory.Options(); o.inJustDecodeBounds = true; InputStream i = open(p); BitmapFactory.decodeStream(i, null, o); i.close(); int s = 1; while (Math.max(o.outWidth, o.outHeight) / (s * 2) >= px) s *= 2; o = new BitmapFactory.Options(); o.inSampleSize = s; i = open(p); Bitmap b = BitmapFactory.decodeStream(i, null, o); i.close(); if (b == null) throw new IOException("none"); android.media.ExifInterface x = new android.media.ExifInterface(i = open(p)); i.close(); int a = x.getAttributeInt("Orientation", 1), t = a == 6 ? 90 : a == 3 ? 180 : a == 8 ? 270 : 0; if (t > 0) { android.graphics.Matrix m = new android.graphics.Matrix(); m.postRotate(t); b = Bitmap.createBitmap(b, 0, 0, b.getWidth(), b.getHeight(), m, true); } return jpg(shrink(b, px), q); }
    static String where() { return Environment.DIRECTORY_PICTURES + "/EHS Photos"; }
}
