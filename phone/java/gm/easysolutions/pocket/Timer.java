package gm.easysolutions.pocket;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.provider.MediaStore;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.HashSet;
import java.util.Set;

/** What happens while nobody looks: a new photo wakes it within a minute, and every hour it looks by itself. In EHS Files it asks what waits for a name. */
public class Timer extends JobService {
    private static final int NEW = 1, HOUR = 2, NOW = 3;
    static void plan(Context c) {
        JobScheduler s = (JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE); ComponentName me = new ComponentName(c, Timer.class); Hub h = Hub.of(c); if (!h.net.in() || h.protect || h.meet || h.chat && Ears.how(h).equals("off")) { s.cancelAll(); return; }
        if (!h.photos) { if (s.getPendingJob(HOUR) == null) s.schedule(new JobInfo.Builder(HOUR, me).setPeriodic((h.chat ? 15 : 20) * 60000L).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build()); return; }
        boolean on = false, first = true, charge = false; try { JSONObject r = Sync.of(c).rules(); on = r.optBoolean("on"); first = r.optBoolean("first") || r.optBoolean("mobile"); charge = r.optBoolean("charge"); } catch (Exception e) { /* off */ } if (!on) { s.cancelAll(); return; }
        int net = first ? JobInfo.NETWORK_TYPE_ANY : JobInfo.NETWORK_TYPE_UNMETERED; s.schedule(new JobInfo.Builder(HOUR, me).setPeriodic(3600000L).setRequiredNetworkType(net).setRequiresCharging(charge).setPersisted(true).build()); watch(c);
    }
    private static void watch(Context c) { ((JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE)).schedule(new JobInfo.Builder(NEW, new ComponentName(c, Timer.class)).addTriggerContentUri(new JobInfo.TriggerContentUri(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, JobInfo.TriggerContentUri.FLAG_NOTIFY_FOR_DESCENDANTS)).addTriggerContentUri(new JobInfo.TriggerContentUri(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, JobInfo.TriggerContentUri.FLAG_NOTIFY_FOR_DESCENDANTS)).setTriggerContentUpdateDelay(8000).setTriggerContentMaxDelay(60000).build()); }
    private static void soon(Context c, boolean first) { ((JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE)).schedule(new JobInfo.Builder(NOW, new ComponentName(c, Timer.class)).setRequiredNetworkType(first ? JobInfo.NETWORK_TYPE_ANY : JobInfo.NETWORK_TYPE_UNMETERED).setBackoffCriteria(60000, JobInfo.BACKOFF_POLICY_EXPONENTIAL).build()); }
    static void stop(Context c) { ((JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE)).cancelAll(); }

    private volatile boolean ended;
    @Override public boolean onStartJob(final JobParameters p) {
        ended = false; final Hub h = Hub.of(this); final int id = p.getJobId(); if (h.photos && id == HOUR && ((JobScheduler) getSystemService(JOB_SCHEDULER_SERVICE)).getPendingJob(NEW) == null) watch(this);         /* after a restart of the phone */ new Thread() { @Override public void run() { boolean again = false; try { if (!h.net.in()) return; if (h.photos) { if (id == NEW) { Gallery.of(Timer.this).scan(); h.tell("gallery", new JSONObject()); } again = !Sync.of(Timer.this).go(false); } else if (h.chat) { if (!Ears.front) Ears.news(h, true); Line.start(Timer.this); } else desk(h); } catch (Exception e) { again = true; } finally { if (!ended) { if (id == NEW) { watch(Timer.this); if (again) try { JSONObject r = Sync.of(Timer.this).rules(); soon(Timer.this, r.optBoolean("first") || r.optBoolean("mobile")); } catch (Exception e) { /* the hour comes */ } jobFinished(p, false); } else jobFinished(p, again && id == NOW); } } } }.start(); return true;
    }
    @Override public boolean onStopJob(JobParameters p) { ended = true; if (Hub.of(this).photos && !Work.on) Sync.of(this).stop(); if (p.getJobId() == NEW) watch(this); return p.getJobId() == NOW; }

    private void desk(Hub h) throws Exception {
        JSONObject d = Net.ok(h.net.call("GET", "/api/v1/pocket/desk", null)).json(); Set<String> had = h.plain.getStringSet("told", new HashSet<String>()), now = new HashSet<String>(); JSONArray s = d.getJSONArray("sign"), t = d.getJSONArray("todo"); int n = s.length() + t.length();
        for (int i = 0; i < s.length(); i++) { JSONObject x = s.getJSONObject(i); String k = x.getString("token"); now.add(k); if (!had.contains(k)) show(k, x.optString("from", "Somebody") + " asks for your signature", x.optString("title")); }
        for (int i = 0; i < t.length(); i++) { JSONObject x = t.getJSONObject(i); String k = x.getString("id"); now.add(k); JSONArray f = x.optJSONArray("facts"); String a = f != null && f.length() > 0 ? f.getJSONArray(0).getString(1) : x.getJSONObject("row").optString("title"); if (!had.contains(k)) show(k, x.getJSONObject("row").optString("who", "Somebody") + (x.optString("kind").equals("sign") ? " asks for your signature" : " asks for your decision"), a); }
        NotificationManager m = (NotificationManager) getSystemService(NOTIFICATION_SERVICE); for (String k : had) if (!now.contains(k)) m.cancel(k, 1); h.plain.edit().putStringSet("told", now).apply();
    }
    private void show(String tag, String title, String text) { Work.channels(this); PendingIntent i = PendingIntent.getActivity(this, tag.hashCode(), new Intent(this, Main.class).setAction("desk").setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT); ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(tag, 1, new Notification.Builder(this, "desk").setSmallIcon(R.drawable.sign).setContentTitle(title).setContentText(text).setContentIntent(i).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE).build()); }
}
