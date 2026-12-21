package gm.easysolutions.ehs_sos_guard;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.util.Log;

/**
 * The box is on the Wi-Fi, and only there.
 *
 * <p>A Wi-Fi without internet — a hotspot before its voucher, which is exactly when the emergency app must work — is not
 * Android's default network while mobile data is on: Android keeps sending apps over mobile data, so every request for
 * the box (10.5.50.1, login.hotspot…) went out over the phone company and never arrived. "Not connected to the box",
 * although the phone showed the Wi-Fi.
 *
 * <p>So this app (the Flutter screens and the background service share one process) talks over the Wi-Fi whenever
 * there is one — DNS included, so login.hotspot is asked of the box — and over the default network when there is none.
 */
final class SosNet {
    private static final String TAG = "EhsSosNet";
    private static ConnectivityManager.NetworkCallback callback;
    private static Network bound;

    private SosNet() {
    }

    /** Follow the Wi-Fi from now on (once per process; safe to call again). true: on the Wi-Fi now. */
    static synchronized boolean follow(Context ctx) {
        final ConnectivityManager cm = manager(ctx);
        if (cm == null) return false;
        if (callback == null) {
            NetworkRequest rq = new NetworkRequest.Builder()
                    .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                    .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)   // a hotspot before login too
                    .build();
            callback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network n) {
                    bind(cm, n);
                }

                @Override
                public void onLost(Network n) {
                    synchronized (SosNet.class) {
                        if (n.equals(bound)) {
                            bound = null;
                            cm.bindProcessToNetwork(null);                         // no Wi-Fi: the default again
                        }
                    }
                }
            };
            try {
                cm.registerNetworkCallback(rq, callback);
            } catch (RuntimeException e) {
                Log.w(TAG, "registerNetworkCallback", e);
                callback = null;
            }
        }
        if (bound == null) {                                // now, not after the callback's first answer
            for (Network n : wifiNow(cm)) {
                if (bind(cm, n)) break;
            }
        }
        return bound != null;
    }

    static synchronized boolean onWifi() {
        return bound != null;
    }

    private static synchronized boolean bind(ConnectivityManager cm, Network n) {
        try {
            if (cm.bindProcessToNetwork(n)) {
                bound = n;
                return true;
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "bindProcessToNetwork", e);
        }
        return false;
    }

    @SuppressWarnings("deprecation")
    private static Network[] wifiNow(ConnectivityManager cm) {
        java.util.List<Network> out = new java.util.ArrayList<>();
        try {
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities c = cm.getNetworkCapabilities(n);
                if (c != null && c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) out.add(n);
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "getAllNetworks", e);
        }
        return out.toArray(new Network[0]);
    }

    private static ConnectivityManager manager(Context ctx) {
        return (ConnectivityManager) ctx.getApplicationContext().getSystemService(Context.CONNECTIVITY_SERVICE);
    }
}
