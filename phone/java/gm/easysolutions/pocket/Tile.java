package gm.easysolutions.pocket;

import android.content.Intent;
import android.net.VpnService;
import android.service.quicksettings.TileService;

/** "Close the gate" beside the torch and the Wi-Fi switch. */
public class Tile extends TileService {
    private void draw() { android.service.quicksettings.Tile t = getQsTile(); if (t == null) return; boolean s = Guard.one != null && Guard.shut; t.setState(s ? android.service.quicksettings.Tile.STATE_ACTIVE : android.service.quicksettings.Tile.STATE_INACTIVE); t.setLabel(s ? "Gate closed" : "Close the gate"); t.updateTile(); }
    @Override public void onStartListening() { draw(); }
    @Override public void onClick() { if (VpnService.prepare(this) != null) { Intent i = new Intent(this, Main.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK); if (android.os.Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(android.app.PendingIntent.getActivity(this, 0, i, android.app.PendingIntent.FLAG_IMMUTABLE)); else startActivityAndCollapse(i); return; } Guard.start(this, !(Guard.one != null && Guard.shut)); Hub.of(this).main.postDelayed(new Runnable() { public void run() { draw(); } }, 700); }
}
