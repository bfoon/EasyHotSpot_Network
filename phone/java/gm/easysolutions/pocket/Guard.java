package gm.easysolutions.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.VpnService;
import android.os.Build;
import android.os.ParcelFileDescriptor;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URL;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** The gate of EasyProtect. Android sends every question for an internet name through here, and nothing else: what an app then says to that
 *  address goes its own way, and is never read. Closed, everything goes in here and nothing comes out. */
public class Guard extends VpnService {
    private static final String ME = "10.215.173.1", DNS = "10.215.173.2", ME6 = "fd00:e5:9a::1", DNS6 = "fd00:e5:9a::2";
    static final String[][] LISTS = {{"danger", "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/tif.mini-onlydomains.txt", "https://raw.githubusercontent.com/durablenapkin/scamblocklist/master/hosts.txt"}, {"ads", "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts"}};
    static volatile Guard one; static final Names.List0 danger = new Names.List0(), ads = new Names.List0(); private static boolean loaded; static volatile boolean shut;
    private static final ArrayDeque<JSONObject> log = new ArrayDeque<JSONObject>(); private static final ArrayDeque<JSONObject> fresh = new ArrayDeque<JSONObject>();

    private Hub h; private volatile ParcelFileDescriptor tun; private volatile int turn; private ExecutorService work; private final Names.Kept kept = new Names.Kept(); private ConnectivityManager net; private ConnectivityManager.NetworkCallback watch; private BroadcastReceiver apps; private volatile Network under; private volatile List<InetAddress> theirs = new java.util.ArrayList<InetAddress>(); private final Map<String, int[]> odd = new HashMap<String, int[]>(); private volatile long bad; private volatile String via = "";

    // ------------------------------------------------------------ on, off, closed
    static JSONObject rules(Hub h) throws JSONException { JSONObject r = new JSONObject(h.plain.getString("guard", "{}")); if (!r.has("ads")) r.put("ads", false); if (!r.has("open")) r.put("open", true); if (!r.has("who")) r.put("who", "quad9"); return r; }
    static void start(Context c, boolean close) { shut = close; Hub.of(c).plain.edit().putBoolean("guardon", true).putBoolean("shut", close).apply(); c.startForegroundService(new Intent(c, Guard.class)); }
    static void stop(Context c) { shut = false; Hub.of(c).plain.edit().putBoolean("guardon", false).putBoolean("shut", false).apply(); Guard g = one; if (g != null) g.end(); }
    static JSONObject state(Hub h) throws JSONException { Guard g = one; synchronized (Guard.class) { lists(h.c); } return new JSONObject().put("on", g != null && g.tun != null).put("shut", g != null && shut).put("via", g == null ? "" : g.via).put("seen", h.plain.getLong("seen", 0)).put("stopped", h.plain.getLong("stopped", 0)).put("since", h.plain.getLong("since", 0)).put("danger", danger.size()).put("adnames", ads.size()).put("listed", h.plain.getLong("listed", 0)).put("set", rules(h)).put("let", new JSONArray(h.plain.getStringSet("let", new HashSet<String>()))).put("mine", new JSONArray(h.plain.getStringSet("mine", new HashSet<String>()))); }
    private static synchronized void lists(Context c) { if (loaded) return; loaded = true; danger.load(new File(c.getFilesDir(), "danger.l")); ads.load(new File(c.getFilesDir(), "ads.l")); }
    static JSONArray log() { JSONArray a = new JSONArray(); synchronized (log) { for (JSONObject o : log) a.put(o); } return a; }

