package dev.homedroid.camwatch;

/** Decides when to alert: once per new automatic (motion/noise) recording. */
final class MotionWatch {
  private String lastId;

  /**
   * @param id recording id from /recording.json, null when nothing is recording
   * @param reason "motion", "noise" or "manual"
   * @return the reason to alert for, or null
   */
  String update(String id, String reason) {
    String previous = lastId;
    lastId = id;
    if (id == null || id.equals(previous) || "manual".equals(reason)) return null;
    return reason;
  }
}
