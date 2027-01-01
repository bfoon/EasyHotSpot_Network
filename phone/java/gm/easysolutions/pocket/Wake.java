package gm.easysolutions.pocket;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.net.VpnService;

/** After a restart, or an update of the app, the gate is watched again, and EHS Chat's line opens. */
public class Wake extends BroadcastReceiver { @Override public void onReceive(Context c, Intent i) { Hub h = Hub.of(c); if (h.chat) { Line.start(c); return; } if (h.plain.getBoolean("guardon", false) && VpnService.prepare(c) == null) try { Guard.start(c, h.plain.getBoolean("shut", false)); } catch (RuntimeException e) { /* when the app is opened */ } } }
