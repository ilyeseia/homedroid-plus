package dev.homedroid.camwatch;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;

/** Plays the camera microphone: polls open-ziot's /audio.json (G.711 μ-law, 8 kHz mono). */
final class LiveAudio {
  private final Api api;
  private volatile Thread thread;

  LiveAudio(Api api) {
    this.api = api;
  }

  synchronized void start() {
    if (thread != null) return;
    thread = new Thread(this::run, "camwatch-audio");
    thread.start();
  }

  synchronized void stop() {
    if (thread != null) thread.interrupt();
    thread = null;
  }

  private void run() {
    Thread self = Thread.currentThread();
    int min = AudioTrack.getMinBufferSize(8000, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
    AudioTrack track = new AudioTrack.Builder()
        .setAudioAttributes(new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build())
        .setAudioFormat(new AudioFormat.Builder()
            .setSampleRate(8000)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .build())
        .setBufferSizeInBytes(Math.max(min, 8000)) // ~0.5 s absorbs network jitter
        .setTransferMode(AudioTrack.MODE_STREAM)
        .build();
    track.play();
    long after = 0;
    try {
      while (thread == self) {
        try {
          JSONArray packets = api.json("/audio.json?after=" + after).getJSONArray("packets");
          for (int i = 0; i < packets.length(); i++) {
            JSONObject p = packets.getJSONObject(i);
            after = Math.max(after, p.getLong("id"));
            short[] pcm = ulaw(Base64.decode(p.getString("data"), Base64.DEFAULT));
            track.write(pcm, 0, pcm.length);
          }
          Thread.sleep(150);
        } catch (InterruptedException e) {
          return;
        } catch (Exception e) {
          Thread.sleep(1000); // offline: retry quietly, the video status already shows the error
        }
      }
    } catch (InterruptedException ignored) {
    } finally {
      track.stop();
      track.release();
    }
  }

  /** G.711 μ-law to 16-bit PCM (same decoding as open-ziot's recorder). */
  static short[] ulaw(byte[] data) {
    short[] out = new short[data.length];
    for (int i = 0; i < data.length; i++) {
      int v = ~data[i] & 0xFF;
      int magnitude = (((v & 0x0F) << 3) + 0x84) << ((v >> 4) & 7);
      out[i] = (short) ((v & 0x80) != 0 ? 0x84 - magnitude : magnitude - 0x84);
    }
    return out;
  }
}
