package dev.homedroid.camwatch;

import android.content.Context;
import android.content.SharedPreferences;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The last 20 alerts, kept on the device for the main screen. */
final class History {
  private static final int MAX = 20;

  static synchronized void add(Context context, String reason) {
    SharedPreferences prefs = new Api(context).prefs;
    JSONArray old = parse(prefs.getString("history", "[]"));
    JSONArray now = new JSONArray();
    try {
      now.put(new JSONObject().put("t", System.currentTimeMillis()).put("r", reason));
      for (int i = 0; i < old.length() && now.length() < MAX; i++) now.put(old.get(i));
    } catch (JSONException ignored) {
    }
    prefs.edit().putString("history", now.toString()).apply();
  }

  static String text(Context context) {
    JSONArray list = parse(new Api(context).prefs.getString("history", "[]"));
    if (list.length() == 0) return "لا توجد تنبيهات بعد";
    SimpleDateFormat format = new SimpleDateFormat("dd/MM HH:mm:ss", Locale.ROOT);
    StringBuilder out = new StringBuilder();
    for (int i = 0; i < list.length(); i++) {
      JSONObject e = list.optJSONObject(i);
      if (e == null) continue;
      out.append(format.format(new Date(e.optLong("t"))))
          .append("  —  ")
          .append("noise".equals(e.optString("r")) ? "🔊 صوت" : "🚶 حركة")
          .append('\n');
    }
    return out.toString().trim();
  }

  private static JSONArray parse(String json) {
    try {
      return new JSONArray(json);
    } catch (JSONException e) {
      return new JSONArray();
    }
  }
}
