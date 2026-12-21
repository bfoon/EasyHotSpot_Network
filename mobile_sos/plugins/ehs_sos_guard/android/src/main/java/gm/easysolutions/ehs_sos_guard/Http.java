package gm.easysolutions.ehs_sos_guard;

import android.content.Context;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** The box's SOS API over plain HTTP on its own Wi-Fi (apps/panic/public.py on the box). */
final class Http {
    /** The box no longer knows this phone's token: the app must be opened once. */
    static final class SignedOut extends IOException {
        private static final long serialVersionUID = 1L;

        SignedOut() {
            super("signed out");
        }
    }

    private Http() {
    }

    static JSONObject get(Context c, String path, boolean auth, int timeoutMs) throws Exception {
        return call(c, "GET", path, auth, null, timeoutMs);
    }

    static JSONObject post(Context c, String path, JSONObject body, int timeoutMs) throws Exception {
        return call(c, "POST", path, true, body, timeoutMs);
    }

    private static JSONObject call(Context c, String method, String path, boolean auth, JSONObject body, int timeoutMs)
            throws Exception {
        String base = Store.base(c);
        if (base.isEmpty()) throw new IOException("no box yet");
        HttpURLConnection h = (HttpURLConnection) new URL(base + path).openConnection();
        try {
            h.setConnectTimeout(timeoutMs);
            h.setReadTimeout(timeoutMs);
            h.setUseCaches(false);
            h.setInstanceFollowRedirects(false);
            h.setRequestMethod(method);
            h.setRequestProperty("Accept", "application/json");
            h.setRequestProperty("User-Agent", Store.userAgent(c));
            String token = Store.token(c);
            if (auth && !token.isEmpty()) h.setRequestProperty("Authorization", "Sos " + token);
            if (body != null) {
                byte[] b = body.toString().getBytes(StandardCharsets.UTF_8);
                h.setDoOutput(true);
                h.setRequestProperty("Content-Type", "application/json");
                h.setFixedLengthStreamingMode(b.length);
                try (OutputStream o = h.getOutputStream()) {
                    o.write(b);
                }
            }
            int code = h.getResponseCode();
            if (code == 401) throw new SignedOut();
            InputStream in = code >= 400 ? h.getErrorStream() : h.getInputStream();
            String text = read(in);
            if (code >= 400) throw new IOException("HTTP " + code);
            return new JSONObject(text);
        } finally {
            h.disconnect();
        }
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream i = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = i.read(buf)) > 0) {
                out.write(buf, 0, n);
                if (out.size() > 2 * 1024 * 1024) throw new IOException("answer too big");
            }
            return out.toString("UTF-8");
        }
    }
}
