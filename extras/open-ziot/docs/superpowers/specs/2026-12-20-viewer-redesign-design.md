# Viewer redesign and steadier motion detection — design

**Why:** the owner wants the camera page (login + viewer at :18886) to look consistent and professional, load the
weak H96 box and flaky Wi-Fi less, and raise fewer false motion recordings.

**Decided with the owner:** English UI (unchanged language). Single static `server/viewer.html`, no libraries or build.
No sign-out button, no event history (clips go to Telegram and are deleted locally).

**Approaches:** (picked) rewrite the vanilla page in place; (rejected) a framework such as React: needs a build step and
weighs on the box. Motion: (picked) compare against a slowly updated background after removing the global brightness
change; (rejected) keep previous-frame diff: any lamp or night-vision switch counts as motion.

**Design**
- One dark theme shared by `/login` and the viewer (same CSS variables, system font), responsive for phone, TV, desktop.
- Header: title + camera tabs (live dot, REC mark) + "All" grid. Video card with status badge: LIVE/OFFLINE, fps, size, REC timer.
- Toolbar under the video: Record, Photo, Audio, Night vision (Off/On/Auto), Fullscreen.
- Live video: `<img src="stream.mjpeg">`; on error fall back to polling `snapshot.jpg` (~3/s) and retry the stream after 30 s.
- fps = delta of `/status.json` `frames` over the poll interval (server truth).
- Detection card: Motion and Noise toggles, live meters (motion %, noise dBFS) with a marker at the saved threshold,
  number inputs for thresholds, tail seconds, interval photos; Save.
- Saved files card and Cameras card (rename, night vision, add/remove) keep today's behaviour.
- All polling pauses while `document.hidden`; recording/levels every 1 s, cameras every 5 s, files every 10 s.
- Motion: 32x24 grey; background = running average (alpha 0.05); score = % of cells whose |(cur-mean cur) - (bg-mean bg)| > 20;
  if the frame mean jumps > 25 grey levels vs background, reset the background and score 0 for that frame.

**Left to the builder:** exact colours/spacing, icons as text/emoji, markup structure.
