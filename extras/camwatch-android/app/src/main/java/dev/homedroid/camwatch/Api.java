package dev.homedroid.camwatch;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONException;
import org.json.JSONObject;

/** open-ziot viewer API on the H96: tries the home-network address, then the Tailscale one. */
final class Api {
  // Filled in on the settings screen, e.g. http://192.168.1.50:18886 and http://100.x.y.z:18886.
  static final String DEFAULT_LAN = "";
  static final String DEFAULT_TAILSCALE = "";

  final SharedPreferences prefs;
  private static volatile String working; // last address that answered

  Api(Context context) {
    prefs = context.getSharedPreferences("camwatch", Context.MODE_PRIVATE);
  }

  String lan() { return trim(prefs.getString("lan", DEFAULT_LAN)); }
  String tailscale() { return trim(prefs.getString("tailscale", DEFAULT_TAILSCALE)); }
  String user() { return prefs.getString("user", "camera"); }
  boolean configured() { return !prefs.getString("password", "").isEmpty(); }
  static String current() { return working; }
  /** Network changed: re-probe home Wi-Fi first instead of sticking to the old address. */
  static void forget() { working = null; }

  private static String trim(String url) {
    return url.trim().replaceAll("/+$", "");
  }

  private List<String> bases() {
    List<String> list = new ArrayList<>();
    if (working != null) list.add(working);
    for (String b : new String[] {lan(), tailscale()}) if (!b.isEmpty() && !list.contains(b)) list.add(b);
    return list;
  }

  private HttpURLConnection connect(String base, String path, int readTimeout) throws IOException {
    HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection();
    c.setConnectTimeout(3000);
    c.setReadTimeout(readTimeout);
    String auth = user() + ":" + prefs.getString("password", "");
    c.setRequestProperty("Authorization",
        "Basic " + Base64.encodeToString(auth.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP));
    return c;
  }

  /** Opens a GET on the first reachable address; throws the last error if none answers. */
  HttpURLConnection get(String path, int readTimeout) throws IOException {
    IOException last = new IOException("No server address configured");
    for (String base : bases()) {
      HttpURLConnection c = null;
      try {
        c = connect(base, path, readTimeout);
        int code = c.getResponseCode();
        if (code == 401) throw new IOException("كلمة السر غير صحيحة");
        if (code != 200) throw new IOException("HTTP " + code);
        working = base;
        return c;
      } catch (IOException e) {
        if (c != null) c.disconnect();
        last = e;
        if (base.equals(working)) working = null;
      }
    }
    throw last;
  }

  JSONObject json(String path) throws IOException {
    HttpURLConnection c = get(path, 5000);
    try (InputStream in = c.getInputStream()) {
      return new JSONObject(read(in));
    } catch (JSONException e) {
      throw new IOException("Bad JSON");
    } finally {
      c.disconnect();
    }
  }

  /** POST /control {"action": action}. open-ziot requires Origin to match its public_url (the Tailscale URL). */
  JSONObject control(String action) throws IOException {
    String base = working != null ? working : lan();
    HttpURLConnection c = connect(base, "/control", 8000);
    try {
      URI origin = URI.create(tailscale());
      c.setRequestMethod("POST");
      c.setDoOutput(true);
      c.setRequestProperty("Content-Type", "application/json");
      c.setRequestProperty("X-Camera-Control", "1");
      c.setRequestProperty("Origin", origin.getScheme() + "://" + origin.getRawAuthority());
      try (OutputStream out = c.getOutputStream()) {
        out.write(new JSONObject().put("action", action).toString().getBytes(StandardCharsets.UTF_8));
      }
      int code = c.getResponseCode();
      InputStream in = code < 400 ? c.getInputStream() : c.getErrorStream();
      JSONObject body = new JSONObject(in == null ? "{}" : read(in));
      if (code != 200) throw new IOException(body.optString("error", "HTTP " + code));
      return body;
    } catch (JSONException | IllegalArgumentException e) {
      throw new IOException(e.getMessage());
    } finally {
      c.disconnect();
    }
  }

  /** GET a small binary resource such as /snapshot.jpg. */
  byte[] bytes(String path) throws IOException {
    HttpURLConnection c = get(path, 5000);
    try (InputStream in = c.getInputStream()) {
      return readBytes(in).toByteArray();
    } finally {
      c.disconnect();
    }
  }

  private static String read(InputStream in) throws IOException {
    return readBytes(in).toString("UTF-8");
  }

  private static ByteArrayOutputStream readBytes(InputStream in) throws IOException {
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    byte[] buf = new byte[8192];
    int n;
    while ((n = in.read(buf)) > 0) {
      out.write(buf, 0, n);
      if (out.size() > 1 << 20) throw new IOException("Response too large");
    }
    return out;
  }
}
