package dev.homedroid.camwatch;

import static org.junit.Assert.*;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import org.junit.Test;

public class LogicTest {
  @Test
  public void alertsOncePerAutomaticRecording() {
    MotionWatch w = new MotionWatch();
    assertNull(w.update(null, null));
    assertEquals("motion", w.update("a", "motion"));
    assertNull(w.update("a", "motion")); // same recording still running
    assertNull(w.update(null, null));
    assertEquals("noise", w.update("b", "noise"));
    assertEquals("motion", w.update("c", "motion")); // back-to-back clip
    assertNull(w.update("d", "manual"));
  }

  @Test
  public void readsFramesInOpenZiotFormat() throws Exception {
    ByteArrayOutputStream s = new ByteArrayOutputStream();
    byte[][] frames = {{(byte) 0xFF, (byte) 0xD8, 1, 2, '\r', '\n', (byte) 0xFF, (byte) 0xD9}, {9, 8, 7}};
    for (byte[] f : frames) {
      s.write(("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + f.length + "\r\n\r\n")
          .getBytes(StandardCharsets.US_ASCII));
      s.write(f);
      s.write("\r\n".getBytes(StandardCharsets.US_ASCII));
    }
    Mjpeg m = new Mjpeg(new ByteArrayInputStream(s.toByteArray()));
    assertArrayEquals(frames[0], m.next());
    assertArrayEquals(frames[1], m.next());
    assertNull(m.next());
  }

  @Test
  public void decodesMuLawLikeOpenZiot() {
    short[] pcm = LiveAudio.ulaw(new byte[] {(byte) 0xFF, (byte) 0x7F, 0x00, (byte) 0x80});
    assertEquals(0, pcm[0]); // μ-law silence
    assertEquals(0, pcm[1]);
    assertEquals(-32124, pcm[2]); // loudest negative
    assertEquals(32124, pcm[3]); // loudest positive
  }
}
