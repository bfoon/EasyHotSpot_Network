package gm.easysolutions.ehs_sos_guard;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/** After a restart (or an update of the app): listening again, if background alerts were on. */
public class SosBootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        Context c = context.getApplicationContext();
        if (!Store.on(c) || Store.token(c).isEmpty() || Store.base(c).isEmpty()) return;
        try {
            SosGuardService.start(c);
        } catch (Throwable t) {
            Log.w("EhsSosBoot", "start", t);
        }
    }
}
