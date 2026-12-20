package dev.homedroid.camwatch;

import android.app.Activity;
import android.app.NotificationManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;

/** Full-screen live view with sound and a record button. Opened by an alert, it closes itself 60 s after recording stops. */
public class ViewerActivity extends Activity {
  static final String FROM_ALERT = "alert";
  private static final long IDLE_CLOSE_MS = 60_000;

  private ImageView image;
  private TextView status;
  private Button record, sound;
  private LiveAudio audio;
  private final AtomicInteger frames = new AtomicInteger(); // since the last status update, for the fps readout
  private volatile long lastFrameAt;
  private volatile boolean visible;
  private volatile int generation; // threads of an older onStart stop when this changes
  private volatile boolean recording;
  private volatile HttpURLConnection stream;
  private boolean fromAlert;
  private long idleSince;
  private Api api;

  @Override
  protected void onCreate(Bundle saved) {
    super.onCreate(saved);
    api = new Api(this);
    audio = new LiveAudio(api);
    if (android.os.Build.VERSION.SDK_INT >= 27) { // Android 8.0 lacks these
      setShowWhenLocked(true);
      setTurnScreenOn(true);
    }
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

    FrameLayout root = new FrameLayout(this);
    root.setBackgroundColor(Color.BLACK);
    image = new ImageView(this);
    image.setScaleType(ImageView.ScaleType.FIT_CENTER);
    root.addView(image, new FrameLayout.LayoutParams(-1, -1));

    status = new TextView(this);
    status.setTextColor(Color.WHITE);
    status.setTextSize(18);
    status.setShadowLayer(4, 0, 0, Color.BLACK);
    status.setPadding(32, 32, 32, 32);
    status.setText("جارٍ الاتصال…");
    root.addView(status, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.START));

    LinearLayout bar = new LinearLayout(this);
    bar.setPadding(24, 24, 24, 24);
    record = new Button(this);
    record.setText("⏺ تسجيل");
    record.setOnClickListener(v -> toggleRecording());
    sound = new Button(this);
    sound.setOnClickListener(v -> {
      api.prefs.edit().putBoolean("sound", !soundOn()).apply();
      applySound();
    });
    Button close = new Button(this);
    close.setText("إغلاق");
    close.setOnClickListener(v -> finish());
    bar.addView(record);
    bar.addView(sound);
    bar.addView(close);
    root.addView(bar, new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL));
    setContentView(root);
    close.requestFocus(); // TV remote: OK closes, left/right reaches the record button
    onNewIntent(getIntent());
  }

  @Override
  protected void onNewIntent(android.content.Intent intent) {
    super.onNewIntent(intent);
    fromAlert = intent.getBooleanExtra(FROM_ALERT, false);
    idleSince = System.currentTimeMillis();
    getSystemService(NotificationManager.class).cancel(2);
  }

  @Override
  protected void onStart() {
    super.onStart();
    visible = true;
    applySound();
    int g = ++generation;
    new Thread(() -> streamLoop(g), "camwatch-stream").start();
    new Thread(() -> statusLoop(g), "camwatch-status").start();
  }

  @Override
  protected void onResume() {
    super.onResume();
    // Video fills the screen; a swipe from the edge brings the system bars back briefly.
    getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
  }

  private boolean soundOn() {
    return api.prefs.getBoolean("sound", true);
  }

  private void applySound() {
    sound.setText(soundOn() ? "🔊 الصوت" : "🔇 مكتوم");
    if (soundOn() && visible) audio.start();
    else audio.stop();
  }

  @Override
  protected void onStop() {
    visible = false;
    audio.stop();
    HttpURLConnection c = stream;
    if (c != null) c.disconnect(); // unblocks the stream read
    super.onStop();
  }

  private void streamLoop(int g) {
    while (visible && g == generation) {
      try {
        HttpURLConnection c = api.get("/stream.mjpeg", 10_000);
        stream = c;
        try (InputStream in = c.getInputStream()) {
          Mjpeg mjpeg = new Mjpeg(in);
          byte[] jpeg;
          while (visible && g == generation && (jpeg = mjpeg.next()) != null) {
            Bitmap frame = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
            if (frame == null) continue;
            lastFrameAt = System.currentTimeMillis();
            frames.incrementAndGet();
            runOnUiThread(() -> image.setImageBitmap(frame));
          }
        } finally {
          c.disconnect();
          stream = null;
        }
      } catch (Exception e) {
        if (visible) show("لا يوجد بث: " + e.getMessage());
        sleep(1500);
      }
    }
  }

  private void statusLoop(int g) {
    long since = System.currentTimeMillis();
    frames.set(0);
    while (visible && g == generation) {
      try {
        JSONObject rec = api.json("/recording.json").optJSONObject("recording");
        recording = rec != null;
        if (recording) idleSince = System.currentTimeMillis();
        long now = System.currentTimeMillis();
        float fps = frames.getAndSet(0) * 1000f / Math.max(1, now - since);
        since = now;
        String where = api.lan().equals(Api.current()) ? "شبكة البيت" : "Tailscale";
        String video = lastFrameAt == 0 || now - lastFrameAt > 3000
            ? "⚠ الصورة متوقفة"
            : String.format(java.util.Locale.ROOT, "%.0f صورة/ث", fps);
        String text = (recording
            ? "🔴 تسجيل (" + label(rec.optString("reason")) + ") " + rec.optInt("seconds") + " ث"
            : "● مباشر") + " — " + video + " — " + where;
        runOnUiThread(() -> {
          status.setText(text);
          record.setText(recording ? "⏹ إيقاف التسجيل" : "⏺ تسجيل");
        });
        if (fromAlert && !recording && System.currentTimeMillis() - idleSince > IDLE_CLOSE_MS) {
          runOnUiThread(this::finish);
          return;
        }
      } catch (Exception e) {
        show("غير متصل: " + e.getMessage());
      }
      sleep(2000);
    }
  }

  private static String label(String reason) {
    switch (reason) {
      case "motion": return "حركة";
      case "noise": return "صوت";
      default: return "يدوي";
    }
  }

  private void toggleRecording() {
    String action = recording ? "stop" : "start";
    fromAlert = false; // the user is watching: don't auto-close
    new Thread(() -> {
      try {
        api.control(action);
        toast(action.equals("start") ? "بدأ التسجيل" : "توقف التسجيل، سيُرفع إلى Telegram");
      } catch (Exception e) {
        toast("فشل: " + e.getMessage());
      }
    }).start();
  }

  private void show(String text) {
    runOnUiThread(() -> status.setText(text));
  }

  private void toast(String text) {
    runOnUiThread(() -> Toast.makeText(this, text, Toast.LENGTH_SHORT).show());
  }

  private static void sleep(long ms) {
    try {
      Thread.sleep(ms);
    } catch (InterruptedException ignored) {
    }
  }
}