    @Override public int onStartCommand(Intent in, int f, int id) {
        h = Hub.of(this); if (in != null && SERVICE_INTERFACE.equals(in.getAction()) || in == null) { shut = h.plain.getBoolean("shut", false); h.plain.edit().putBoolean("guardon", true).apply(); }     // Android's "always-on", or it woke us up again
        note(); if (one == null) { one = this; work = new ThreadPoolExecutor(2, 24, 20, TimeUnit.SECONDS, new SynchronousQueue<Runnable>(), new ThreadPoolExecutor.DiscardPolicy()); if (h.plain.getLong("since", 0) == 0) h.plain.edit().putLong("since", System.currentTimeMillis()).apply(); lists(this); look(); }
        if (!open()) { end(); return START_NOT_STICKY; } tell(); return START_STICKY;
    }
    private boolean open() {
        try { Builder b = new Builder().setSession(getString(R.string.app)).addAddress(ME, 30).addAddress(ME6, 126).addDnsServer(DNS).addDnsServer(DNS6).setMtu(1500).setBlocking(true).setConfigureIntent(PendingIntent.getActivity(this, 1, new Intent(this, Main.class), PendingIntent.FLAG_IMMUTABLE)); if (Build.VERSION.SDK_INT >= 29) b.setMetered(false); b.addDisallowedApplication(getPackageName());
            if (shut) { b.addRoute("0.0.0.0", 0).addRoute("::", 0); for (String p : h.plain.getStringSet("open", new HashSet<String>())) try { b.addDisallowedApplication(p); } catch (PackageManager.NameNotFoundException e) { /* it is gone */ } } else b.addRoute(DNS, 32).addRoute(DNS6, 128);
            ParcelFileDescriptor n = b.establish(), old = tun; if (n == null) return false; tun = n; final int my = ++turn; if (old != null) old.close(); kept.clear(); new Thread("gate") { @Override public void run() { read(my); } }.start(); return true; }
        catch (Exception e) { return false; }
    }
    private void end() { ParcelFileDescriptor t = tun; tun = null; turn++; one = null; try { if (t != null) t.close(); } catch (IOException e) { /* closed */ } if (watch != null) try { net.unregisterNetworkCallback(watch); } catch (RuntimeException e) { /* it was off */ } watch = null; if (apps != null) try { unregisterReceiver(apps); } catch (RuntimeException e) { /* the same */ } apps = null; if (work != null) work.shutdownNow(); h.tell("guard", new JSONObject()); stopForeground(true); stopSelf(); }
    @Override public void onRevoke() { h.plain.edit().putBoolean("guardon", false).apply(); warn("gate", "The gate is open", "Another VPN took its place, or you switched it off in the settings. EasyProtect is not watching now."); end(); }
    @Override public void onDestroy() { if (one == this) end(); super.onDestroy(); }
    private void tell() { try { h.tell("guard", state(h)); } catch (JSONException e) { /* never */ } note(); }

