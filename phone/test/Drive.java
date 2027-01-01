package gm.easysolutions.pocket;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.Random;

/** The network part of the apps, on a computer, against a running box: java … Drive near HOST USER PASSWORD | away HOST … Without arguments only the safe is tested. */
public class Drive {
    static final Map<String, String> M = new HashMap<String, String>();
    static void yes(String what, boolean ok) { System.out.println((ok ? "ok   " : "BAD  ") + what); if (!ok) bad++; } static int bad = 0;
    static Net net() { Net n = new Net(new Net.Keep() { public String get(String k) { return M.get(k); } public void put(String k, String v) { M.put(k, v); } }, "EHS-Photos/1.0 (Android 14; Test phone)"); n.ear = new Net.Ear() { public void line(String l) { System.out.println("     line: " + l); } }; return n; }
    static byte[] some(int n, int seed) { byte[] b = new byte[n]; new Random(seed).nextBytes(b); return b; }

    static void safe() throws Exception {
        byte[] k = Seal.newKey(); for (int n : new int[]{0, 1, 1 << 20, (1 << 20) + 7, 3 << 20}) { byte[] a = some(n, n); ByteArrayOutputStream c = new ByteArrayOutputStream(), d = new ByteArrayOutputStream(); Seal.shut(new ByteArrayInputStream(a), c, k); Seal.open(new ByteArrayInputStream(c.toByteArray()), d, k); yes("safe " + n, Arrays.equals(a, d.toByteArray())); }
        ByteArrayOutputStream c = new ByteArrayOutputStream(); Seal.shut(new ByteArrayInputStream(some(3 << 20, 1)), c, k); byte[] s = c.toByteArray(); int piece = (1 << 20) + 20; byte[] swapped = s.clone(); System.arraycopy(s, 12, swapped, 12 + piece, piece); System.arraycopy(s, 12 + piece, swapped, 12, piece); byte[] bit = s.clone(); bit[s.length / 2] ^= 1; byte[] other = Seal.newKey();
        Object[][] T = {{"one bit changed", bit, k}, {"two pieces swapped", swapped, k}, {"cut off", Arrays.copyOf(s, 12 + 2 * piece), k}, {"something behind it", Arrays.copyOf(s, s.length + 3), k}, {"another key", s, other}};
        for (Object[] t : T) { boolean no = false; try { Seal.open(new ByteArrayInputStream((byte[]) t[1]), new ByteArrayOutputStream(), (byte[]) t[2]); } catch (IOException e) { no = true; } yes("safe: " + t[0] + " does not open", no); }
    }
    public static void main(String[] a) throws Exception {
        safe(); if (a.length < 4) { System.exit(bad); } Net n = net(); File go = a.length > 4 ? new File(a[4]) : null;
        JSONObject m = n.meet(a[1], false); System.out.println("     " + m); if (a[0].equals("away")) { yes("the door asks for a key", m.getBoolean("door")); int no = n.knock("Awa's phone"); System.out.println("NUMBER " + no); System.out.flush(); n.knocked(); yes("let in", !M.get("door").isEmpty()); }
        boolean wrong = false; try { n.login(a[2], "not this one"); } catch (Net.No e) { wrong = true; } yes("a wrong password is refused", wrong); n.login(a[2], a[3]); yes("signed in as " + M.get("user"), n.in()); yes("a key for the way through TapTap", !M.get("door").isEmpty() && n.away().startsWith("https://")); yes("the key goes to TapTap only", !n.cookies(false).contains("door") && n.cookies(true).contains("door"));
        JSONObject bs = Net.ok(n.call("POST", "/api/v1/pocket/phone", new JSONObject().put("name", "Test phone").put("device", "drive"))).json().getJSONObject("backup"); byte[] big = some(11000000, (int) System.nanoTime()); final int[] brk = {2};
        final byte[] B = big; Net.Source odd = new Net.Source() { public InputStream open() { return new ByteArrayInputStream(B) { public int read(byte[] o, int f, int l) { return super.read(o, f, l); } }; } };
        final long[] last = {-1}; long t = System.currentTimeMillis(); JSONObject f = n.put(odd, big.length, new JSONObject().put("backup", bs.getString("id")).put("key", "a|1").put("name", "a" + t + ".bin").put("rel", "2027/2027-01").put("sha256", Net.sha(big)), new Net.Step() { public void at(long d) throws IOException { if (d > last[0]) last[0] = d; if (d > 4000000 && brk[0] > 0) { brk[0]--; throw new IOException("the line broke"); } } }); yes("11 MB arrive, over a line that broke twice, in " + (System.currentTimeMillis() - t) + " ms", f.getLong("size") == big.length && brk[0] == 0);
        JSONArray it = new JSONArray().put(new JSONObject().put("key", "b|2").put("sha", Net.sha(big)).put("size", big.length)); yes("the same again costs nothing", Net.ok(n.call("POST", "/api/v1/pocket/known", new JSONObject().put("backup", bs.getString("id")).put("items", it))).json().getJSONObject("have").getString("b|2").equals(f.getString("id")));
        yes("the box is sure", Net.ok(n.call("POST", "/api/v1/pocket/sure", new JSONObject().put("items", new JSONArray().put(new JSONArray().put(f.getString("id")).put(Net.sha(big)).put(big.length))))).json().getJSONArray("sure").length() == 1);
        java.net.HttpURLConnection c = n.stream("/api/v1/files/files/" + f.getString("id") + "/content", "bytes=100-199"); byte[] p = Net.all(c.getInputStream()); yes("a part of it: " + c.getResponseCode(), c.getResponseCode() == 206 && Arrays.equals(p, Arrays.copyOfRange(big, 100, 200)));
        if (go != null) { for (String want : new String[]{"away", "off", "near"}) { System.out.println("DO " + want); System.out.flush(); while (!new File(go, want).exists()) Thread.sleep(200); long s = System.currentTimeMillis(); String l = ""; while (System.currentTimeMillis() - s < 60000) { n.again(); try { n.base(); } catch (Net.Off e) { /* off */ } l = n.line(); if (l.equals(want)) break; Thread.sleep(500); } yes("now " + want + " after " + (System.currentTimeMillis() - s) + " ms", l.equals(want)); if (!want.equals("off")) yes("still signed in", n.call("GET", "/api/v1/pocket/hello", null).status == 200); else { boolean o = false; try { n.call("GET", "/api/v1/pocket/hello", null); } catch (Net.Off e) { o = true; } yes("says that the box does not answer", o); } } }
        n.leave(); yes("signed out: nothing is left", !n.in() && M.get("door").isEmpty()); System.out.println(bad == 0 ? "ALL GOOD" : bad + " BAD"); System.exit(bad);
    }
}
