# Viewer Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consistent professional English UI for login + viewer, lighter live video, fewer false motion triggers.
**Architecture:** Static `server/viewer.html` (vanilla JS) talking to the existing JSON API; login HTML in `camera_service.py`; motion logic in `Recorder.run`.
**Tech Stack:** Python 3.14 stdlib + Pillow (server), vanilla HTML/CSS/JS, node for the viewer test.
**Spec:** `docs/superpowers/specs/2026-12-20-viewer-redesign-design.md`

## Global Constraints
- No new dependencies; tests run on the box with `/srv/open-ziot/.venv/bin/python3` (PC lacks Pillow/tzdata).
- Existing URLs, JSON fields and control actions stay unchanged (HA, camwatch app, go2rtc-odm depend on them).
- CSP stays: inline script/style only, `img-src 'self' blob:`.

## Review Focus
1. Stream limit (4 per camera) reached → page must fall back to snapshots, not show a broken image. (Task 2 manual check.)
2. Camera offline → badge OFFLINE, meters idle, no error spam. (Task 2 viewer test: failed fetch keeps running.)
3. Lamp switched on / night vision toggled → no motion trigger. (Task 1 test.)
4. Real local motion while light is steady → still triggers. (Task 1 test.)
5. Hidden tab → no requests. (Task 2 viewer test.)

---

### Task 1: Background-based motion detection
**Files:** Modify `server/camera_recorder.py` (`Recorder.run`, new helper `motion_score`); Test `tests/test_recorder.py`.
**Interfaces:** Produces `Recorder.measure_motion(self, picture: bytes) -> float` (0-100); `self.motion_score` stays the status value; background kept in `self.background` (list[float] or None).
- [ ] Test: feed 10 identical frames, then frames brightened by +60 → `motion_hits` stays 0 and no recording; then a frame with a 20x12 block changed → score ≥ 10.
- [ ] Implement per spec (alpha 0.05, cell threshold 20, jump 25).
- [ ] Run test_recorder on the box: passes.

### Task 2: Viewer and login redesign
**Files:** Rewrite `server/viewer.html`; modify `Viewer.login_page` in `server/camera_service.py`; update `tests/test_viewer.cjs`.
**Interfaces:** Consumes `/status.json` (frames, width, height, night_vision), `/recording.json`, `/files.json`, `/cameras.json`, `POST control` actions start/stop/photo/settings/delete/night_vision/rename_camera/remove_camera/add_camera; keeps global `request(path, options)` for the test.
- [ ] Viewer test: no fetch before load; `request` timeout still 8000 ms; with `document.hidden = true` the pollers make no fetch.
- [ ] Build page per spec; login page uses the same theme.
- [ ] Run node test, server tests on the box; screenshot via a local mock server for visual check.

### Task 3: Deploy (after owner approval)
- [ ] Backup changed files on the box, install, restart open-ziot only, verify `/`, `/login`, stream, status.
