# service-power: on/off switches in Home Assistant

Turn memory-heavy services off and on from Home Assistant (dashboard or phone app). "Off" survives restarts:
Homedroid restarts a stopped deployment by itself, so stopping a process is not enough.

| Switch | Freed when off (measured) |
|---|---|
| OmniRoute | about 460 MB (RAM + swap) |
| FreeLLMAPI | about 60–100 MB |
| ESPHome Device Builder | about 90 MB |
| Open ZIOT (camera receiver) | about 40 MB; the camera stops recording while off |
| Teldra | about 110 MB |
| n8n (module) | about 350–400 MB |
| OpenCode (module) | about 85 MB |
| Node-RED (module) | about 110–160 MB; its flows stop while off |

Only processes Home Assistant's user started can be stopped from it: a copy started as root (for example
from an ADB root shell) ignores the switch. Start services only through Homedroid or the switch.

## How it works

- `service-power <omniroute|freellmapi|esphome|open-ziot|teldra|opencode|n8n|node-red> <on|off|state>` keeps a flag file per service:
  `/etc/omniroute/disabled`, `/etc/freellmapi/disabled`, `/root/esphome/disabled`, `/etc/open-ziot/disabled`,
  `/etc/teldra/disabled`; the modules are below.
- **off** creates the flag, then stops the service's processes (TERM, then KILL after 25 s).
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

## Modules (n8n, OpenCode, Node-RED)

Homedroid modules start from a script baked into the app, and the dashboard's own module stop restarts the
whole Homedroid server, so a switch cannot use either. Instead a small wrapper replaces the module's binary
and holds only the service start while the flag exists; every other call passes straight through:

| Module | Wrapper | Real binary | Flag |
|---|---|---|---|
| OpenCode (Alpine rootfs) | `/usr/local/bin/opencode` ← `opencode-wrapper` | `opencode.real` | `/etc/opencode/disabled` |
| n8n (`images/n8n-server`) | `/usr/local/bin/node` ← `n8n-node-wrapper` | `node.real` | `/storage/emulated/0/Homedroid/power/n8n.disabled` |
| Node-RED (`images/node-red-server`) | `/usr/local/bin/node` ← `node-red-node-wrapper` | `node.real` | `/storage/emulated/0/Homedroid/power/node-red.disabled` |

The n8n and Node-RED flags live on shared storage because that is the one folder both Home Assistant and
those images can see. Install each wrapper by renaming the binary to `*.real` and putting the wrapper in its place
(owned by the app user, mode 755). A module update replaces the wrapper: the module keeps working, the
switch silently stops working until the wrapper is put back. `off` waits up to 25 s after SIGTERM, so
n8n can finish running executions; the module switches have `command_timeout: 45`.

## Install

1. Copy `service-power` to `/usr/local/bin/service-power` in the Alpine rootfs and make it executable.
2. Add the flag check to each service's start script (already in `../omniroute`, `../freellmapi`, `../teldra` and `../../open-ziot/homedroid`).
3. Append `home-assistant.yaml` to Home Assistant's `configuration.yaml` (it must not already have a
   top-level `command_line:`; merge the list if it does), check the configuration, restart Home Assistant.

Adding a switch later needs no restart: call the `command_line.reload` action.

Home Assistant must see the host's processes: Homedroid binds `/proc` into its proot, which `pkill` needs.
