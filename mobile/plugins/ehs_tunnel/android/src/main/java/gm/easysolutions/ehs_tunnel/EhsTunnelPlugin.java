package gm.easysolutions.ehs_tunnel;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.net.VpnService;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import androidx.annotation.NonNull;

import com.wireguard.android.backend.BackendException;
import com.wireguard.android.backend.GoBackend;
import com.wireguard.android.backend.Statistics;
import com.wireguard.android.backend.Tunnel;
import com.wireguard.config.Config;
import com.wireguard.crypto.Key;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.EventChannel;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/**
 * EasyHotSpot's WireGuard tunnel on Android, on the official backend (com.wireguard.android:tunnel).
 *
 * Rules that keep the app from crashing:
 *  - tunnel work (DNS lookups, starting the VPN service, the Go backend) runs on one background thread;
 *  - every answer to Flutter is posted back to the main thread;
 *  - every failure, native ones included (Throwable), becomes an error answer, never a crash;
 *  - works with any Activity (FlutterActivity or FlutterFragmentActivity).
 */
public class EhsTunnelPlugin implements FlutterPlugin, MethodChannel.MethodCallHandler, ActivityAware,
        PluginRegistry.ActivityResultListener {
    private static final String TAG = "EhsTunnel";
    private static final int VPN_REQUEST = 0x4E53;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "ehs-tunnel");
        t.setDaemon(true);
        return t;
    });

    private MethodChannel channel;
    private MethodChannel alerts;                // the file server chat's sound and notifications (EhsAlerts)
    private EventChannel events;
    private EventChannel.EventSink sink;
    private Context context;
    private Activity activity;
    private ActivityPluginBinding binding;
    private MethodChannel.Result pendingPermission;

    private GoBackend backend;
    private final EhsTunnel tunnel = new EhsTunnel("ehs");
    private volatile String state = "down";

    /** The one tunnel the app uses; tells Flutter when Android changes its state. */
    private final class EhsTunnel implements Tunnel {
        private final String name;

        EhsTunnel(String name) {
            this.name = name;
        }

        @NonNull
        @Override
        public String getName() {
            return name;
        }

        @Override
        public void onStateChange(@NonNull State newState) {
            state = newState == State.UP ? "up" : "down";
            emit(state);
        }
    }

    // ───────────────────────────── plumbing
    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding b) {
        context = b.getApplicationContext();
        channel = new MethodChannel(b.getBinaryMessenger(), "gm.easysolutions/ehs_tunnel");
        channel.setMethodCallHandler(this);
        alerts = new MethodChannel(b.getBinaryMessenger(), "gm.easysolutions/ehs_alerts");
        alerts.setMethodCallHandler(new EhsAlerts(context));
        events = new EventChannel(b.getBinaryMessenger(), "gm.easysolutions/ehs_tunnel/state");
        events.setStreamHandler(new EventChannel.StreamHandler() {
            @Override
            public void onListen(Object arguments, EventChannel.EventSink s) {
                sink = s;
                emit(state);
            }

            @Override
            public void onCancel(Object arguments) {
                sink = null;
            }
        });
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding b) {
        channel.setMethodCallHandler(null);
        if (alerts != null) alerts.setMethodCallHandler(null);
        events.setStreamHandler(null);
        sink = null;
        // the app is closing: don't leave a tunnel up with nobody to manage it
        worker.execute(() -> {
            try {
                if (backend != null) backend.setState(tunnel, Tunnel.State.DOWN, null);
            } catch (Throwable ignored) {
            }
        });
    }

    @Override
    public void onAttachedToActivity(@NonNull ActivityPluginBinding b) {
        binding = b;
        activity = b.getActivity();
        b.addActivityResultListener(this);
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() {
        onDetachedFromActivity();
    }

    @Override
    public void onReattachedToActivityForConfigChanges(@NonNull ActivityPluginBinding b) {
        onAttachedToActivity(b);
    }

    @Override
    public void onDetachedFromActivity() {
        if (binding != null) binding.removeActivityResultListener(this);
        binding = null;
        activity = null;
    }

    private void emit(String s) {
        main.post(() -> {
            if (sink != null) sink.success(s);
        });
    }

    private void ok(MethodChannel.Result r, Object value) {
        main.post(() -> r.success(value));
    }

    private void fail(MethodChannel.Result r, String code, String message) {
        main.post(() -> r.error(code, message, null));
    }

    private GoBackend backend() {
        if (backend == null) backend = new GoBackend(context); // loads libwg-go.so
        return backend;
    }

    // ───────────────────────────── calls from Dart
    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        try {
            switch (call.method) {
                case "prepare":
                    prepare(result);
                    break;
                case "up":
                    up(call.argument("config"), result);
                    break;
                case "down":
                    down(result);
                    break;
                case "state":
                    result.success(state);
                    break;
                case "stats":
                    stats(result);
                    break;
                case "version":
                    worker.execute(() -> {
                        try {
                            ok(result, backend().getVersion());
                        } catch (Throwable t) {
                            fail(result, "UNAVAILABLE", String.valueOf(t));
                        }
                    });
                    break;
                default:
                    result.notImplemented();
            }
        } catch (Throwable t) {
            Log.e(TAG, call.method, t);
            result.error("FAILED", String.valueOf(t), null);
        }
    }

    /** Asks Android for the VPN permission (the system "Connection request" dialog) — true when allowed. */
    private void prepare(MethodChannel.Result result) {
        Intent intent = VpnService.prepare(context);
        if (intent == null) {
            result.success(true);
            return;
        }
        if (activity == null) {
            result.error("NO_ACTIVITY", "Open the app to allow the VPN.", null);
            return;
        }
        if (pendingPermission != null) {
            pendingPermission.success(false); // a newer request replaces an unanswered one
        }
        pendingPermission = result;
        try {
            activity.startActivityForResult(intent, VPN_REQUEST);
        } catch (Throwable t) {
            pendingPermission = null;
            result.error("NO_VPN", "This phone does not allow VPN apps: " + t.getMessage(), null);
        }
    }

    @Override
    public boolean onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode != VPN_REQUEST) return false;
        MethodChannel.Result r = pendingPermission;
        pendingPermission = null;
        if (r != null) r.success(resultCode == Activity.RESULT_OK);
        return true;
    }

    private void up(String wgQuick, MethodChannel.Result result) {
        if (wgQuick == null || wgQuick.isEmpty()) {
            result.error("BAD_CONFIG", "No tunnel settings.", null);
            return;
        }
        worker.execute(() -> {
            try {
                if (VpnService.prepare(context) != null) {
                    fail(result, "VPN_NOT_AUTHORIZED", "Allow EasyHotSpot to set up a VPN connection.");
                    return;
                }
                Config config = Config.parse(new ByteArrayInputStream(wgQuick.getBytes(StandardCharsets.UTF_8)));
                GoBackend b = backend();
                // a new path (office → internet → relay) replaces the old one cleanly
                if (b.getState(tunnel) == Tunnel.State.UP) b.setState(tunnel, Tunnel.State.DOWN, null);
                b.setState(tunnel, Tunnel.State.UP, config);
                ok(result, true);
            } catch (BackendException e) {
                Log.w(TAG, "up: " + e.getReason(), e);
                fail(result, e.getReason().name(), reason(e.getReason()));
            } catch (Throwable t) {
                Log.e(TAG, "up", t);
                fail(result, "FAILED", String.valueOf(t.getMessage() != null ? t.getMessage() : t));
            }
        });
    }

    private void down(MethodChannel.Result result) {
        worker.execute(() -> {
            try {
                if (backend != null && backend.getState(tunnel) == Tunnel.State.UP) {
                    backend.setState(tunnel, Tunnel.State.DOWN, null);
                }
                ok(result, true);
            } catch (Throwable t) {
                Log.w(TAG, "down", t);
                ok(result, false);
            }
        });
    }

    /** Bytes in/out and the last WireGuard handshake — how alive the tunnel really is. */
    private void stats(MethodChannel.Result result) {
        worker.execute(() -> {
            Map<String, Object> m = new HashMap<>();
            m.put("state", state);
            try {
                if (backend != null && backend.getState(tunnel) == Tunnel.State.UP) {
                    Statistics s = backend.getStatistics(tunnel);
                    m.put("rx", s.totalRx());
                    m.put("tx", s.totalTx());
                    long hs = 0;
                    for (Key k : s.peers()) {
                        Statistics.PeerStats p = s.peer(k);
                        if (p != null && p.latestHandshakeEpochMillis() > hs) hs = p.latestHandshakeEpochMillis();
                    }
                    m.put("handshake", hs);
                }
            } catch (Throwable t) {
                m.put("error", String.valueOf(t));
            }
            ok(result, m);
        });
    }

    private static String reason(BackendException.Reason r) {
        switch (r) {
            case VPN_NOT_AUTHORIZED:
                return "Allow EasyHotSpot to set up a VPN connection.";
            case UNABLE_TO_START_VPN:
                return "Android did not start the VPN. Is another VPN app (or Always-on VPN) active?";
            case TUN_CREATION_ERROR:
                return "Android refused to create the VPN interface. Turn off other VPN apps and try again.";
            case DNS_RESOLUTION_FAILURE:
                return "Could not look up the box's address on this path.";
            case GO_ACTIVATION_ERROR_CODE:
                return "The tunnel settings were refused. Pair this phone again.";
            default:
                return "The tunnel could not start (" + r.name() + ").";
        }
    }
}
