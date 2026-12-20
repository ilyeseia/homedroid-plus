# service-power: on/off switches in Home Assistant

Turn memory-heavy services off and on from Home Assistant (dashboard or phone app). "Off" survives restarts:
Homedroid restarts a stopped deployment by itself, so stopping a process is not enough.

| Switch | Freed when off (measured) |
|---|---|
| OmniRoute | about 460 MB (RAM + swap) |
| FreeLLMAPI | about 60–100 MB |
| ESPHome Device Builder | about 90 MB |
| Open ZIOT (camera receiver) | about 40 MB; the camera stops recording while off |

Only processes Home Assistant's user started can be stopped from it: a copy started as root (for example
from an ADB root shell) ignores the switch. Start services only through Homedroid or the switch.

## How it works

- `service-power <omniroute|freellmapi|esphome> <on|off|state>` keeps a flag file per service:
  `/etc/omniroute/disabled`, `/etc/freellmapi/disabled`, `/root/esphome/disabled`, `/etc/open-ziot/disabled`.
- **off** creates the flag, then stops the service's processes (TERM, then KILL after 3 s).
- The deployments' `homedroid-start.sh` wait while the flag exists, so when Homedroid restarts them they sit
  idle in `sleep` and use almost no memory:

  ```sh
  while [ -e /etc/omniroute/disabled ]; do sleep 10; done
  ```

- **on** removes the flag; a waiting deployment starts within 10 s. ESPHome has no supervisor here (Home
  Assistant starts it at boot with a `shell_command`), so `on` runs its start script directly. That script
  gets the same check as its first line:

  ```sh
  [ -e /root/esphome/disabled ] && { echo "ESPHome is switched off"; exit 0; }
  ```

- **state** prints `on` or `off` from the flag, which Home Assistant polls every 30 s.

## Install

1. Copy `service-power` to `/usr/local/bin/service-power` in the Alpine rootfs and make it executable.
2. Add the flag check to each service's start script (already in `../omniroute`, `../freellmapi` and `../../open-ziot/homedroid`).
3. Append `home-assistant.yaml` to Home Assistant's `configuration.yaml` (it must not already have a
   top-level `command_line:`; merge the list if it does), check the configuration, restart Home Assistant.

Adding a switch later needs no restart: call the `command_line.reload` action.

Home Assistant must see the host's processes: Homedroid binds `/proc` into its proot, which `pkill` needs.
