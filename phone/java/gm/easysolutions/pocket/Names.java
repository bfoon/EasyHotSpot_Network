package gm.easysolutions.pocket;

import java.io.BufferedReader;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.Map;

/** The language of internet names (DNS), without Android, so that it can be tried on a computer (phone/test/Gate.java). */
final class Names {
    // ------------------------------------------------------------ one question that came out of an app, in its IP packet
    static final class Ask { byte[] src, dst; int sport, dport, type, id; String name; byte[] dns; boolean six; }
    private static int u(byte[] b, int i) { return b[i] & 255; } private static int u2(byte[] b, int i) { return u(b, i) << 8 | u(b, i + 1); }
    private static void p2(byte[] b, int i, int v) { b[i] = (byte) (v >> 8); b[i + 1] = (byte) v; }

    /** An IPv4 or IPv6 packet with a UDP question for port 53 → the question. Anything else, or anything broken → null. */
    static Ask read(byte[] p, int n) {
        try { if (n < 28) return null; int v = u(p, 0) >> 4, at; Ask a = new Ask(); if (v == 4) { at = (u(p, 0) & 15) * 4; if (at < 20 || u(p, 9) != 17 || (u2(p, 6) & 0x3fff) != 0) return null; n = Math.min(n, u2(p, 2)); a.src = Arrays.copyOfRange(p, 12, 16); a.dst = Arrays.copyOfRange(p, 16, 20); } else if (v == 6) { at = 40; if (n < 48 || u(p, 6) != 17) return null; n = Math.min(n, 40 + u2(p, 4)); a.six = true; a.src = Arrays.copyOfRange(p, 8, 24); a.dst = Arrays.copyOfRange(p, 24, 40); } else return null;
            if (n < at + 8 + 12) return null; a.sport = u2(p, at); a.dport = u2(p, at + 2); if (a.dport != 53) return null; int len = u2(p, at + 4) - 8; if (len < 12 || at + 8 + len > n) return null; a.dns = Arrays.copyOfRange(p, at + 8, at + 8 + len); return dns(a) ? a : null; }
        catch (RuntimeException e) { return null; }
    }
    private static boolean dns(Ask a) { byte[] d = a.dns; if ((u(d, 2) & 0x80) != 0 || u2(d, 4) != 1) return false; a.id = u2(d, 0); StringBuilder s = new StringBuilder(); int i = 12; while (true) { int k = u(d, i++); if (k == 0) break; if (k > 63 || s.length() > 253) return false; if (s.length() > 0) s.append('.'); for (int j = 0; j < k; j++) { char c = (char) u(d, i++); s.append(c >= 'A' && c <= 'Z' ? (char) (c + 32) : c > 32 && c < 127 && c != '.' ? c : '?'); } } a.type = u2(d, i); a.name = s.toString(); return i + 4 <= d.length; }
    /** The answer, back into a packet for the app that asked. */
    static byte[] pack(Ask a, byte[] dns) {
        int h = a.six ? 40 : 20, n = h + 8 + dns.length; byte[] p = new byte[n]; if (a.six) { p[0] = 0x60; p2(p, 4, 8 + dns.length); p[6] = 17; p[7] = 64; System.arraycopy(a.dst, 0, p, 8, 16); System.arraycopy(a.src, 0, p, 24, 16); } else { p[0] = 0x45; p2(p, 2, n); p[6] = 0x40; p[8] = 64; p[9] = 17; System.arraycopy(a.dst, 0, p, 12, 4); System.arraycopy(a.src, 0, p, 16, 4); p2(p, 10, sum(p, 0, 20, 0)); }
        p2(p, h, a.dport); p2(p, h + 2, a.sport); p2(p, h + 4, 8 + dns.length); System.arraycopy(dns, 0, p, h + 8, dns.length); int c = 17 + 8 + dns.length; for (int i = a.six ? 8 : 12; i < h; i += 2) c += u2(p, i); int s = sum(p, h, 8 + dns.length, c); p2(p, h + 6, s == 0 ? 0xffff : s); return p;
    }
    static int sum(byte[] b, int o, int n, int s) { long t = s; for (int i = 0; i + 1 < n; i += 2) t += u2(b, o + i); if ((n & 1) == 1) t += u(b, o + n - 1) << 8; while (t >> 16 != 0) t = (t & 0xffff) + (t >> 16); return (int) ~t & 0xffff; }

