package gm.easysolutions.pocket;

import android.content.Context;
import android.net.wifi.WifiManager;

import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** "Who is there?" on this network. Boxes answer with their name (apps/core/desktop.py). */
final class Seek {
    private static volatile boolean on, any;
    static void go(final Hub h) { if (on) return; on = true; any = false; new Thread() { @Override public void run() { WifiManager.MulticastLock l = null; try { l = ((WifiManager) h.c.getSystemService(Context.WIFI_SERVICE)).createMulticastLock("ehs"); l.acquire(); ask(h); } catch (Exception e) { /* no network: type the address */ } finally { if (l != null && l.isHeld()) l.release(); on = false; } } }.start(); }
    private static void ask(Hub h) throws Exception {
        DatagramSocket s = new DatagramSocket(); try { s.setBroadcast(true); s.setSoTimeout(1200); byte[] q = "{\"ehs\":\"who\"}".getBytes("UTF-8"); byte[] b = new byte[8192]; long end = System.currentTimeMillis() + 9000; int n = 0; boolean swept = false;
            while (System.currentTimeMillis() < end) { if (n++ % 2 == 0) for (InetAddress a : all()) try { s.send(new DatagramPacket(q, q.length, a, 5680)); } catch (Exception e) { /* the next one */ } try { while (true) { DatagramPacket p = new DatagramPacket(b, b.length); s.receive(p); JSONObject j = new JSONObject(new String(p.getData(), 0, p.getLength(), "UTF-8")); if (!"easyhotspot".equals(j.optString("app")) || j.optBoolean("new")) continue; any = true; here(h, j, p.getAddress().getHostAddress()); } } catch (SocketTimeoutException e) { if (n == 2 && !any && !swept) { swept = true; sweep(h); } } catch (org.json.JSONException e) { /* somebody else's */ } } } finally { s.close(); }
    }
    private static void here(Hub h, JSONObject j, String from) throws org.json.JSONException { h.net.moved(j.optString("aid"), from, j.optString("fp")); h.tell("found", new JSONObject().put("name", j.optString("name", from)).put("aid", j.optString("aid")).put("from", from)); }
    /** Many routers keep such a call from crossing between phones and cables. Then every address of this network is asked, one by one. */
    private static void sweep(final Hub h) throws Exception {
        final java.util.concurrent.ExecutorService w = java.util.concurrent.Executors.newFixedThreadPool(40); for (NetworkInterface i : Collections.list(NetworkInterface.getNetworkInterfaces())) if (i.isUp() && !i.isLoopback()) for (InterfaceAddress a : i.getInterfaceAddresses()) { byte[] b = a.getAddress().getAddress(); if (b.length != 4 || !a.getAddress().isSiteLocalAddress() || a.getBroadcast() == null) continue; String s = (b[0] & 255) + "." + (b[1] & 255) + "." + (b[2] & 255) + ".";
            for (int k = 1; k < 255; k++) if (k != (b[3] & 255)) { final String at = s + k; w.execute(new Runnable() { public void run() { java.net.HttpURLConnection c = null; try { c = (java.net.HttpURLConnection) new java.net.URL("http://" + at + "/api/v1/desktop/hello").openConnection(); c.setConnectTimeout(900); c.setReadTimeout(4000); c.setInstanceFollowRedirects(false); if (c.getResponseCode() != 200) return; JSONObject j = new JSONObject(new String(Net.all(c.getInputStream()), "UTF-8")); if ("easyhotspot".equals(j.optString("app")) && !j.optBoolean("new")) here(h, j, at); } catch (Exception e) { /* not that one */ } finally { if (c != null) c.disconnect(); } } }); } }
        w.shutdown();
    }
    private static List<InetAddress> all() throws Exception { List<InetAddress> l = new ArrayList<InetAddress>(); l.add(InetAddress.getByName("255.255.255.255")); for (NetworkInterface i : Collections.list(NetworkInterface.getNetworkInterfaces())) if (i.isUp() && !i.isLoopback()) for (InterfaceAddress a : i.getInterfaceAddresses()) if (a.getBroadcast() != null) l.add(a.getBroadcast()); return l; }
}