    // ------------------------------------------------------------ every question for a name
    private void read(int my) {
        ParcelFileDescriptor t = tun; if (t == null) return; FileInputStream in = new FileInputStream(t.getFileDescriptor()); final FileOutputStream out = new FileOutputStream(t.getFileDescriptor()); byte[] b = new byte[32767]; int n;
        try { while (turn == my && (n = in.read(b)) >= 0) { if (n == 0) continue; final Names.Ask a = Names.read(b, n); if (a == null || shut && !a.name.isEmpty()) { if (a != null) send(out, a, Names.no(a, 2)); continue; } work.execute(new Runnable() { public void run() { one(a, out); } }); } } catch (IOException e) { /* closed */ }
        if (turn == my && one == this) { tun = null; if (!open()) end(); }
    }
    private void send(FileOutputStream o, Names.Ask a, byte[] r) { try { byte[] p = Names.pack(a, r); synchronized (o) { o.write(p); } } catch (IOException e) { /* closed meanwhile */ } }
    private void one(Names.Ask a, FileOutputStream out) {
        String n = a.name; if (n.equals("use-application-dns.net") || n.equals("mask.icloud.com") || n.equals("mask-h2.icloud.com")) { send(out, a, Names.no(a, 3)); return; }      // the sign for browsers: leave the names to this phone
        String why = why(n); if (why != null) { send(out, a, Names.no(a, 3)); row(a, why); return; }
        String k = n + "|" + a.type; long now = System.currentTimeMillis(); byte[] r = kept.get(k, now); if (r == null) { r = Names.home(n) ? plain(a) : ask(a); if (r != null && (r[3] & 15) != 2) kept.put(k, r, now); }
        if (r == null) { send(out, a, Names.no(a, 2)); return; } send(out, a, Names.with(r, a.id)); if (a.type == 1 || a.type == 28 && !seen(n)) row(a, "ok"); if (Names.odd(n)) dice(n);
    }
    private String why(String n) { Set<String> let = h.plain.getStringSet("let", new HashSet<String>()); for (String x = n; ; ) { if (let.contains(x)) return null; int i = x.indexOf('.'); if (i < 0) break; x = x.substring(i + 1); } for (String x = n; ; ) { if (h.plain.getStringSet("mine", new HashSet<String>()).contains(x)) return "mine"; int i = x.indexOf('.'); if (i < 0) break; x = x.substring(i + 1); } if (danger.has(n)) return "danger"; try { if (ads.size() > 0 && rules(h).optBoolean("ads") && ads.has(n)) return "ads"; } catch (JSONException e) { /* none */ } return null; }
    private final Map<String, Long> last = new java.util.LinkedHashMap<String, Long>() { @Override protected boolean removeEldestEntry(Map.Entry<String, Long> e) { return size() > 400; } };
    private synchronized boolean seen(String n) { Long t = last.get(n); return t != null && System.currentTimeMillis() - t < 15000; }
    private void row(Names.Ask a, String what) {
        long now = System.currentTimeMillis(); synchronized (this) { Long t = last.get(a.name); last.put(a.name, now); if (t != null && now - t < (what.equals("ok") ? 2500 : 15000)) return; if (!what.equals("ok")) h.plain.edit().putLong("stopped", h.plain.getLong("stopped", 0) + 1).apply(); h.plain.edit().putLong("seen", h.plain.getLong("seen", 0) + 1).apply(); } String who = app(a);
        try { JSONObject o = new JSONObject().put("t", now).put("name", a.name).put("what", what).put("app", who); synchronized (log) { log.addFirst(o); while (log.size() > 300) log.removeLast(); } boolean go; synchronized (fresh) { go = fresh.isEmpty(); fresh.add(o); } if (go && h.seen()) h.main.postDelayed(new Runnable() { public void run() { JSONArray l = new JSONArray(); synchronized (fresh) { for (JSONObject x : fresh) l.put(x); fresh.clear(); } try { h.tell("dns", new JSONObject().put("rows", l)); } catch (JSONException e) { /* never */ } } }, 300); else if (go) synchronized (fresh) { fresh.clear(); }
            if (what.equals("danger") && now - bad > 60000) { bad = now; warn("stop", "Stopped at the gate", a.name + " is known as dangerous." + (who.isEmpty() ? "" : " " + who + " wanted to go there.")); } } catch (JSONException e) { /* never */ }
    }
    private String app(Names.Ask a) { if (Build.VERSION.SDK_INT < 29) return ""; try { int u = net.getConnectionOwnerUid(17, new InetSocketAddress(InetAddress.getByAddress(a.src), a.sport), new InetSocketAddress(InetAddress.getByAddress(a.dst), 53)); if (u < 10000) return ""; String[] p = getPackageManager().getPackagesForUid(u); return p == null ? "" : getPackageManager().getApplicationLabel(getPackageManager().getApplicationInfo(p[0], 0)).toString(); } catch (Exception e) { return ""; } }
    private void dice(String n) { String r = Names.roof(n); synchronized (odd) { int[] k = odd.get(r); int m = (int) (System.currentTimeMillis() / 60000); if (k == null || k[0] != m) odd.put(r, k = new int[]{m, 0}); if (odd.size() > 500) odd.clear(); if (++k[1] == 40) warn("dice", "Something talks in riddles", "Many strange names under " + r + " in one minute. Programs that steal data sometimes hide it in names like these. Look at what you installed last."); } }

