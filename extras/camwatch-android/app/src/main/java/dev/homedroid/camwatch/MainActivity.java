package dev.homedroid.camwatch;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Settings: server addresses and viewer login, plus the permissions alerts need. */
public class MainActivity extends Activity {
  private EditText lan, tailscale, user, password;
  private TextView info, history;
  private Api api;

  @Override
  protected void onCreate(Bundle saved) {
    super.onCreate(saved);
    api = new Api(this);
    LinearLayout form = new LinearLayout(this);
    form.setOrientation(LinearLayout.VERTICAL);
    form.setPadding(48, 48, 48, 48);

    title(form, "كاميرا البيت");
    info = new TextView(this);
    info.setPadding(0, 8, 0, 24);
    form.addView(info);
    lan = field(form, "عنوان H96 في شبكة البيت", api.lan(), InputType.TYPE_TEXT_VARIATION_URI);
    tailscale = field(form, "عنوان H96 عبر Tailscale (من خارج البيت)", api.tailscale(), InputType.TYPE_TEXT_VARIATION_URI);
    user = field(form, "اسم المستخدم", api.user(), InputType.TYPE_CLASS_TEXT);
    password = field(form, api.configured() ? "كلمة السر (محفوظة — اتركها فارغة)" : "كلمة سر العارض",
        "", InputType.TYPE_TEXT_VARIATION_PASSWORD);
    password.setSaveEnabled(false);

    button(form, "حفظ وتشغيل المراقبة", this::save);
    button(form, "مشاهدة الكاميرا الآن", () -> startActivity(new Intent(this, ViewerActivity.class)));
    button(form, "السماح بالظهور فوق التطبيقات (للتلفاز)", this::overlayPermission);
    button(form, "استثناء من توفير البطارية (للهاتف)", this::batteryPermission);
    button(form, "إيقاف المراقبة", () -> {
      stopService(new Intent(this, WatchService.class));
      refresh("المراقبة متوقفة");
    });

    title(form, "آخر التنبيهات");
    history = new TextView(this);
    history.setTextSize(16);
    history.setTextDirection(android.view.View.TEXT_DIRECTION_RTL);
    form.addView(history);

    ScrollView scroll = new ScrollView(this);
    scroll.addView(form);
    setContentView(scroll);

    if (Build.VERSION.SDK_INT >= 33) requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, 1);
    if (api.configured()) WatchService.start(this);
    refresh(api.configured() ? "المراقبة تعمل في الخلفية" : "أدخل كلمة سر العارض ثم اضغط حفظ");
  }

  @Override
  protected void onResume() {
    super.onResume();
    refresh(null);
  }

  private void save() {
    api.prefs.edit()
        .putString("lan", lan.getText().toString().trim())
        .putString("tailscale", tailscale.getText().toString().trim())
        .putString("user", user.getText().toString().trim())
        .apply();
    if (password.length() > 0) api.prefs.edit().putString("password", password.getText().toString()).apply();
    password.setText("");
    if (!api.configured()) {
      refresh("كلمة السر مطلوبة");
      return;
    }
    stopService(new Intent(this, WatchService.class)); // picks up new addresses
    WatchService.start(this);
    refresh("تم الحفظ، جارٍ الاختبار…");
    new Thread(() -> {
      String result;
      try {
        api.json("/recording.json");
        result = "✅ متصل بالكاميرا عبر " + Api.current();
      } catch (Exception e) {
        result = "❌ تعذّر الاتصال: " + e.getMessage();
      }
      String text = result;
      runOnUiThread(() -> refresh(text));
    }).start();
  }

  private void overlayPermission() {
    try {
      startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
    } catch (ActivityNotFoundException e) {
      // Many Android TV builds hide this screen; it can be granted over ADB instead.
      refresh("هذا الجهاز لا يعرض الإعداد. يمكن منحه عبر ADB:\nappops set " + getPackageName() + " SYSTEM_ALERT_WINDOW allow");
    }
  }

  private void batteryPermission() {
    try {
      startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
    } catch (ActivityNotFoundException e) {
      refresh("هذا الجهاز لا يعرض إعداد البطارية");
    }
  }

  private void refresh(String message) {
    boolean overlay = Settings.canDrawOverlays(this);
    boolean battery = getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
    String state = (WatchService.isTv(this) ? "تلفاز" : "هاتف")
        + " • الظهور فوق التطبيقات: " + (overlay ? "✅" : "❌")
        + " • البطارية: " + (battery ? "✅" : "❌");
    history.setText(History.text(this));
    if (message != null) info.setTag(message);
    Object last = info.getTag();
    info.setText((last == null ? "" : last + "\n") + state);
  }

  private void title(LinearLayout form, String text) {
    TextView t = new TextView(this);
    t.setText(text);
    t.setTextSize(26);
    form.addView(t);
  }

  private EditText field(LinearLayout form, String label, String value, int variation) {
    TextView l = new TextView(this);
    l.setText(label);
    l.setPadding(0, 16, 0, 0);
    form.addView(l);
    EditText e = new EditText(this);
    e.setSingleLine();
    e.setInputType(InputType.TYPE_CLASS_TEXT | variation);
    e.setText(value);
    form.addView(e);
    return e;
  }

  private void button(LinearLayout form, String text, Runnable action) {
    Button b = new Button(this);
    b.setText(text);
    b.setOnClickListener(v -> action.run());
    form.addView(b);
  }
}