    private static int end(byte[] d) { int i = 12; while (u(d, i) != 0) i += u(d, i) + 1; return i + 5; }
    /** "There is no such name" (3), or "the one you ask is not able" (2). */
    static byte[] no(Ask a, int code) { int e = end(a.dns); byte[] r = Arrays.copyOf(a.dns, e); r[2] = (byte) (0x80 | u(a.dns, 2) & 0x79); r[3] = (byte) (0x80 | code); p2(r, 6, 0); p2(r, 8, 0); p2(r, 10, 0); return r; }
    /** The same answer for another question: its number is its own. */
    static byte[] with(byte[] r, int id) { byte[] c = r.clone(); p2(c, 0, id); return c; }
    /** Does this answer belong to that question? */
    static boolean fits(Ask a, byte[] r) { if (r == null || r.length < 12 || (u(r, 2) & 0x80) == 0) return false; int e = end(a.dns); if (u2(r, 4) != 1 || r.length < e) return false; for (int i = 12; i < e; i++) { int x = u(a.dns, i), y = u(r, i); if (x != y && (Math.min(x, y) < 65 || (x | 32) != (y | 32))) return false; } return true; }
    private static int skip(byte[] r, int i) { while (true) { int k = u(r, i); if (k == 0) return i + 1; if (k >= 192) return i + 2; i += k + 1; } }
    /** How long the answer holds, in seconds, 20 to 3600; for "no such name" a minute. */
    static int holds(byte[] r) { try { int n = u2(r, 6), i = 12; if ((r[3] & 15) != 0 || n == 0) return 60; i = skip(r, i) + 4; int t = 3600; for (int k = 0; k < n; k++) { i = skip(r, i); t = (int) Math.min(t, ((long) u2(r, i + 4) << 16 | u2(r, i + 6)) & 0x7fffffffL); i += 10 + u2(r, i + 8); } return Math.max(20, t); } catch (RuntimeException e) { return 20; } }
    /** The IPv4 addresses in an answer. */
    static java.util.List<String> four(byte[] r) { java.util.List<String> l = new java.util.ArrayList<String>(); try { int n = u2(r, 6), i = skip(r, 12) + 4; for (int k = 0; k < n; k++) { i = skip(r, i); if (u2(r, i) == 1 && u2(r, i + 8) == 4) l.add(u(r, i + 10) + "." + u(r, i + 11) + "." + u(r, i + 12) + "." + u(r, i + 13)); i += 10 + u2(r, i + 8); } } catch (RuntimeException e) { /* what was read */ } return l; }
    static byte[] question(String name, int type, int id) { java.io.ByteArrayOutputStream o = new java.io.ByteArrayOutputStream(); byte[] h = new byte[12]; p2(h, 0, id); h[2] = 1; h[5] = 1; o.write(h, 0, 12); for (String s : name.split("\\.")) { o.write(s.length()); for (char c : s.toCharArray()) o.write(c); } o.write(0); o.write(type >> 8); o.write(type); o.write(0); o.write(1); return o.toByteArray(); }

    // ------------------------------------------------------------ names that belong to this network, and may not go to anybody outside
    static boolean home(String n) { if (n.indexOf('.') < 0) return true; for (String s : new String[]{".local", ".lan", ".home", ".internal", ".localdomain", ".home.arpa", ".corp", ".box", ".10.in-addr.arpa", ".168.192.in-addr.arpa", ".254.169.in-addr.arpa"}) if (n.endsWith(s)) return true; return n.matches(".*\\.(1[6-9]|2\\d|3[01])\\.172\\.in-addr\\.arpa"); }
    /** A name that carries data out: long, and it looks like dice. Many of them under one roof are a tunnel. */
    static boolean odd(String n) { int i = n.indexOf('.'); if (n.length() < 60 || i < 30) return false; String s = n.substring(0, i); int d = 0, w = 0; for (char c : s.toCharArray()) { if (c >= '0' && c <= '9') d++; if ("aeiou".indexOf(c) >= 0) w++; } return d * 6 > s.length() && w * 4 < s.length(); }
    static String roof(String n) { String[] p = n.split("\\."); if (p.length < 3) return n; String a = p[p.length - 2]; boolean two = p[p.length - 1].length() == 2 && (a.length() <= 3); int k = two ? 3 : 2; StringBuilder s = new StringBuilder(); for (int i = p.length - k; i < p.length; i++) { if (s.length() > 0) s.append('.'); s.append(p[i]); } return s.toString(); }

