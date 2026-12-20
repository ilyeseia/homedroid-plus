package dev.homedroid.camwatch;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;

/** Reads JPEG frames from open-ziot's multipart/x-mixed-replace stream (each part has Content-Length). */
final class Mjpeg {
  private final InputStream in;

  Mjpeg(InputStream in) {
    this.in = new BufferedInputStream(in, 65536);
  }

  /** Next JPEG frame, or null when the stream ends. */
  byte[] next() throws IOException {
    int length = -1;
    String line;
    while ((line = readLine()) != null) {
      if (line.isEmpty()) {
        if (length >= 0) break;
        continue;
      }
      int colon = line.indexOf(':');
      if (colon > 0 && line.substring(0, colon).trim().equalsIgnoreCase("Content-Length")) {
        try {
          length = Integer.parseInt(line.substring(colon + 1).trim());
        } catch (NumberFormatException e) {
          throw new IOException("Bad Content-Length");
        }
      }
    }
    if (line == null) return null;
    if (length <= 0 || length > 4 << 20) throw new IOException("Bad frame length " + length);
    byte[] data = new byte[length];
    int read = 0;
    while (read < length) {
      int n = in.read(data, read, length - read);
      if (n < 0) return null;
      read += n;
    }
    return data;
  }

  private String readLine() throws IOException {
    ByteArrayOutputStream out = new ByteArrayOutputStream(64);
    int b;
    while ((b = in.read()) != -1) {
      if (b == '\n') break;
      if (b != '\r') out.write(b);
      if (out.size() > 1024) throw new IOException("Header line too long");
    }
    if (b == -1 && out.size() == 0) return null;
    return out.toString("ISO-8859-1");
  }
}