    // ------------------------------------------------------------ who knows the answer: over a sealed line, so that this network can neither read nor change it
    private static final String[][] WHO = {{"quad9", "https://dns.quad9.net/dns-query", "https://9.9.9.9/dns-query"}, {"cloudflare", "https://security.cloudflare-dns.com/dns-query"}}; private volatile int first;
    private byte[] ask(Names.Ask a) {
        String who = "quad9"; boolean open = true; try { JSONObject r = rules(h); who = r.optString("who"); open = r.optBoolean("open"); } catch (JSONException e) { /* as it is */ } java.util.ArrayList<String[]> l = new java.util.ArrayList<String[]>(); for (String[] w : WHO) if (w[0].equals(who)) for (int i = 1; i < w.length; i++) l.add(new String[]{w[0], w[i]}); for (String[] w : WHO) if (!w[0].equals(who)) for (int i = 1; i < w.length; i++) l.add(new String[]{w[0], w[i]});
        int f = first; for (int i = 0; i < l.size(); i++) { String[] w = l.get((i + f) % l.size()); byte[] r = sealed(w[1], a); if (r != null) { if (i > 0) first = (i + f) % l.size(); say(w[0]); return r; } } first = 0; if (!open) { say("none"); return null; } byte[] r = plain(a); if (r != null) say("open"); return r;
    }
    private void say(String v) { if (!v.equals(via)) { boolean was = via.equals("open") || v.equals("open") || via.isEmpty(); via = v; if (was) tell(); } }
    private byte[] sealed(String u, Names.Ask a) { try { Network n = under; HttpURLConnection c = (HttpURLConnection) (n == null ? new URL(u).openConnection() : n.openConnection(new URL(u))); c.setConnectTimeout(2500); c.setReadTimeout(4000); c.setRequestMethod("POST"); c.setDoOutput(true); c.setRequestProperty("Content-Type", "application/dns-message"); c.setRequestProperty("Accept", "application/dns-message"); byte[] q = Names.with(a.dns, 0); c.setFixedLengthStreamingMode(q.length); OutputStream o = c.getOutputStream(); o.write(q); o.close(); if (c.getResponseCode() != 200) { c.disconnect(); return null; } byte[] r = Net.all(c.getInputStream()); return Names.fits(a, r) ? r : null; } catch (IOException e) { return null; } catch (RuntimeException e) { return null; } }
    private byte[] plain(Names.Ask a) { for (InetAddress s : theirs) { DatagramSocket d = null; try { d = new DatagramSocket(); protect(d); Network n = under; if (n != null) n.bindSocket(d); d.setSoTimeout(2500); d.connect(s, 53); int id = new java.security.SecureRandom().nextInt(65536); byte[] q = Names.with(a.dns, id), b = new byte[4096]; d.send(new DatagramPacket(q, q.length)); DatagramPacket p = new DatagramPacket(b, b.length); d.receive(p); byte[] r = java.util.Arrays.copyOf(b, p.getLength()); if (Names.fits(a, r) && ((r[0] & 255) << 8 | r[1] & 255) == id) return r; } catch (IOException e) { /* the next one */ } finally { if (d != null) d.close(); } } return null; }

