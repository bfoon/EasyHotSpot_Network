package gm.easysolutions.pocket;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import java.net.UnknownHostException;
import java.security.cert.X509Certificate;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

/** The parts of looking that need no Android: what an app's powers add up to, and where a link leads. */
final class Cloak {
    /** 0 to 100. The worst is the recipe of the programs that empty bank accounts: not from a shop, may press buttons for you, reads your messages. */
    static int risk(boolean shop, boolean hands, boolean eyes, boolean boss, Set<String> can, int target) { int r = shop ? 0 : 25; if (hands) r += shop ? 15 : 40; if (eyes) r += shop ? 5 : 15; if (boss) r += shop ? 10 : 25; if (can.contains("sms")) r += shop ? 8 : 20; if (can.contains("over")) r += shop ? 2 : 10; if (can.contains("install")) r += shop ? 2 : 8; if (can.contains("always")) r += 6; if (can.contains("calls")) r += 5; if (can.contains("mic") && can.contains("cam") && can.contains("where")) r += shop ? 3 : 8; if (target < 26) r += 10; return Math.min(100, r); }

    /** Not into the home network: a link must not be able to make this phone knock at a router. */
    static boolean outside(String host) throws UnknownHostException { for (InetAddress a : InetAddress.getAllByName(host)) { byte[] b = a.getAddress(); if (a.isLoopbackAddress() || a.isAnyLocalAddress() || a.isLinkLocalAddress() || a.isSiteLocalAddress() || a.isMulticastAddress() || b.length == 16 && (b[0] & 0xfe) == 0xfc || b.length == 4 && (b[0] & 255) == 100 && (b[1] & 0xc0) == 64) return false; } return true; }
    private static final Pattern TITLE = Pattern.compile("<title[^>]*>([^<]{1,200})", Pattern.CASE_INSENSITIVE), SECRET = Pattern.compile("type\\s*=\\s*[\"']?password", Pattern.CASE_INSENSITIVE), FORM = Pattern.compile("<form[^>]*action\\s*=\\s*[\"']?(https?://[^\"'\\s>]+)", Pattern.CASE_INSENSITIVE), JUMP = Pattern.compile("http-equiv\\s*=\\s*[\"']?refresh[\"']?[^>]*url\\s*=\\s*[\"']?([^\"'>\\s]+)", Pattern.CASE_INSENSITIVE);
    static JSONObject peek(String u) throws JSONException {
        JSONArray way = new JSONArray(); JSONObject o = new JSONObject().put("way", way); try { for (int i = 0; i < 8; i++) { URL x = new URL(u); way.put(u); if (!x.getProtocol().matches("https?")) return o.put("other", x.getProtocol()); if (!outside(x.getHost())) return o.put("home", true); HttpURLConnection c = (HttpURLConnection) x.openConnection(); c.setInstanceFollowRedirects(false); c.setConnectTimeout(8000); c.setReadTimeout(8000); c.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"); c.setRequestProperty("Accept", "text/html,*/*;q=0.8");
                    try { int s = c.getResponseCode(); String l = c.getHeaderField("Location"); if (s >= 300 && s < 400 && l != null) { u = new URL(x, l).toString(); continue; } o.put("status", s); String t = String.valueOf(c.getContentType()); o.put("type", t.split(";")[0]); String f = c.getHeaderField("Content-Disposition"); if (f != null && f.toLowerCase().contains("attachment")) o.put("file", f.replaceAll("(?i).*filename\\*?=(?:utf-8'')?\"?([^\";]+).*", "$1")); if (c instanceof HttpsURLConnection) { X509Certificate z = (X509Certificate) ((HttpsURLConnection) c).getServerCertificates()[0]; o.put("days", (System.currentTimeMillis() - z.getNotBefore().getTime()) / 86400000L); }
                        if (t.contains("html")) { InputStream in = s < 400 ? c.getInputStream() : c.getErrorStream(); ByteArrayOutputStream b = new ByteArrayOutputStream(); if (in != null) { byte[] k = new byte[8192]; int n; while (b.size() < 300000 && (n = in.read(k)) > 0) b.write(k, 0, n); in.close(); } String p = b.toString("UTF-8"); Matcher m = JUMP.matcher(p); if (m.find() && i < 7 && !p.substring(0, m.start()).toLowerCase().contains("<noscript")) { u = new URL(x, m.group(1).replace("&amp;", "&")).toString(); continue; } m = TITLE.matcher(p); if (m.find()) o.put("title", m.group(1).trim().replaceAll("\\s+", " ")); if (SECRET.matcher(p).find()) o.put("secret", true); m = FORM.matcher(p); if (m.find()) o.put("sends", new URL(m.group(1)).getHost()); } return o; } finally { c.disconnect(); } } return o.put("loop", true); }
        catch (SSLException e) { return o.put("broken", true); } catch (UnknownHostException e) { return o.put("nowhere", true); } catch (IOException e) { return o.put("silent", true); } catch (RuntimeException e) { return o.put("silent", true); }
    }
}
