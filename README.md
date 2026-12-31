<p align="center">
  <img src="src/assets/com.marley.bar-gtk.png" width="128" height="128" alt="bar-gtk logo" />
</p>

# bar-gtk

GTK4 and Libadwaita Wayland status bar with a GUI editor. Lets you build, style, and tweak your bars and wallpaper widgets live without hand editing config files or CSS (though you still can if you want to).

## What it does

- Native Wayland bars via `gtk4-layer-shell` with multi bar, multi monitor, top/bottom/left/right edges, workspace pinning, and hover auto hide (or zero bar mode if you only want wallpaper widgets)
- Live GUI editor for dragging modules into Left/Center/Right zones, picking templates, and tweaking layout/colors/fonts in real time
- 4 layout presets (Full Width, Floating Rounded, Floating Islands, Compact Dock), 6 bar color schemes, and a custom CSS editor that locks conflicting GUI sliders so they don't fight your manual overrides
- 29 built in modules: Workspaces, Active Window, Window Taskbar, Clock & Calendar, Quick Settings panel (volume, mic, brightness, power profiles, night light, WiFi, Bluetooth, DND, Keep Awake, power), System Tray (SNI + DBusMenu, color or mono), Notifications & DND, Audio, Network, Bluetooth, Brightness, Battery, CPU/GPU/RAM/Temps/Disk telemetry, Media Player, Keyboard Layout, Keep Awake, App Launcher, and Power Menu
- 16 draggable wallpaper widgets on a mini virtual screen canvas (Clock, System Monitor, Temps, Clocks, Disk, Now Playing, Weather, App Shortcut, Sticky Note, Custom Script, or any built in bar module) with shapes, presets, workspace pinning, and click through mode
- Custom Widget Studio: turn any shell/Python script (plain text or Waybar style JSON) or installed app into a bar module or wallpaper widget with click and scroll actions
- Export/import single bars, single custom widgets, or your whole config as JSON
- Same switchable accent colors as my other GTK4 apps (Adwaita Default, Ryzen Red, DLSS Green, 14nm+++ Blue, Archbtw Blue, Saints Purple, Noctua Brown)

## Supported WMs

Bars render on any compositor that supports `zwlr_layer_shell_v1`.

Just a heads up: I daily drive Hyprland, so that's what I actually test live. I still try to keep Sway, Niri, and other wlroots compositors working, so if something acts weird on your setup feel free to open an issue.

| WM | Monitors | Workspaces & Pinning | Window & Taskbar | Events |
|---|---|---|---|---|
| **Hyprland** (0.56+ Lua & legacy) | `hyprctl` | `hyprctl` + rules | `hyprctl` | Socket2 |
| **Sway / SwayFX** | `swaymsg` | `swaymsg` + config | `swaymsg` | Subscribe |
| **Niri** | `niri msg` | `niri msg` + KDL | `niri msg` | Event stream |
| **Qtile Wayland** | `wlr-randr` / GDK | `qtile cmd-obj` | `qtile cmd-obj` | Polling |
| **River / Wayfire / Labwc / MangoWC / dwl** | `wlr-randr` / GDK | `riverctl` / config / `mmsg` | `lswt` + `wlrctl` / `mmsg` | Polling |

## Requirements

Required:
- Python 3.11+
- `gtk4` >= 4.16 + `libadwaita` >= 1.6 + `python-gobject` + `python-cairo`
- `gtk4-layer-shell`

Optional (only install what you use):
- `libpulse` (`pactl`) or `wireplumber` (`wpctl`) for Sound & Volume
- `networkmanager` (`nmcli`) or `iwd` (`iwctl`) for Network / WiFi picker
- `bluez-utils` (`bluetoothctl`) for Bluetooth
- `playerctl` for Media Player & Now Playing widget
- `brightnessctl` or `light` for Brightness controls
- `swaync`, `mako`, `dunst`, or `fnott` for Notifications & DND
- `power-profiles-daemon` (`powerprofilesctl`) for Power Profiles in Quick Settings
- `hyprsunset`, `wlsunset`, or `gammastep` for Night Light in Quick Settings
- `nvidia-utils` (`nvidia-smi`) for NVIDIA GPU telemetry
- `wlr-randr`, `lswt`, `wlrctl` for wlroots compositors (River, Labwc, Wayfire, MangoWC, dwl)
- `launcher-gtk` for the App Launcher module

## Install

**Arch (easiest):**

```bash
yay -S bar-gtk
```

Or build from this repo:

```bash
git clone https://github.com/marleylinux/bar-gtk
```
```bash
cd bar-gtk
makepkg -si
```

**Other distros:**

```bash
git clone https://github.com/marleylinux/bar-gtk
```
```bash
cd bar-gtk
sudo ./install.sh
```

Then launch "bar-gtk" from your menu or run `bar-gtk` for the editor, or `bar-gtk --bar` to start the bar directly.

## Autostart

You can toggle login autostart in Settings, or add `bar-gtk --bar` to your WM config:

- **Hyprland:** `exec-once = bar-gtk --bar`
- **Sway:** `exec bar-gtk --bar`
- **Niri:** `spawn-at-startup "bar-gtk" "--bar"`

## CLI & Editing in Vim

Everything lives in standard XDG paths (`~/.config/bar-gtk/config.json` and `~/.config/bar-gtk/custom.css`, daemon logs at `~/.cache/bar-gtk/daemon.log`). If you edit files by hand, reload live with:

```bash
bar-gtk --reload
```

Other flags: `--bar`, `--start`, `--restart`, `--status`, `--toggle-tiles`, `--stop`. Inside the GUI, `Ctrl+F` / `Ctrl+K` searches the sidebar and `F5` reloads from disk.

For running straight from the repo without installing, swap `bar-gtk` for `python3 src/app.py`.

## Uninstall

```bash
sudo ./uninstall.sh
```

## License

GPL-3.0

---

### Check out my other repos:

| [<img src="https://raw.githubusercontent.com/marleylinux/cpupower-gtk/main/src/assets/com.marley.cpupower-gtk.png" width="48" height="48" /><br/>cpupower-gtk](https://github.com/marleylinux/cpupower-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/Ryzenadj-gtk/main/src/assets/com.marley.ryzenadj-gtk.png" width="48" height="48" /><br/>Ryzenadj-gtk](https://github.com/marleylinux/Ryzenadj-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/FastFlowLM-gtk/main/src/assets/com.marley.FastFlowLM-gtk.png" width="48" height="48" /><br/>FastFlowLM-gtk](https://github.com/marleylinux/FastFlowLM-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/arch-gtk/main/src/assets/com.marley.arch-gtk.png" width="48" height="48" /><br/>arch-gtk](https://github.com/marleylinux/arch-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/bar-gtk/main/src/assets/com.marley.bar-gtk.png" width="48" height="48" /><br/>bar-gtk](https://github.com/marleylinux/bar-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/launcher-gtk/main/src/assets/com.marley.launcher-gtk.png" width="48" height="48" /><br/>launcher-gtk](https://github.com/marleylinux/launcher-gtk) |
|---|---|---|---|---|---|