    // ------------------------------------------------------------ another network, another app
    private void look() {
        net = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE); watch = new ConnectivityManager.NetworkCallback() { private Network had;
            @Override public void onLinkPropertiesChanged(Network n, LinkProperties p) { if (best(n)) { under = n; theirs = p.getDnsServers(); } }
            @Override public void onCapabilitiesChanged(final Network n, NetworkCapabilities c) { if (!best(n)) return; under = n; if (n.equals(had) || !c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return; had = n; kept.clear(); first = 0; LinkProperties p = net.getLinkProperties(n); if (p != null) theirs = p.getDnsServers(); new Thread() { @Override public void run() { try { Thread.sleep(4000); JSONObject r = Look.net(h, n); h.tell("net", r); String w = Look.worst(r); if (w != null) warn("net", "Careful with this Wi-Fi", w); } catch (Exception e) { /* it left again */ } } }.start(); }
            @Override public void onLost(Network n) { if (n.equals(under)) { under = null; Network o = pick(); if (o != null) { under = o; LinkProperties p = net.getLinkProperties(o); if (p != null) theirs = p.getDnsServers(); } } } };
        net.registerNetworkCallback(new NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN).build(), watch);
        apps = new BroadcastReceiver() { @Override public void onReceive(Context c, Intent i) { final String p = i.getData() == null ? null : i.getData().getSchemeSpecificPart(); if (p == null || i.getBooleanExtra(Intent.EXTRA_REPLACING, false)) return; new Thread() { @Override public void run() { try { JSONObject a = Look.app(h, p); if (a != null && a.optInt("risk") >= 50) warn("app", a.getString("name") + " can do a lot", "You just installed it. Open EasyProtect and see what it may do."); h.tell("newapp", new JSONObject()); } catch (Exception e) { /* gone again */ } } }.start(); } }; IntentFilter f = new IntentFilter(Intent.ACTION_PACKAGE_ADDED); f.addDataScheme("package"); registerReceiver(apps, f);
        new Thread() { @Override public void run() { try { Thread.sleep(2500); while (one == Guard.this) { if (System.currentTimeMillis() - h.plain.getLong("listed", 0) > 86400000L) try { fetch(h); tell(); } catch (Exception e) { /* in an hour */ } Thread.sleep(3600000); } } catch (InterruptedException e) { /* ended */ } } }.start();
    }
    private Network pick() { for (Network n : net.getAllNetworks()) { NetworkCapabilities c = net.getNetworkCapabilities(n); if (c != null && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN) && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return n; } return null; }
    /** Wi-Fi goes before mobile data, as Android does it. */
    private boolean best(Network n) { Network u = under; if (u == null || u.equals(n)) return true; NetworkCapabilities a = net.getNetworkCapabilities(u), b = net.getNetworkCapabilities(n); return a == null || b != null && !b.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) || a.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR); }

    /** The lists of dangerous names, once a day. A list that came half, or is suddenly tiny, does not take the place of a good one. */
    static synchronized void fetch(Hub h) throws IOException, JSONException { for (String[] l : LISTS) { if (l[0].equals("ads") && !rules(h).optBoolean("ads")) continue; long[][] to = {new long[65536]}; int n = 0; for (int i = 1; i < l.length; i++) { HttpURLConnection c = (HttpURLConnection) new URL(l[i]).openConnection(); c.setConnectTimeout(15000); c.setReadTimeout(60000); try { if (c.getResponseCode() == 200) { InputStream in = c.getInputStream(); try { n = Names.lines(in, to, n); } finally { in.close(); } } else if (i == 1) throw new IOException("The list did not come (" + c.getResponseCode() + ")."); } finally { c.disconnect(); } } Names.List0 t = l[0].equals("ads") ? ads : danger; lists(h.c); if (n < 1000 || n < t.size() / 3) throw new IOException("The list that came was not complete."); t.take(to[0], n); t.save(new File(h.c.getFilesDir(), l[0] + ".l")); } h.plain.edit().putLong("listed", System.currentTimeMillis()).apply(); Guard g = one; if (g != null) g.kept.clear(); }
    static void changed() { Guard g = one; if (g != null) { g.kept.clear(); g.first = 0; } }

    // ------------------------------------------------------------ signs
    static void channels(Context c) { NotificationManager m = (NotificationManager) c.getSystemService(NOTIFICATION_SERVICE); m.createNotificationChannel(new NotificationChannel("gate", "The gate is watched", NotificationManager.IMPORTANCE_MIN)); m.createNotificationChannel(new NotificationChannel("warn", "Warnings", NotificationManager.IMPORTANCE_HIGH)); }
    private PendingIntent into(String a) { return PendingIntent.getActivity(this, a.hashCode(), new Intent(this, Main.class).setAction("go." + a).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT); }
    private void note() { channels(this); Notification n = new Notification.Builder(this, "gate").setSmallIcon(R.drawable.sign).setContentTitle(shut ? "The gate is closed" : "The gate is watched").setContentText(shut ? "Nothing goes in or out." : via.equals("open") ? "This network does not let sealed questions through. Names travel open." : h.plain.getLong("stopped", 0) + " stopped so far").setContentIntent(into("gate")).setOngoing(true).setShowWhen(false).build(); if (Build.VERSION.SDK_INT >= 34) startForeground(9, n, 1 << 30); else startForeground(9, n); }
    private void warn(String k, String t, String s) { channels(this); ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(k, 2, new Notification.Builder(this, "warn").setSmallIcon(R.drawable.sign).setContentTitle(t).setContentText(s).setStyle(new Notification.BigTextStyle().bigText(s)).setContentIntent(into(k)).setAutoCancel(true).build()); }
}
