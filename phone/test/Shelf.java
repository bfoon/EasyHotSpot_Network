package gm.easysolutions.pocket;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.file.Files;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/** The file half of EHS Files, tried on a computer (phone/test/run.sh). Nothing may get lost, and nothing may reach outside the phone's storage. */
public class Shelf {
    static int bad; static void is(String what, boolean ok) { if (!ok) bad++; System.out.println((ok ? "ok   " : "BAD  ") + what); }
    interface Do { void go() throws Exception; } static boolean no(Do d) { try { d.go(); return false; } catch (Exception e) { return true; } }
    static File put(File f, String s) throws Exception { f.getParentFile().mkdirs(); FileOutputStream o = new FileOutputStream(f); o.write(s.getBytes("UTF-8")); o.close(); return f; }
    static String get(File f) throws Exception { return new String(Files.readAllBytes(f.toPath()), "UTF-8"); }
    static JSONArray a(File... f) { JSONArray j = new JSONArray(); for (File x : f) j.put(x.getPath()); return j; }
    static String big(char c) { char[] x = new char[400000]; java.util.Arrays.fill(x, c); return new String(x); }
    public static void main(String[] z) throws Exception {
        final File base = Files.createTempDirectory("shelf").toFile().getCanonicalFile(), top = new File(base, "sd"); top.mkdirs(); android.os.Environment.top = top; final Hub h = new Hub(base); final Disk d = Disk.of(h); final File out = put(new File(base, "private/x.txt"), "secret");
        final File doc = put(new File(top, "Documents/a.txt"), "one"), sub = new File(top, "Documents/Sub"); put(new File(sub, "in/b.txt"), "two");
        is("list", d.list(top + "/Documents").getJSONArray("files").length() == 1 && d.list(top + "/Documents").getJSONArray("dirs").getJSONArray(0).getInt(1) == 1);
        is("outside is closed", no(new Do() { public void go() throws Exception { d.list(base.getPath()); } }) && no(new Do() { public void go() throws Exception { d.in(top + "/../private/x.txt"); } }) && no(new Do() { public void go() throws Exception { d.in(top.getPath() + "x"); } }));
        Files.createSymbolicLink(new File(top, "way").toPath(), new File(base, "private").toPath()); is("a link to outside is closed", no(new Do() { public void go() throws Exception { d.in(top + "/way/x.txt"); } }));
        is("bad names", no(new Do() { public void go() throws Exception { d.mkdir(top.getPath(), "../x"); } }) && no(new Do() { public void go() throws Exception { d.rename(doc.getPath(), ".."); } }));
        put(new File(top, "Download/a.txt"), "other"); d.carry(a(doc), top + "/Download", false); is("copy keeps both", get(new File(top, "Download/a.txt")).equals("other") && get(new File(top, "Download/a (2).txt")).equals("one") && doc.exists());
        d.carry(a(sub), top + "/Download", true); is("move a folder", !sub.exists() && get(new File(top, "Download/Sub/in/b.txt")).equals("two"));
        is("not into itself", no(new Do() { public void go() throws Exception { d.carry(a(new File(top, "Download")), top + "/Download/Sub", true); } }) && new File(top, "Download/Sub/in/b.txt").exists());
        is("rename does not write over", no(new Do() { public void go() throws Exception { d.rename(top + "/Download/a (2).txt", "a.txt"); } }) && get(new File(top, "Download/a.txt")).equals("other"));
        d.trash(a(doc, new File(top, "Download/Sub"))); JSONArray b = d.bin().getJSONArray("rows"); is("bin", b.length() == 2 && !doc.exists() && d.list(top.getPath()).getJSONArray("dirs").toString().indexOf(Disk.BIN) < 0);
        put(doc, "new one"); for (int i = 0; i < 2; i++) d.back(b.getJSONArray(i).getString(0)); is("back from the bin, beside what came since", get(doc).equals("new one") && get(new File(top, "Documents/a (2).txt")).equals("one") && get(new File(top, "Download/Sub/in/b.txt")).equals("two") && d.bin().getJSONArray("rows").length() == 0);
        put(new File(top, "Download/from"), "x"); d.trash(a(new File(top, "Download/from"))); is("the bin empties", d.bin().getJSONArray("rows").length() == 1); d.empty(); is("and is empty", d.bin().getJSONArray("rows").length() == 0);
        is("never the whole storage", no(new Do() { public void go() throws Exception { d.trash(a(top)); } }) && top.exists());
        d.zip(a(new File(top, "Download/Sub")), top + "/Download"); d.unzip(top + "/Download/Sub.zip"); is("zip and back", get(new File(top, "Download/Sub (2)/Sub/in/b.txt")).equals("two"));
        ByteArrayOutputStream o = new ByteArrayOutputStream(); ZipOutputStream y = new ZipOutputStream(o); y.putNextEntry(new ZipEntry("../../evil.txt")); y.write(1); y.closeEntry(); y.close(); final byte[] evil = o.toByteArray(); is("a zip that wants out", no(new Do() { public void go() throws Exception { Disk.unpack(new ByteArrayInputStream(evil), new File(top, "Download/e"), 1000000); } }) && !new File(top, "evil.txt").exists());
        o = new ByteArrayOutputStream(); y = new ZipOutputStream(o); y.putNextEntry(new ZipEntry("zero")); y.write(new byte[5000000]); y.closeEntry(); y.close(); final byte[] fat = o.toByteArray(); is("a zip too big", no(new Do() { public void go() throws Exception { Disk.unpack(new ByteArrayInputStream(fat), new File(top, "Download/f"), 1000000); } }));
        put(new File(top, "Music/one.mp3"), big('a')); put(new File(top, "Old/two.mp3"), big('a')); put(new File(top, "Old/three.mp3"), big('b')); JSONObject w = d.weigh(); is("twins: only the same bytes", w.getJSONArray("same").length() == 1 && w.getJSONArray("same").getJSONArray(0).length() == 2);
        is("find", d.find("THREE mp3").getJSONArray("rows").length() == 1);
        File s = put(new File(top, "Documents/passport.txt"), big('p')); d.vaultIn(a(s)); File[] v = new File(base, "own/safe").listFiles(); is("safe", !s.exists() && v.length == 1 && !new String(Files.readAllBytes(v[0].toPath()), "ISO-8859-1").contains("pppppppp") && d.vaultList().getJSONArray("rows").getJSONArray(0).getString(1).equals("passport.txt"));
        String id = d.vaultList().getJSONArray("rows").getJSONArray(0).getString(0); File lent = d.vaultOut(id, null); is("seen from the safe", get(lent).length() == 400000 && v[0].exists()); Give.wipe(h.c); is("wiped", !lent.exists());
        d.vaultOut(id, d.own()); is("out of the safe", get(new File(top, "Download/EHS/passport.txt")).length() == 400000 && !v[0].exists() && d.vaultList().getJSONArray("rows").length() == 0);
        d.write("", "scan.pdf", "aGVsbG8="); is("save", get(new File(top, "Download/EHS/scan.pdf")).equals("hello")); is("what is outside was never touched", get(out).equals("secret"));
        System.out.println(bad == 0 ? "ALL GOOD" : bad + " BAD"); System.exit(bad);
    }
}
