package gm.easysolutions.ehs_sos_guard;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/**
 * What the guard keeps on the phone: the box's address, the phone's token, the place's name, whether background alerts
 * are on — and the alerts and voice notes already rung, so nothing rings twice (the app and the service share it).
 */
final class Store {
    private static final String PREFS = "ehs_sos_guard";
    private static final int KEEP = 400;
    private static final Object LOCK = new Object();

    private Store() {
    }

    static SharedPreferences prefs(Context c) {
        return c.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static String base(Context c) {
        return prefs(c).getString("base", "");
    }

    static String token(Context c) {
        return prefs(c).getString("token", "");
    }

    static String area(Context c) {
        return prefs(c).getString("area", "");
    }

    static String userAgent(Context c) {
        String ua = prefs(c).getString("ua", "");
        return ua.isEmpty() ? "EHS-SOS/1 (Android " + android.os.Build.VERSION.RELEASE + "; guard)" : ua;
    }

    static boolean on(Context c) {
        return prefs(c).getBoolean("on", false);
    }

    /** true the first time [key] is seen ("a:<alert id>" or "v:<voice id>"), false ever after. */
    static boolean first(Context c, String key) {
        synchronized (LOCK) {
            List<String> seen = seen(c);
            if (seen.contains(key)) return false;
            seen.add(key);
            while (seen.size() > KEEP) seen.remove(0);
            prefs(c).edit().putString("seen", join(seen)).apply();
            return true;
        }
    }

    static boolean known(Context c, String key) {
        synchronized (LOCK) {
            return seen(c).contains(key);
        }
    }

    private static List<String> seen(Context c) {
        String s = prefs(c).getString("seen", "");
        List<String> out = new ArrayList<>();
        if (!s.isEmpty()) out.addAll(Arrays.asList(s.split("\n")));
        return out;
    }

    private static String join(List<String> items) {
        StringBuilder b = new StringBuilder();
        for (String s : items) {
            if (b.length() > 0) b.append('\n');
            b.append(s);
        }
        return b.toString();
    }
}
