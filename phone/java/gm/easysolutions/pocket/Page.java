package gm.easysolutions.pocket;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.net.http.SslCertificate;
import android.net.http.SslError;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

/** A page of the box itself: a letter, a table, the workflow with its drawing. Signed in already. It has no way to the phone. */
public class Page extends Activity {
    private WebView w; private Hub h; private String base = ""; private ValueCallback<Uri[]> pick;
    @SuppressLint("SetJavaScriptEnabled") @Override protected void onCreate(Bundle b) {
        super.onCreate(b); h = Hub.of(this); String p = getIntent().getStringExtra("path"); final String path = p != null && p.startsWith("/") && !p.startsWith("//") ? p : "/files/"; w = new WebView(this); w.setFitsSystemWindows(true); setContentView(w); WebSettings s = w.getSettings(); s.setJavaScriptEnabled(true); s.setDomStorageEnabled(true); s.setAllowFileAccess(false); s.setAllowContentAccess(false); s.setUseWideViewPort(true); s.setLoadWithOverviewMode(true); s.setBuiltInZoomControls(true); s.setDisplayZoomControls(false); s.setUserAgentString(s.getUserAgentString() + " " + h.net.agent.split(" ")[0]);
        w.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest q) { String u = q.getUrl().toString(); if (u.startsWith(base + "/") || u.equals(base)) return false; String c = q.getUrl().getScheme(); if ("https".equals(c) || "http".equals(c) || "mailto".equals(c) || "tel".equals(c)) try { startActivity(new Intent(Intent.ACTION_VIEW, q.getUrl())); } catch (RuntimeException e) { /* nobody opens it */ } return true; }
            @SuppressLint("WebViewClientOnReceivedSslError") @Override public void onReceivedSslError(WebView v, SslErrorHandler g, SslError e) { String pin = h.net.keep.get("pin"); byte[] c = SslCertificate.saveState(e.getCertificate()).getByteArray("x509-certificate"); if (e.getUrl().startsWith(base + "/") && !pin.isEmpty() && c != null && pin.equals(Net.sha(c))) g.proceed(); else g.cancel(); }      // only the box's own certificate, byte for byte
        });
        w.setWebChromeClient(new WebChromeClient() { @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams q) { if (pick != null) pick.onReceiveValue(null); pick = cb; try { startActivityForResult(q.createIntent(), 6); return true; } catch (RuntimeException e) { pick = null; return false; } } });
        w.setDownloadListener(new DownloadListener() { public void onDownloadStart(String u, String a, String disp, String mime, long len) { String id = u.replaceAll("^.*/files/([0-9a-fA-F-]{32,36})/.*$", "$1"); if (!u.startsWith(base + "/api/v1/files/files/") || id.equals(u)) { Toast.makeText(Page.this, "Open it in Files and press Save on this phone.", Toast.LENGTH_LONG).show(); return; } try { Carry.of(h).down(new org.json.JSONArray().put(new org.json.JSONArray().put(id).put(android.webkit.URLUtil.guessFileName(u, disp, mime))), Disk.of(h).own()); Toast.makeText(Page.this, "It goes to Download/EHS.", Toast.LENGTH_SHORT).show(); } catch (org.json.JSONException e) { /* never */ } } });
        new Thread() { @Override public void run() { try { final String at = h.net.base(); runOnUiThread(new Runnable() { public void run() { if (isDestroyed()) return; base = at; CookieManager c = CookieManager.getInstance(); c.setAcceptThirdPartyCookies(w, false); String sec = at.startsWith("https") ? "; Secure" : ""; for (String k : h.net.cookies(at.equals(h.net.away())).split("; ")) if (k.contains("=")) c.setCookie(at, k + "; Path=/" + sec + (k.startsWith("ehs_csrf") ? "" : "; HttpOnly") + "; SameSite=Lax"); w.loadUrl(at + path); } }); } catch (Exception e) { runOnUiThread(new Runnable() { public void run() { Toast.makeText(Page.this, "Your box does not answer now.", Toast.LENGTH_LONG).show(); finish(); } }); } } }.start();
    }
    @Override protected void onActivityResult(int q, int r, Intent d) { if (q == 6 && pick != null) { pick.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(r, d)); pick = null; } }
    @Override public void onBackPressed() { if (w.canGoBack()) w.goBack(); else super.onBackPressed(); }
    @Override protected void onDestroy() { w.destroy(); super.onDestroy(); }
}
