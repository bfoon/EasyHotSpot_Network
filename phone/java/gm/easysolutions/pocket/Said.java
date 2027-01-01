package gm.easysolutions.pocket;

import android.app.RemoteInput;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;

import org.json.JSONObject;

/** What was pressed in a sign at the top of the phone: an answer, "read", or "not now" to a call. */
public class Said extends BroadcastReceiver {
    @Override public void onReceive(final Context c, final Intent i) {
        final String a = String.valueOf(i.getAction()), id = String.valueOf(i.getStringExtra("id")), chat = String.valueOf(i.getStringExtra("c")); Bundle b = RemoteInput.getResultsFromIntent(i); final String text = b == null || b.getCharSequence("text") == null ? "" : b.getCharSequence("text").toString().trim(); final PendingResult r = goAsync(); final Hub h = Hub.of(c);
        new Thread() { @Override public void run() { try {
            if (a.equals("no")) { Ears.silent(c); Net.ok(h.net.call("POST", "/api/v1/pocket/chat/calls/" + id, new JSONObject().put("do", "no"))); }
            else { if (a.equals("say") && !text.isEmpty()) Net.ok(h.net.call("POST", "/api/v1/pocket/chat/c/" + chat + "/send", new JSONObject().put("text", text).put("cid", "s" + java.util.UUID.randomUUID().toString().replace("-", "").substring(0, 24)))); Ears.quiet(c, chat); Net.ok(h.net.call("POST", "/api/v1/pocket/chat/c/" + chat + "/do", new JSONObject().put("do", "read"))); }
        } catch (Exception e) { if (a.equals("say")) Ears.failed(c, chat); } finally { r.finish(); } } }.start();
    }
}
