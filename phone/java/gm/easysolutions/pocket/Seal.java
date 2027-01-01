package gm.easysolutions.pocket;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;

import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** The safe: a file in pieces of 1 MB, each sealed with AES-256-GCM. A piece that is changed, missing, or in another place does not open. */
final class Seal {
    private static final int PIECE = 1 << 20; private static final byte[] MARK = {'E', 'H', 'S', '1'};
    private static byte[] said(int i, boolean last) { return new byte[]{(byte) (i >> 24), (byte) (i >> 16), (byte) (i >> 8), (byte) i, (byte) (last ? 1 : 0)}; }
    private static Cipher at(int mode, SecretKey k, byte[] pre, int i, boolean last) throws GeneralSecurityException { byte[] n = new byte[12]; System.arraycopy(pre, 0, n, 0, 8); byte[] s = said(i, last); System.arraycopy(s, 0, n, 8, 4); Cipher c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(mode, k, new GCMParameterSpec(128, n)); c.updateAAD(s); return c; }
    private static int fill(InputStream in, byte[] b) throws IOException { int n = 0, k; while (n < b.length && (k = in.read(b, n, b.length - n)) > 0) n += k; return n; }
    static byte[] newKey() { byte[] k = new byte[32]; new SecureRandom().nextBytes(k); return k; }

    static void shut(InputStream in, OutputStream out, byte[] key) throws IOException { try { SecretKey k = new SecretKeySpec(key, "AES"); byte[] pre = new byte[8]; new SecureRandom().nextBytes(pre); DataOutputStream o = new DataOutputStream(out); o.write(MARK); o.write(pre); byte[] a = new byte[PIECE], b = new byte[PIECE]; int n = fill(in, a), i = 0; while (true) { int m = n == PIECE ? fill(in, b) : 0; boolean last = m == 0; byte[] c = at(Cipher.ENCRYPT_MODE, k, pre, i++, last).doFinal(a, 0, n); o.writeInt(last ? -c.length : c.length); o.write(c); if (last) break; byte[] t = a; a = b; b = t; n = m; } o.flush(); } catch (GeneralSecurityException e) { throw new IOException(e); } }
    static void open(InputStream in, OutputStream out, byte[] key) throws IOException { try { SecretKey k = new SecretKeySpec(key, "AES"); DataInputStream d = new DataInputStream(in); byte[] m = new byte[4], pre = new byte[8]; d.readFully(m); if (!java.util.Arrays.equals(m, MARK)) throw new IOException("That is not from the safe."); d.readFully(pre); for (int i = 0; ; i++) { int n = d.readInt(); boolean last = n < 0; n = Math.abs(n); if (n < 16 || n > PIECE + 16) throw new IOException("The file is damaged."); byte[] c = new byte[n]; d.readFully(c); out.write(at(Cipher.DECRYPT_MODE, k, pre, i, last).doFinal(c)); if (last) { if (d.read() >= 0) throw new IOException("The file is damaged."); return; } } } catch (EOFException e) { throw new IOException("The file is damaged."); } catch (GeneralSecurityException e) { throw new IOException("The file is damaged."); } }
}
