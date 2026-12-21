package gm.easysolutions.ehs_sos_guard;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

import org.json.JSONObject;

/** The buttons on an alert's notification — answered from the lock screen, without opening the app. */
public class SosActionReceiver extends BroadcastReceiver {
    static final String ACTION = "gm.easysolutions.ehs_sos_guard.ACT";
    private static final String TAG = "EhsSosAction";

    @Override
    public void onReceive(Context context, Intent intent) {
        final Context c = context.getApplicationContext();
        final String what = intent.getStringExtra("act");
        final String id = intent.getStringExtra("id");
        if (what == null) return;
        SosSiren.stop();
        if ("silence".equals(what)) return;
        if ("off".equals(what)) {
            Store.prefs(c).edit().putBoolean("on", false).apply();
            SosGuardService.stop(c);
            return;
        }
        if (id == null || id.isEmpty()) return;
        final PendingResult done = goAsync();
        new Thread(() -> {
            boolean ok = false;
            try {
                JSONObject b = new JSONObject();
                b.put("action", what);
                Http.post(c, "/sos/api/alerts/" + id, b, 8000);
                ok = true;
            } catch (Exception e) {
                Log.w(TAG, what, e);
            }
            String said = "coming".equals(what) ? "You are coming to help" : "safe".equals(what) ? "You said you are safe"
                    : "need".equals(what) ? "You asked for help" : "Sent";
            SosNotify.answered(c, id, said, ok);
            done.finish();
        }, "ehs-sos-answer").start();
    }
}
