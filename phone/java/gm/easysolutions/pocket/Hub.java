package gm.easysolutions.pocket;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import org.json.JSONObject;

import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** One for the whole app: what is remembered, the way to the box, and who listens. */
final class Hub {
    interface Ear { void told(String name, JSONObject v); }
    private static Hub one; static synchronized Hub of(Context c) { if (one == null) one = new Hub(c.getApplicationContext()); return one; }

    final Context c; final boolean photos, protect, chat, meet; final Net net; final SharedPreferences plain, sealed; private volatile Ear ear; final Handler main = new Handler(Looper.getMainLooper()); private SecretKey key;
    private Hub(Context c) {
        this.c = c; photos = c.getResources().getBoolean(R.bool.photos); protect = c.getResources().getBoolean(R.bool.protect); chat = c.getResources().getBoolean(R.bool.chat); meet = c.getResources().getBoolean(R.bool.meet); plain = c.getSharedPreferences("set", 0); sealed = c.getSharedPreferences("sealed", 0); String v = "1.0"; try { v = c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; } catch (Exception e) { /* it has one */ }
        net = new Net(new Net.Keep() { public String get(String k) { return secret("n." + k); } public void put(String k, String v) { secret("n." + k, v); } }, (photos ? "EHS-Photos/" : protect ? "EasyProtect/" : chat ? "EHS-Chat/" : meet ? "EHS-Meeting-Notes/" : "EHS-Files/") + v + " (Android " + Build.VERSION.RELEASE + "; " + phone() + ")");
        net.ear = new Net.Ear() { public void line(String l) { try { tell("line", new JSONObject().put("line", l)); } catch (Exception e) { /* never */ } } };
        ConnectivityManager m = (ConnectivityManager) c.getSystemService(Context.CONNECTIVITY_SERVICE); m.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() { @Override public void onAvailable(Network n) { net.again(); look(); if (chat) Ears.of(Hub.this).again(); } @Override public void onLost(Network n) { net.again(); look(); } });
    }
    static String phone() { String m = Build.MODEL == null ? "Phone" : Build.MODEL, b = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER; String s = (m.toLowerCase().startsWith(b.toLowerCase()) ? m : b + " " + m).replaceAll("[^A-Za-z0-9 ._-]", "").trim(); return s.isEmpty() ? "Phone" : s.substring(0, 1).toUpperCase() + (s.length() > 40 ? s.substring(1, 40) : s.substring(1)); }
    String device() { String d = plain.getString("device", ""); if (d.isEmpty()) { d = java.util.UUID.randomUUID().toString(); plain.edit().putString("device", d).apply(); } return d; }

    private long looked; private void look() { final long t = System.currentTimeMillis(); looked = t; main.postDelayed(new Runnable() { public void run() { if (looked != t || ear == null || !net.in()) return; new Thread() { @Override public void run() { try { net.base(); net.key(phone()); } catch (Exception e) { /* off: it was told */ } if (!net.line().equals("near")) Seek.go(Hub.this); } }.start(); } }, 1200); }
    void listen(Ear e) { ear = e; }
    boolean seen() { return ear != null; }
    void tell(final String name, final JSONObject v) { main.post(new Runnable() { public void run() { Ear e = ear; if (e != null) e.told(name, v); } }); }
    /** Mobile data, or a Wi-Fi that somebody pays for by the megabyte. */
    boolean dear() { ConnectivityManager m = (ConnectivityManager) c.getSystemService(Context.CONNECTIVITY_SERVICE); NetworkCapabilities n = m.getNetworkCapabilities(m.getActiveNetwork()); return n == null || !n.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED); }

    // ------------------------------------------------------------ secrets, sealed with a key that never leaves the phone's keystore
    private synchronized SecretKey key() throws Exception { if (key != null) return key; KeyStore s = KeyStore.getInstance("AndroidKeyStore"); s.load(null); key = (SecretKey) s.getKey("pocket", null); if (key == null) { KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore"); g.init(new KeyGenParameterSpec.Builder("pocket", KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build()); key = g.generateKey(); } return key; }
    private final java.util.HashMap<String, String> open = new java.util.HashMap<String, String>();
    synchronized String secret(String k) { String v = open.get(k); if (v != null) return v; String s = sealed.getString(k, ""); if (s.isEmpty()) return ""; try { byte[] b = Base64.decode(s, Base64.NO_WRAP); Cipher x = Cipher.getInstance("AES/GCM/NoPadding"); x.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, b, 0, 12)); v = new String(x.doFinal(b, 12, b.length - 12), "UTF-8"); } catch (Exception e) { v = ""; } open.put(k, v); return v; }
    synchronized void secret(String k, String v) { if (v == null) v = ""; if (v.equals(open.get(k))) return; if (v.isEmpty()) { open.put(k, ""); sealed.edit().remove(k).apply(); return; } try { Cipher x = Cipher.getInstance("AES/GCM/NoPadding"); x.init(Cipher.ENCRYPT_MODE, key()); byte[] iv = x.getIV(), e = x.doFinal(v.getBytes("UTF-8")), b = new byte[iv.length + e.length]; System.arraycopy(iv, 0, b, 0, iv.length); System.arraycopy(e, 0, b, iv.length, e.length); sealed.edit().putString(k, Base64.encodeToString(b, Base64.NO_WRAP)).apply(); open.put(k, v); } catch (Exception e) { throw new IllegalStateException(e); } }
}