    // ------------------------------------------------------------ a list of a few hundred thousand names, in a few megabytes
    static final class List0 { private long[] h = new long[0]; int size() { return h.length; }
        /** The name itself, or a roof above it. */
        boolean has(String n) { if (h.length == 0) return false; while (true) { if (Arrays.binarySearch(h, hash(n)) >= 0) return true; int i = n.indexOf('.'); if (i < 0 || n.indexOf('.', i + 1) < 0) return false; n = n.substring(i + 1); } }
        void take(long[] a, int n) { long[] b = Arrays.copyOf(a, n); Arrays.sort(b); int k = 0; for (int i = 0; i < n; i++) if (i == 0 || b[i] != b[i - 1]) b[k++] = b[i]; h = Arrays.copyOf(b, k); }
        void save(File f) throws IOException { File p = new File(f.getPath() + ".part"); DataOutputStream o = new DataOutputStream(new java.io.BufferedOutputStream(new FileOutputStream(p), 65536)); try { o.writeInt(h.length); for (long x : h) o.writeLong(x); } finally { o.close(); } if (!p.renameTo(f)) throw new IOException("It could not be kept."); }
        void load(File f) { if (!f.exists()) return; try { DataInputStream i = new DataInputStream(new java.io.BufferedInputStream(new FileInputStream(f), 65536)); try { int n = i.readInt(); if (n < 0 || n * 8L + 4 != f.length()) return; long[] a = new long[n]; for (int k = 0; k < n; k++) a[k] = i.readLong(); h = a; } finally { i.close(); } } catch (IOException e) { /* it comes again */ } }
    }
    static long hash(String s) { long h = 0xcbf29ce484222325L; for (int i = 0; i < s.length(); i++) { h ^= s.charAt(i); h *= 0x100000001b3L; } h ^= h >>> 32; h *= 0xd6e8feb86659fd93L; return h ^ h >>> 32; }
    /** Lines like "0.0.0.0 bad.example", "bad.example" or "*.bad.example". */
    static int lines(InputStream in, long[][] to, int n) throws IOException { BufferedReader r = new BufferedReader(new InputStreamReader(in, "UTF-8"), 65536); String l; while ((l = r.readLine()) != null) { int c = l.indexOf('#'); if (c >= 0) l = l.substring(0, c); l = l.trim(); if (l.isEmpty() || l.charAt(0) == '!') continue; String[] w = l.split("\\s+"); for (int i = w.length > 1 ? 1 : 0; i < w.length; i++) { String s = w[i].toLowerCase(); if (s.startsWith("*.")) s = s.substring(2); if (s.length() > 253 || s.indexOf('.') < 1 || !s.matches("[a-z0-9_.-]+") || s.matches("[0-9.]+") || s.equals("localhost.localdomain")) continue; if (n == to[0].length) { if (n >= 1500000) return n; to[0] = Arrays.copyOf(to[0], n * 2); } to[0][n++] = hash(s); } } return n; }

    // ------------------------------------------------------------ answers that still hold
    static final class Kept { private static final class One { byte[] r; long till; } private final LinkedHashMap<String, One> m = new LinkedHashMap<String, One>(256, .75f, true) { @Override protected boolean removeEldestEntry(Map.Entry<String, One> e) { return size() > 3000; } };
        synchronized byte[] get(String k, long now) { One o = m.get(k); if (o == null) return null; if (o.till < now) { m.remove(k); return null; } return o.r; } synchronized void put(String k, byte[] r, long now) { One o = new One(); o.r = r; o.till = now + holds(r) * 1000L; m.put(k, o); } synchronized void clear() { m.clear(); } }
}
