package dev.homedroid.camwatch;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.app.UiModeManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Build;
import android.os.IBinder;
import android.provider.Settings;
import org.json.JSONObject;

/** Foreground service: polls open-ziot every 2 s and alerts when an automatic recording starts. */
public class WatchService extends Service {
  static final String ALERTS = "alerts2";
  private static final String RUNNING = "running";
  private volatile boolean running;
  private Thread worker;
  private String lastText;
  private Api api;
  private final Object wake = new Object(); // notified on network change to poll right away
  private final ConnectivityManager.NetworkCallback network =
      new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network n) { Api.forget(); poke(); }
        @Override public void onLost(Network n) { Api.forget(); poke(); }
      };

  static void start(Context context) {
    context.startForegroundService(new Intent(context, WatchService.class));
  }

  static boolean isTv(Context context) {
    return context.getSystemService(UiModeManager.class).getCurrentModeType()
        == Configuration.UI_MODE_TYPE_TELEVISION;
  }

  @Override
  public void onCreate() {
    super.onCreate();
    api = new Api(this);
    NotificationManager nm = getSystemService(NotificationManager.class);
    nm.createNotificationChannel(
        new NotificationChannel(RUNNING, "المراقبة تعمل", NotificationManager.IMPORTANCE_MIN));
    NotificationChannel alerts =
        new NotificationChannel(ALERTS, "تنبيهات الحركة", NotificationManager.IMPORTANCE_HIGH);
    alerts.setSound(
        RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
        new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build());
    alerts.enableVibration(true);
    nm.createNotificationChannel(alerts);
    Notification n = ongoing("جارٍ الاتصال بالكاميرا…");
    if (Build.VERSION.SDK_INT >= 34) {
      startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
    } else {
      startForeground(1, n);
    }
    getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(network);
  }

  private void poke() {
    synchronized (wake) {
      wake.notifyAll();
    }
  }

  @Override
  public int onStartCommand(Intent intent, int flags, int startId) {
    if (worker == null) {
      running = true;
      worker = new Thread(this::loop, "camwatch-poll");
      worker.start();
    }
    return START_STICKY;
  }

  private void loop() {
    MotionWatch watch = new MotionWatch();
    while (running) {
      try {
        JSONObject rec = api.json("/recording.json").optJSONObject("recording");
        String id = rec == null ? null : rec.optString("id", null);
        String reason = rec == null ? null : rec.optString("reason", "");
        String alert = watch.update(id, reason);
        if (alert != null) alert(alert);
        status("متصل عبر " + (api.lan().equals(Api.current()) ? "شبكة البيت" : "Tailscale"));
      } catch (Exception e) {
        status("غير متصل: " + e.getMessage());
      }
      synchronized (wake) {
        try {
          wake.wait(2000);
        } catch (InterruptedException e) {
          return;
        }
      }
    }
  }

  private void alert(String reason) {
    History.add(this, reason);
    Intent view = new Intent(this, ViewerActivity.class)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        .putExtra(ViewerActivity.FROM_ALERT, true);
    // TV: take over the screen directly (needs "display over other apps"); phones get a full-screen notification.
    if (isTv(this) && Settings.canDrawOverlays(this)) {
      startActivity(view);
      return;
    }
    PendingIntent pi = PendingIntent.getActivity(
        this, 0, view, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    String text = "noise".equals(reason) ? "صوت مرتفع قرب الكاميرا" : "حركة أمام الكاميرا";
    Notification.Builder b = new Notification.Builder(this, ALERTS)
        .setSmallIcon(R.drawable.ic_camera)
        .setContentTitle(text)
        .setContentText("اضغط للمشاهدة المباشرة")
        .setCategory(Notification.CATEGORY_ALARM)
        .setContentIntent(pi)
        .setFullScreenIntent(pi, true)
        .setAutoCancel(true)
        .setShowWhen(true)
        .setOnlyAlertOnce(true); // a new clip while the alert is still shown doesn't ring again
    Bitmap picture = snapshot();
    if (picture != null) {
      b.setLargeIcon(picture)
          .setStyle(new Notification.BigPictureStyle().bigPicture(picture).bigLargeIcon((Bitmap) null));
    }
    getSystemService(NotificationManager.class).notify(2, b.build());
  }

  /** The frame that triggered the alert, so the notification shows what moved. */
  private Bitmap snapshot() {
    try {
      byte[] jpeg = api.bytes("/snapshot.jpg");
      return BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
    } catch (Exception e) {
      return null;
    }
  }

  private void status(String text) {
    if (text.equals(lastText)) return;
    lastText = text;
    getSystemService(NotificationManager.class).notify(1, ongoing(text));
  }

  private Notification ongoing(String text) {
    PendingIntent open = PendingIntent.getActivity(
        this, 1, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
    return new Notification.Builder(this, RUNNING)
        .setSmallIcon(R.drawable.ic_camera)
        .setContentTitle("مراقبة الكاميرا")
        .setContentText(text)
        .setContentIntent(open)
        .setOngoing(true)
        .build();
  }

  @Override
  public void onDestroy() {
    running = false;
    getSystemService(ConnectivityManager.class).unregisterNetworkCallback(network);
    if (worker != null) worker.interrupt();
    super.onDestroy();
  }

  @Override
  public IBinder onBind(Intent intent) {
    return null;
  }
}
