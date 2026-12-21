package gm.easysolutions.ehs_sos_guard;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.util.Log;

/**
 * The siren: res/raw/ehs_sos_siren.wav (the web app's 700 ↔ 1350 Hz sweep) in a loop on the ALARM stream — it sounds
 * with the screen off and in a pocket — with a strong vibration. A quiet alarm volume is raised to 80 % while it rings
 * and put back afterwards. It stops by itself after [seconds], or with stop() (the app, "Silence", an answer).
 */
final class SosSiren {
    private static final String TAG = "EhsSosSiren";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static MediaPlayer player;
    private static Vibrator vibrator;
    private static int restoreVolume = -1;
    private static Context app;
    private static final Runnable STOPPER = SosSiren::stop;

    private SosSiren() {
    }

    static synchronized boolean playing() {
        return player != null;
    }

    @SuppressWarnings("deprecation")
    static synchronized void play(Context context, int seconds, boolean vibrate) {
        Context c = context.getApplicationContext();
        app = c;
        MAIN.removeCallbacks(STOPPER);
        MAIN.postDelayed(STOPPER, Math.max(3, Math.min(180, seconds)) * 1000L);
        if (player != null) return;                       // already ringing: only rings longer
        AudioManager am = (AudioManager) c.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            try {
                int max = am.getStreamMaxVolume(AudioManager.STREAM_ALARM);
                int now = am.getStreamVolume(AudioManager.STREAM_ALARM);
                int want = (int) Math.ceil(max * 0.8);
                if (now < want) {
                    am.setStreamVolume(AudioManager.STREAM_ALARM, want, 0);
                    restoreVolume = now;
                }
            } catch (Throwable t) {                         // Do Not Disturb may refuse it: ring at the user's volume
                Log.w(TAG, "volume", t);
            }
        }
        try {
            MediaPlayer mp = new MediaPlayer();
            mp.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build());
            AssetFileDescriptor fd = c.getResources().openRawResourceFd(R.raw.ehs_sos_siren);
            mp.setDataSource(fd.getFileDescriptor(), fd.getStartOffset(), fd.getLength());
            fd.close();
            mp.setLooping(true);
            mp.prepare();
            mp.start();
            player = mp;
        } catch (Throwable t) {
            Log.w(TAG, "siren", t);
        }
        if (vibrate) {
            vibrator = (Vibrator) c.getSystemService(Context.VIBRATOR_SERVICE);
            if (vibrator != null && vibrator.hasVibrator()) {
                long[] pattern = {0, 700, 300, 700, 300, 700, 900};
                AudioAttributes aa = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build();
                if (Build.VERSION.SDK_INT >= 26) vibrator.vibrate(VibrationEffect.createWaveform(pattern, 1), aa);
                else vibrator.vibrate(pattern, 1, aa);
            }
        }
    }

    static synchronized void stop() {
        MAIN.removeCallbacks(STOPPER);
        if (player != null) {
            try {
                player.stop();
            } catch (Throwable ignored) {
                // already stopped
            }
            player.release();
            player = null;
        }
        if (vibrator != null) {
            vibrator.cancel();
            vibrator = null;
        }
        if (restoreVolume >= 0 && app != null) {             // the alarm volume as the user had it
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            try {
                if (am != null) am.setStreamVolume(AudioManager.STREAM_ALARM, restoreVolume, 0);
            } catch (Throwable ignored) {
                // Do Not Disturb: leave it
            }
        }
        restoreVolume = -1;
    }
}
