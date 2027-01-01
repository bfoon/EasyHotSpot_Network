package gm.easysolutions.pocket;

import android.app.KeyguardManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.net.wifi.WifiInfo;
import android.os.Build;
import android.provider.Settings;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import java.security.KeyStore;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

/** EasyProtect looks: at the network, at the phone, at its apps, and behind a link. It finds and says; only the person changes something. */
final class Look {
    private static void say(JSONObject o, String k, int ok, String more) throws JSONException { o.getJSONArray("rows").put(new JSONObject().put("k", k).put("ok", ok).put("say", more == null ? "" : more)); }          // 1 good, 0 not known, -1 careful, -2 bad

    // ------------------------------------------------------------ this network
    static JSONObject net(Hub h, Network n) throws JSONException {
        ConnectivityManager m = (ConnectivityManager) h.c.getSystemService(Context.CONNECTIVITY_SERVICE); if (n == null) for (Network x : m.getAllNetworks()) { NetworkCapabilities c = m.getNetworkCapabilities(x); if (c != null && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN) && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) && (n == null || c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))) n = x; }
        JSONObject o = new JSONObject().put("rows", new JSONArray()).put("at", System.currentTimeMillis()); NetworkCapabilities c = n == null ? null : m.getNetworkCapabilities(n); if (c == null) return o.put("kind", "none"); boolean wifi = c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI); o.put("kind", wifi ? "wifi" : c.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ? "mobile" : "other"); LinkProperties l = m.getLinkProperties(n);
        if (wifi) { int s = -9; if (Build.VERSION.SDK_INT >= 31) { Object t = c.getTransportInfo(); if (!(t instanceof WifiInfo)) t = ((android.net.wifi.WifiManager) h.c.getSystemService(Context.WIFI_SERVICE)).getConnectionInfo(); if (t instanceof WifiInfo) s = ((WifiInfo) t).getCurrentSecurityType(); } say(o, "lock", s == 0 || s == 6 ? -1 : s == 1 ? -2 : s >= 2 ? 1 : 0, s == 1 ? "wep" : s == 6 ? "owe" : ""); if (s == 6) o.getJSONArray("rows").getJSONObject(0).put("ok", 1); }
        boolean free = true; try { Object[] r = get(n, "http://connectivitycheck.gstatic.com/generate_204"); int st = (Integer) r[0]; if (st == 204) say(o, "door", 1, ""); else { free = false; say(o, "door", -1, ""); } } catch (IOException e) { free = false; say(o, "door", 0, ""); }
        if (free) { int ok = 0; try { Object[] r = get(n, "http://detectportal.firefox.com/success.txt"); ok = new String((byte[]) r[1], "UTF-8").trim().equals("success") ? 1 : -2; } catch (IOException e) { ok = 0; } say(o, "pages", ok, ""); }
        int good = 0, late = 0; String who = ""; for (String[] x : new String[][]{{"https://www.google.com/generate_204", "Google"}, {"https://cloudflare-dns.com/", ""}, {"https://dns.quad9.net/", ""}}) try { HttpsURLConnection u = (HttpsURLConnection) n.openConnection(new URL(x[0])); u.setConnectTimeout(6000); u.setReadTimeout(6000); u.setInstanceFollowRedirects(false); u.getResponseCode(); String is = ((X509Certificate) u.getServerCertificates()[0]).getIssuerX500Principal().getName(); u.disconnect(); if (!x[1].isEmpty() && !is.contains(x[1])) who = is; else good++; } catch (SSLException e) { String w = String.valueOf(e) + e.getCause(); if (w.contains("Cert") || w.contains("Trust") || w.contains("erif")) who = who.isEmpty() ? "?" : who; } catch (IOException e) { late++; }
        say(o, "middle", !who.isEmpty() && free ? -2 : good > 0 ? 1 : 0, who.equals("?") ? "" : who); List<InetAddress> dns = l == null ? new ArrayList<InetAddress>() : l.getDnsServers();
        String lie = null; boolean asked = false; for (InetAddress s : dns) { List<String> a = names(n, s, "dns.google"); if (a == null) continue; asked = true; for (String x : a) if (!x.equals("8.8.8.8") && !x.equals("8.8.4.4")) lie = "dns.google → " + x; List<String> b = names(n, s, "ehs-" + Long.toString(Math.abs(new java.security.SecureRandom().nextLong()), 36) + ".com"); if (lie == null && b != null && !b.isEmpty()) lie = "none"; break; } say(o, "names", !asked ? 0 : lie == null ? 1 : lie.equals("none") ? -1 : -2, lie == null || lie.equals("none") ? "" : lie);
        if (l != null) { String p = l.getPrivateDnsServerName(); if (p != null) o.put("private", p); if (l.getHttpProxy() != null) say(o, "proxy", -1, l.getHttpProxy().getHost()); } boolean g = Guard.one != null; say(o, "guard", g ? 1 : -1, ""); return o;
    }
    private static Object[] get(Network n, String u) throws IOException { HttpURLConnection c = (HttpURLConnection) n.openConnection(new URL(u)); c.setConnectTimeout(6000); c.setReadTimeout(6000); c.setInstanceFollowRedirects(false); c.setUseCaches(false); try { int s = c.getResponseCode(); return new Object[]{s, s < 400 && s != 204 ? some(c.getInputStream(), 20000) : new byte[0]}; } finally { c.disconnect(); } }
    private static byte[] some(InputStream in, int most) throws IOException { ByteArrayOutputStream o = new ByteArrayOutputStream(); byte[] b = new byte[8192]; int n; try { while (o.size() < most && (n = in.read(b)) > 0) o.write(b, 0, Math.min(n, most - o.size())); } finally { in.close(); } return o.toByteArray(); }
    private static List<String> names(Network n, InetAddress s, String name) { DatagramSocket d = null; try { d = new DatagramSocket(); n.bindSocket(d); d.setSoTimeout(3000); byte[] q = Names.question(name, 1, 4711), b = new byte[2048]; d.send(new DatagramPacket(q, q.length, s, 53)); DatagramPacket p = new DatagramPacket(b, b.length); d.receive(p); return Names.four(Arrays.copyOf(b, p.getLength())); } catch (IOException e) { return null; } finally { if (d != null) d.close(); } }
    /** What is worth a sign at the top of the phone, or null. */
    static String worst(JSONObject o) throws JSONException { JSONArray r = o.getJSONArray("rows"); for (int i = 0; i < r.length(); i++) { JSONObject x = r.getJSONObject(i); if (x.getInt("ok") == -2) switch (x.getString("k")) { case "middle": return "Somebody here stands between you and the pages you open. Do not sign in anywhere. Use your mobile data."; case "names": return "It sends names to wrong addresses. Do not sign in anywhere. Use your mobile data."; case "pages": return "It changes the pages that come to you. Use your mobile data."; case "lock": return "Its lock is an old one that anybody can open in minutes."; default: break; } } return null; }

    // ------------------------------------------------------------ this phone
    private static String get(Context c, String k) { String s = Settings.Secure.getString(c.getContentResolver(), k); return s == null ? "" : s; }
    private static JSONArray helpers(Context c, String k) { JSONArray a = new JSONArray(); Set<String> had = new HashSet<String>(); for (String s : get(c, k).split(":")) { ComponentName n = ComponentName.unflattenFromString(s); if (n == null || !had.add(n.getPackageName())) continue; try { ApplicationInfo i = c.getPackageManager().getApplicationInfo(n.getPackageName(), 0); if ((i.flags & (ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP)) == 0) a.put(c.getPackageManager().getApplicationLabel(i).toString()); } catch (PackageManager.NameNotFoundException e) { /* gone */ } } return a; }
    static JSONObject phone(Hub h) throws JSONException {
        Context c = h.c; JSONObject o = new JSONObject().put("rows", new JSONArray()).put("model", Hub.phone()).put("android", Build.VERSION.RELEASE); say(o, "screen", ((KeyguardManager) c.getSystemService(Context.KEYGUARD_SERVICE)).isDeviceSecure() ? 1 : -2, "");
        long age = -1; try { age = (System.currentTimeMillis() - new java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.US).parse(Build.VERSION.SECURITY_PATCH).getTime()) / 86400000L; } catch (Exception e) { /* not said */ } say(o, "patch", age < 0 ? 0 : age < 120 ? 1 : age < 400 ? -1 : -2, age < 0 ? "" : Build.VERSION.SECURITY_PATCH); say(o, "usb", Settings.Global.getInt(c.getContentResolver(), Settings.Global.ADB_ENABLED, 0) == 1 ? -1 : 1, "");
        boolean root = String.valueOf(Build.TAGS).contains("test-keys"); for (String p : new String[]{"/system/bin/su", "/system/xbin/su", "/sbin/su", "/system/sd/xbin/su", "/data/local/xbin/su", "/data/local/bin/su", "/system/app/Superuser.apk"}) if (new File(p).exists()) root = true; say(o, "root", root ? -2 : 1, "");
        JSONArray a = helpers(c, "enabled_accessibility_services"), b = helpers(c, "enabled_notification_listeners"); say(o, "hands", a.length() == 0 ? 1 : -1, join(a)); say(o, "eyes", b.length() == 0 ? 1 : -1, join(b)); List<String> ad = new ArrayList<String>(); List<ComponentName> l = ((DevicePolicyManager) c.getSystemService(Context.DEVICE_POLICY_SERVICE)).getActiveAdmins(); if (l != null) for (ComponentName n : l) try { ApplicationInfo i = c.getPackageManager().getApplicationInfo(n.getPackageName(), 0); if ((i.flags & ApplicationInfo.FLAG_SYSTEM) == 0) ad.add(c.getPackageManager().getApplicationLabel(i).toString()); } catch (PackageManager.NameNotFoundException e) { /* gone */ } say(o, "boss", ad.isEmpty() ? 1 : -1, join(new JSONArray(ad)));
        int ca = 0; String who = ""; try { KeyStore s = KeyStore.getInstance("AndroidCAStore"); s.load(null, null); for (String x : Collections.list(s.aliases())) if (x.startsWith("user:")) { ca++; who = ((X509Certificate) s.getCertificate(x)).getSubjectX500Principal().getName(); } } catch (Exception e) { ca = -1; } say(o, "seal", ca < 0 ? 0 : ca == 0 ? 1 : -1, who); return o;
    }
    private static String join(JSONArray a) throws JSONException { StringBuilder s = new StringBuilder(); for (int i = 0; i < a.length(); i++) s.append(i > 0 ? ", " : "").append(a.getString(i)); return s.toString(); }
    /** The page in the phone's settings where that is changed. */
    static Intent fix(Context c, String k) { String a = k.equals("screen") ? Settings.ACTION_SECURITY_SETTINGS : k.equals("patch") ? "android.settings.SYSTEM_UPDATE_SETTINGS" : k.equals("usb") ? Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS : k.equals("hands") ? Settings.ACTION_ACCESSIBILITY_SETTINGS : k.equals("eyes") ? "android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS" : k.equals("vpn") ? "android.net.vpn.SETTINGS" : k.equals("wifi") ? Settings.ACTION_WIFI_SETTINGS : Settings.ACTION_SECURITY_SETTINGS; Intent i = new Intent(a); return i.resolveActivity(c.getPackageManager()) == null ? new Intent(Settings.ACTION_SETTINGS) : i; }

    // ------------------------------------------------------------ the apps
    private static final String[][] CAN = {{"sms", "android.permission.READ_SMS", "android.permission.RECEIVE_SMS", "android.permission.SEND_SMS"}, {"mic", "android.permission.RECORD_AUDIO"}, {"cam", "android.permission.CAMERA"}, {"where", "android.permission.ACCESS_FINE_LOCATION"}, {"always", "android.permission.ACCESS_BACKGROUND_LOCATION"}, {"people", "android.permission.READ_CONTACTS"}, {"calls", "android.permission.READ_CALL_LOG", "android.permission.PROCESS_OUTGOING_CALLS", "android.permission.ANSWER_PHONE_CALLS"}, {"over", "android.permission.SYSTEM_ALERT_WINDOW"}, {"install", "android.permission.REQUEST_INSTALL_PACKAGES"}, {"files", "android.permission.MANAGE_EXTERNAL_STORAGE"}};
    private static final Set<String> SHOPS = new HashSet<String>(Arrays.asList("com.android.vending", "com.sec.android.app.samsungapps", "com.huawei.appmarket", "com.xiaomi.mipicks", "com.transsnet.store", "com.amazon.venezia", "org.fdroid.fdroid", "com.heytap.market", "com.vivo.appstore", "com.facebook.system"));
    private static Set<String> on(Context c, String k) { Set<String> s = new HashSet<String>(); for (String x : get(c, k).split(":")) { ComponentName n = ComponentName.unflattenFromString(x); if (n != null) s.add(n.getPackageName()); } return s; }
    static JSONObject app(Hub h, String p) throws Exception { return app(h.c, h.c.getPackageManager().getPackageInfo(p, PackageManager.GET_PERMISSIONS), on(h.c, "enabled_accessibility_services"), on(h.c, "enabled_notification_listeners"), bosses(h.c)); }
    private static Set<String> bosses(Context c) { Set<String> s = new HashSet<String>(); List<ComponentName> l = ((DevicePolicyManager) c.getSystemService(Context.DEVICE_POLICY_SERVICE)).getActiveAdmins(); if (l != null) for (ComponentName n : l) s.add(n.getPackageName()); return s; }
    private static JSONObject app(Context c, PackageInfo i, Set<String> hands, Set<String> eyes, Set<String> boss) throws JSONException {
        PackageManager m = c.getPackageManager(); if (i.applicationInfo == null || (i.applicationInfo.flags & ApplicationInfo.FLAG_SYSTEM) != 0 || i.packageName.equals(c.getPackageName())) return null; JSONArray can = new JSONArray(); Set<String> has = new HashSet<String>(); if (i.requestedPermissions != null) for (String[] k : CAN) for (int j = 1; j < k.length; j++) for (int x = 0; x < i.requestedPermissions.length; x++) if (i.requestedPermissions[x].equals(k[j]) && (k[0].equals("install") || k[0].equals("files") || k[0].equals("over") || (i.requestedPermissionsFlags[x] & PackageInfo.REQUESTED_PERMISSION_GRANTED) != 0) && has.add(k[0])) can.put(k[0]);
        String from = null; try { from = Build.VERSION.SDK_INT >= 30 ? m.getInstallSourceInfo(i.packageName).getInstallingPackageName() : m.getInstallerPackageName(i.packageName); } catch (Exception e) { /* not said */ } boolean shop = from != null && SHOPS.contains(from), hand = hands.contains(i.packageName), eye = eyes.contains(i.packageName), b = boss.contains(i.packageName); if (hand) can.put("hands"); if (eye) can.put("eyes"); if (b) can.put("boss");
        int r = Cloak.risk(shop, hand, eye, b, has, i.applicationInfo.targetSdkVersion); return new JSONObject().put("pkg", i.packageName).put("name", m.getApplicationLabel(i.applicationInfo).toString()).put("can", can).put("shop", shop).put("risk", r).put("at", i.firstInstallTime).put("old", i.applicationInfo.targetSdkVersion < 26);
    }
    static JSONObject apps(Hub h) throws JSONException { Context c = h.c; Set<String> a = on(c, "enabled_accessibility_services"), b = on(c, "enabled_notification_listeners"), d = bosses(c); JSONArray l = new JSONArray(); for (PackageInfo i : c.getPackageManager().getInstalledPackages(PackageManager.GET_PERMISSIONS)) { JSONObject o = app(c, i, a, b, d); if (o != null) l.put(o); } return new JSONObject().put("apps", l); }
    static byte[] icon(Context c, String p) throws IOException { try { android.graphics.drawable.Drawable d = c.getPackageManager().getApplicationIcon(p); android.graphics.Bitmap b = android.graphics.Bitmap.createBitmap(96, 96, android.graphics.Bitmap.Config.ARGB_8888); d.setBounds(0, 0, 96, 96); d.draw(new android.graphics.Canvas(b)); ByteArrayOutputStream o = new ByteArrayOutputStream(); b.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, o); return o.toByteArray(); } catch (PackageManager.NameNotFoundException e) { throw new IOException("gone"); } }

    // ------------------------------------------------------------ behind a link: where it leads, without opening it
    static JSONObject peek(String u) throws JSONException { return Cloak.peek(u); }
}
