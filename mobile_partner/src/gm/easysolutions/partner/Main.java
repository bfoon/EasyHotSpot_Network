package gm.easysolutions.partner;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Vibrator;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Iterator;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The partner app on Android: static/partner/ of the box, carried inside the app and shown in a web view that never
 * opens anything else. The page asks this class for what a page may not do: call the box on http or https, and vibrate.
 */
public class Main extends Activity {
    private static final String HOME = "https://app.partner.invalid/";        // an address that exists nowhere: answered below
    private static final int MAX = 4 * 1024 * 1024;
    private WebView web;
    private PermissionRequest wants;
    private ValueCallback<Uri[]> picked;
    private final ExecutorService net = Executors.newFixedThreadPool(3);

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web = new WebView(this);
        web.setBackgroundColor(0xff0d1f17);
        setContentView(web);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bridge(), "EHSNative");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                String url = r.getUrl().toString();
                if (url.startsWith("data:") || url.startsWith("blob:")) return null;
                if (!url.startsWith(HOME)) return none();
                String name = r.getUrl().getPath().substring(1);
                if (name.isEmpty()) name = "index.html";
                try {
                    return new WebResourceResponse(type(name), "utf-8", getAssets().open("www/" + name));
                } catch (IOException e) {
                    return none();
                }
            }

            // overrides the method of Android 7 and newer (the build uses Android 6's interface, which lacks it)
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return !r.getUrl().toString().startsWith(HOME);
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest r) {
                for (String x : r.getResources()) {
                    if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(x)) {
                        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                            r.grant(new String[]{x});
                        } else {
                            wants = r;
                            requestPermissions(new String[]{Manifest.permission.CAMERA}, 1);
                        }
                        return;
                    }
                }
                r.deny();
            }

            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (picked != null) picked.onReceiveValue(null);
                picked = cb;
                try {
                    Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("image/*");
                    startActivityForResult(i, 2);
                } catch (RuntimeException e) {
                    picked = null;
                    return false;
                }
                return true;
            }
        });
        web.loadUrl(HOME);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] names, int[] got) {
        PermissionRequest r = wants;
        wants = null;
        if (r == null) return;
        if (got.length > 0 && got[0] == PackageManager.PERMISSION_GRANTED) {
            r.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else {
            r.deny();
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        if (code == 2 && picked != null) {
            Uri u = result == RESULT_OK && data != null ? data.getData() : null;
            picked.onReceiveValue(u == null ? null : new Uri[]{u});
            picked = null;
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onDestroy() {
        net.shutdownNow();
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        web.evaluateJavascript("window.fvBack && window.fvBack()", new ValueCallback<String>() {
            @Override
            public void onReceiveValue(String v) {
                if (!"true".equals(v)) moveTaskToBack(true);
            }
        });
    }

    private static WebResourceResponse none() {
        WebResourceResponse r = new WebResourceResponse("text/plain", "utf-8", new ByteArrayInputStream(new byte[0]));
        r.setStatusCodeAndReasonPhrase(404, "Not here");
        return r;
    }

    private static String type(String n) {
        return n.endsWith(".js") ? "text/javascript" : n.endsWith(".css") ? "text/css" : n.endsWith(".svg") ? "image/svg+xml"
                : n.endsWith(".html") ? "text/html" : "application/json";
    }

    private static byte[] all(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] b = new byte[16384];
        int n;
        while ((n = in.read(b)) > 0) {
            out.write(b, 0, n);
            if (out.size() > MAX) throw new IOException("too large");
        }
        return out.toByteArray();
    }

    private void answer(final String id, final int status, final String text) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (!isDestroyed()) web.evaluateJavascript("window.__http(" + JSONObject.quote(id) + "," + status + "," + JSONObject.quote(text) + ")", null);
            }
        });
    }

    private class Bridge {
        @JavascriptInterface
        public String config() {
            try (InputStream in = getAssets().open("partner.json")) {
                return new String(all(in), "UTF-8");
            } catch (IOException e) {
                return "{}";                                                   // the plain app: it asks for a setup code
            }
        }

        @JavascriptInterface
        public String device() {
            return Build.MANUFACTURER + " " + Build.MODEL + " · Android " + Build.VERSION.RELEASE;
        }

        @JavascriptInterface
        public void buzz(int ms) {
            Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null) v.vibrate(Math.max(5, Math.min(500, ms)));
        }

        @JavascriptInterface
        public void http(final String id, final String url, final String headers, final String body, final int ms) {
            net.execute(new Runnable() {
                @Override
                public void run() {
                    HttpURLConnection c = null;
                    try {
                        if (!url.startsWith("https://") && !url.startsWith("http://")) throw new IOException("not an address");
                        c = (HttpURLConnection) new URL(url).openConnection();
                        c.setConnectTimeout(Math.min(ms, 8000));
                        c.setReadTimeout(ms);
                        c.setInstanceFollowRedirects(false);
                        c.setRequestMethod("POST");
                        c.setDoOutput(true);
                        JSONObject h = new JSONObject(headers);
                        for (Iterator<String> i = h.keys(); i.hasNext(); ) {
                            String k = i.next();
                            c.setRequestProperty(k, h.getString(k));
                        }
                        byte[] out = body.getBytes("UTF-8");
                        c.setFixedLengthStreamingMode(out.length);
                        try (OutputStream o = c.getOutputStream()) {
                            o.write(out);
                        }
                        int st = c.getResponseCode();
                        InputStream in = st >= 400 ? c.getErrorStream() : c.getInputStream();
                        answer(id, st, in == null ? "" : new String(all(in), "UTF-8"));
                    } catch (Exception e) {
                        answer(id, 0, e.getClass().getSimpleName());                     // the page says what it means
                    } finally {
                        if (c != null) c.disconnect();
                    }
                }
            });
        }
    }
}
