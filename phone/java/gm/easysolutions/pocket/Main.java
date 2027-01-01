package gm.easysolutions.pocket;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.IntentSender;
import android.content.res.Configuration;
import android.database.Cursor;
import android.graphics.Color;
import android.hardware.biometrics.BiometricPrompt;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import android.view.View;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.LinkedBlockingQueue;

/** The window. */
public class Main extends Activity implements Hub.Ear {
    WebView w; Serve serve; private Hub h; long opened; String text = "", where = ""; final List<File> given = new ArrayList<File>(); private boolean ready; private ValueCallback<Uri[]> pick; private boolean asking;
    private final LinkedBlockingQueue<Integer> came = new LinkedBlockingQueue<Integer>();

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"}) @Override protected void onCreate(Bundle b) {
        super.onCreate(b); h = Hub.of(this); serve = new Serve(h); boolean dark = h.photos || h.protect || (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES; int bg = h.photos ? 0xff0c100f : h.protect ? 0xff15110e : h.chat ? (dark ? 0xff0f1122 : 0xffeef0f6) : h.meet ? (dark ? 0xff11150b : 0xfff1f4ea) : dark ? 0xff0e1512 : 0xfff3f5f0; getWindow().setStatusBarColor(bg); getWindow().setNavigationBarColor(bg); getWindow().getDecorView().setSystemUiVisibility(dark ? 0 : View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        w = new WebView(this); w.setBackgroundColor(bg); w.setFitsSystemWindows(true); setContentView(w); WebSettings s = w.getSettings(); s.setJavaScriptEnabled(true); s.setDomStorageEnabled(true); s.setAllowFileAccess(false); s.setAllowContentAccess(false); s.setMediaPlaybackRequiresUserGesture(false); s.setSupportMultipleWindows(false); s.setTextZoom(Math.round(Math.min(1.3f, getResources().getConfiguration().fontScale) * 100));
        w.addJavascriptInterface(new Bridge(this), "Ehs");
        w.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest q) { String c = q.getUrl().getScheme(); return "https".equals(c) || "http".equals(c) ? serve.answer(q) : null; }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest q) { return !q.getUrl().toString().equals(Serve.HOME); }     // no other page in this window, ever
            @Override public void onPageFinished(WebView v, String u) { ready = true; }
            @Override public boolean onRenderProcessGone(WebView v, android.webkit.RenderProcessGoneDetail d) { recreate(); return true; }
        });
        w.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) { return choose(cb, p); }
            @Override public void onPermissionRequest(final PermissionRequest r) { List<String> ok = new ArrayList<String>(); if ((h.chat || h.meet) && Serve.HOST.equals(r.getOrigin().getHost())) for (String s : r.getResources()) if (s.equals(PermissionRequest.RESOURCE_AUDIO_CAPTURE) && may("RECORD_AUDIO") || s.equals(PermissionRequest.RESOURCE_VIDEO_CAPTURE) && may("CAMERA")) ok.add(s); if (ok.isEmpty()) r.deny(); else r.grant(ok.toArray(new String[0])); }
        });
        h.listen(this); w.loadUrl(Serve.HOME); take(getIntent()); new Thread() { @Override public void run() { serve.tidy(); } }.start(); Timer.plan(this);
        if (!h.photos && !h.protect && Build.VERSION.SDK_INT >= 33 && h.net.in() && !h.plain.getBoolean("asked", false)) { h.plain.edit().putBoolean("asked", true).apply(); requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 2); }
    }
    @Override protected void onNewIntent(Intent i) { super.onNewIntent(i); setIntent(i); take(i); }
    @Override protected void onResume() { super.onResume(); h.net.again(); if (!h.photos && !h.chat) Give.wipe(this); if (asking) { asking = false; told("granted", new JSONObject()); } }
    boolean may(String p) { return checkSelfPermission("android.permission." + p) == android.content.pm.PackageManager.PERMISSION_GRANTED; }
    @Override protected void onStart() { super.onStart(); if (h.chat) { Ears.of(h).look(true); Line.start(this); Ears.silent(this); } }
    @Override protected void onStop() { super.onStop(); if (h.chat) Ears.of(h).look(false); }
    @Override protected void onDestroy() { if (h.meet) Hear.on(this, false); h.listen(null); w.destroy(); super.onDestroy(); }
    @Override public void onBackPressed() { if (ready) told("back", new JSONObject()); else super.onBackPressed(); }

    // ------------------------------------------------------------ to the page
    void back(final int id, final boolean ok, final String json) { runOnUiThread(new Runnable() { public void run() { if (!isDestroyed()) w.evaluateJavascript("ehsBack(" + id + "," + ok + "," + js(json) + ")", null); } }); }
    public void told(final String name, final JSONObject v) { runOnUiThread(new Runnable() { public void run() { if (!isDestroyed() && ready) w.evaluateJavascript("window.ehsTold&&ehsTold(" + JSONObject.quote(name) + "," + js(v.toString()) + ")", null); } }); }
    private static String js(String s) { return s.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"); }

    // ------------------------------------------------------------ what another app gave
    private void take(Intent i) {
        if (i == null || i.getAction() == null) return; if (i.getAction().equals("desk")) { told("desk", new JSONObject()); return; } if (h.chat && i.getAction().startsWith("go.")) { where = i.getAction().substring(3); i.setAction(null); if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(where.startsWith("call:")); setTurnScreenOn(where.startsWith("call:")); } told("go", new JSONObject()); return; } if (h.chat && i.getAction().equals(Intent.ACTION_SEND) && i.getParcelableExtra(Intent.EXTRA_STREAM) == null && i.getStringExtra(Intent.EXTRA_TEXT) != null) { text = i.getStringExtra(Intent.EXTRA_TEXT); i.setAction(null); told("go", new JSONObject()); return; } if (h.protect) { String a = i.getAction(), s = a.equals(Intent.ACTION_SEND) ? i.getStringExtra(Intent.EXTRA_TEXT) : a.equals(Intent.ACTION_VIEW) ? i.getDataString() : a.equals(Intent.ACTION_PROCESS_TEXT) ? String.valueOf(i.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)) : null; i.setAction(null); if (a.startsWith("go.")) { where = a.substring(3); told("go", new JSONObject()); } if (s != null) { text = s; told("given", new JSONObject()); } return; } if (h.photos || h.meet) return; final List<Uri> l = new ArrayList<Uri>(); if (i.getAction().equals(Intent.ACTION_SEND)) { Uri u = i.getParcelableExtra(Intent.EXTRA_STREAM); if (u != null) l.add(u); } else if (i.getAction().equals(Intent.ACTION_SEND_MULTIPLE)) { ArrayList<Uri> u = i.getParcelableArrayListExtra(Intent.EXTRA_STREAM); if (u != null) l.addAll(u); } else if (i.getAction().equals(Intent.ACTION_VIEW) && i.getData() != null) l.add(i.getData()); if (l.isEmpty()) return; i.setAction(null);
        new Thread() { @Override public void run() { given.clear(); for (Uri u : l) try { if (!"content".equals(u.getScheme()) || (getPackageName() + ".give").equals(u.getAuthority())) continue; String n = "file"; Cursor c = getContentResolver().query(u, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null); if (c != null) { if (c.moveToFirst() && c.getString(0) != null) n = c.getString(0); c.close(); } File f = Give.fresh(Main.this, n); InputStream in = getContentResolver().openInputStream(u); OutputStream o = new FileOutputStream(f); try { Disk.pour(in, o); } finally { o.close(); in.close(); } given.add(f); } catch (Exception e) { /* the next one */ } try { told("incoming", new JSONObject().put("files", given())); } catch (JSONException e) { /* never */ } } }.start();
    }
    JSONArray given() throws JSONException { JSONArray a = new JSONArray(); for (File f : given) a.put(new JSONObject().put("name", f.getName()).put("size", f.length())); return a; }

    // ------------------------------------------------------------ questions of Android: asked from behind, answered here
    private synchronized int wait(Runnable r) { came.clear(); runOnUiThread(r); try { return came.take(); } catch (InterruptedException e) { return 0; } }
    int result(final Intent i) { return wait(new Runnable() { public void run() { try { startActivityForResult(i, 5); } catch (RuntimeException e) { came.add(0); } } }); }
    void sender(final IntentSender s) throws java.io.IOException { if (wait(new Runnable() { public void run() { try { startIntentSenderForResult(s, 5, null, 0, 0, 0); } catch (Exception e) { came.add(0); } } }) != RESULT_OK) throw new java.io.IOException("They stay on the phone."); }
    void permit(final String[] p) { wait(new Runnable() { public void run() { requestPermissions(p, 3); } }); }
    @Override public void onRequestPermissionsResult(int q, String[] p, int[] r) { if (q == 3) came.add(1); if (q == 4) told("granted", new JSONObject()); }
    @Override protected void onActivityResult(int q, int r, Intent d) { if (q == 5) came.add(r); if (q == 6 && pick != null) { pick.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(r, d)); Uri[] m = null; if (r == RESULT_OK && d != null && d.getClipData() != null) { m = new Uri[d.getClipData().getItemCount()]; for (int i = 0; i < m.length; i++) m[i] = d.getClipData().getItemAt(i).getUri(); } pick = null; } if (q == 7) finger = done(finger, r == RESULT_OK); }
    private boolean choose(ValueCallback<Uri[]> cb, WebChromeClient.FileChooserParams p) { if (pick != null) pick.onReceiveValue(null); pick = cb; Intent i = p.createIntent(); if (p.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE) i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true); try { startActivityForResult(i, 6); return true; } catch (RuntimeException e) { pick = null; return false; } }
    void allFiles() { runOnUiThread(new Runnable() { public void run() { if (Build.VERSION.SDK_INT >= 30) { asking = true; try { startActivity(new Intent("android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION", Uri.parse("package:" + getPackageName()))); } catch (RuntimeException e) { startActivity(new Intent("android.settings.MANAGE_ALL_FILES_ACCESS_PERMISSION")); } } else requestPermissions(new String[]{"android.permission.READ_EXTERNAL_STORAGE", "android.permission.WRITE_EXTERNAL_STORAGE"}, 4); } }); }

    // ------------------------------------------------------------ the finger, or the PIN of the phone
    private int finger; private int done(int id, boolean ok) { if (id == 0) return 0; if (ok) { opened = SystemClock.elapsedRealtime(); JSONObject o = new JSONObject(); try { o.put("pin", h.secret("pin")); } catch (JSONException e) { /* never */ } back(id, true, o.toString()); } else back(id, false, "{\"error\":\"It stays closed.\"}"); return 0; }
    /** soft: a phone without any lock goes on without it */
    void finger(final int id, final String why, final boolean soft) { runOnUiThread(new Runnable() { public void run() {
        KeyguardManager k = (KeyguardManager) getSystemService(KEYGUARD_SERVICE); if (!k.isDeviceSecure()) { if (soft) back(id, true, "{}"); else back(id, false, "{\"error\":\"This phone has no lock. Set a PIN or a fingerprint in its settings first.\"}"); return; }
        if (Build.VERSION.SDK_INT < 29) { finger = id; Intent i = k.createConfirmDeviceCredentialIntent(getString(R.string.app), why); startActivityForResult(i, 7); return; }
        BiometricPrompt.Builder b = new BiometricPrompt.Builder(Main.this).setTitle(why); if (Build.VERSION.SDK_INT >= 30) b.setAllowedAuthenticators(15 | 32768); else b.setDeviceCredentialAllowed(true);          // a strong finger or face, or the lock of the phone
        b.build().authenticate(new CancellationSignal(), getMainExecutor(), new BiometricPrompt.AuthenticationCallback() { @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult r) { done(id, true); } @Override public void onAuthenticationError(int c, CharSequence s) { done(id, false); } });
    } }); }
}
