<p align="center">
  <img src="src/assets/com.marley.bar-gtk.png" width="128" height="128" alt="bar-gtk logo" />
</p>

# bar-gtk

GTK4 and Libadwaita Wayland status bar with a visual GUI studio. Built for Wayland window managers like Hyprland, Sway, Niri, and wlroots compositors so you can build, style, and tweak your bars live without hand editing config files or CSS.

## What it does

- **Live Wayland Bar Engine**: Runs natively via `gtk4-layer-shell` with support for multiple bars (or **0 bar mode** for wallpaper widgets only setups), per monitor placement, workspace pinning, Top/Bottom/Left/Right edges, exclusive zones, hover **Auto Hide**, single bar export/import, and instant live reload over local IPC
- **Visual GUI Studio**: Live Left/Center/Right layout preview strip, searchable **+ Add Module** picker with missing tool hints, **Bar Templates** for quick starting layouts, Undo toasts for accidental deletes, and confirmation prompts before deleting a bar
- **Global Bar & Widget Styling**: Four layout presets (Minimal Full Width, Floating Rounded, Floating Islands, Compact Dock), six **Bar Color Schemes** (3AM Rice, Dotfile Lavender, Frosty Kernel, Retro CRT, Flashbang Light, Frosted Glass), native font picker, live sliders for size, margins, radius, opacity, borders, shadows, and popover sizing, **Global Bar & Widget Styling** controls, plus a **Quick CSS Builder** with live selectors and **Custom CSS conflict locking** so GUI style controls never silently fight your manual CSS overrides
- **29 Built in Modules**:
  - **System & Controls**: Quick Settings Panel (volume, mic, brightness, Power Profiles via `powerprofilesctl`, Night Light via `hyprsunset`/`wlsunset`/`gammastep`, WiFi, Bluetooth, DND, Keep Awake, Wallpaper Widgets toggle, and power drawer), System Tray (StatusNotifierItem + DBusMenu with Colored and Monochrome modes), Notifications & DND (`swaync`, `mako`, `dunst`, `fnott`), Sound & Volume popover with output switcher, Network popover with WiFi toggle and network picker, Bluetooth popover with paired device controls, Brightness, Battery, and Power Menu
  - **Desktop & Info**: Workspaces, Active Window, Window Taskbar (dock style open window icons with right click menu for focus, fullscreen, float, close, and kill), Clock & Calendar popover, CPU & RAM telemetry (plus standalone **CPU Usage**, **CPU Speed**, **GPU Usage**, **GPU Speed**, and **RAM Usage** modules), Temperature (live CPU & GPU temps with full sensor popover), Disk Usage (live filesystem usage with mounted drives popover), Media Player (MPRIS), Keyboard Layout, Keep Awake, App Launcher, Bar Settings button, Wallpaper Widgets toggle, Dividers, and Spacers
  - Every module adapts cleanly to both horizontal and vertical bars
- **16 Wallpaper Widgets & Virtual Screen Canvas**: Drag, drop, and resize 16 wallpaper widgets (Live Clock, System Monitor, CPU & GPU Temps, CPU & GPU Speed, Disk Usage, Now Playing, Weather, App Shortcut, Sticky Note, Custom Script, plus standalone telemetry widgets and **any built in bar module**) on a mini virtual screen matching your monitor. Supports Square, Rectangle, Tall, Circle, and Pill shapes, text alignment, one click presets (Frosted Glass, Wallpaper Text Only, Solid Accent Cards), workspace pinning, and Click Through mode
- **Custom Widget Studio (Make Your Own Modules)**: Build your own bar modules or wallpaper widgets right in the GUI without touching config files. Run any shell command or Python script on a timer (supports plain text or Waybar style JSON output with `text`, `tooltip`, and `class`), or turn any installed app into a clickable button. Includes left click, right click, and scroll actions, custom CSS classes, a live pill preview, built in command tester, starter templates, and one click placement onto any bar zone or straight onto your wallpaper
- **Share & Back Up Everything**: Export and import **single bars**, **single custom widgets**, or your **entire config** as clean JSON files so you can back up your setup or share a bar or custom module with other people
- **Accent colors**: Same switchable themes as `arch-gtk`, `Ryzenadj-gtk`, and `cpupower-gtk` (Adwaita Default, Ryzen Red, DLSS Green, 14nm+++ Blue, Archbtw Blue, Saints Purple, Noctua Brown)

## Supported Wayland WMs

All bars render natively via `gtk4-layer-shell` on any compositor that supports `zwlr_layer_shell_v1`.

Just a heads up: I personally run Hyprland, so that's the main WM I test live. I still try my best to keep Sway, Niri, and other wlroots compositors working properly, so if anything acts weird on your setup feel free to open an issue.

| Window Manager | Monitors | Workspaces & Pinning | Active Window & Taskbar | Live Events |
|---|---|---|---|---|
| **Hyprland** (0.56+ Lua & legacy) | Native (`hyprctl`) | Native (`hyprctl` + rules) | Native (`hyprctl`) | Native socket2 |
| **Sway / SwayFX** | Native (`swaymsg`) | Native (`swaymsg` + config) | Native (`swaymsg`) | Native subscribe |
| **Niri** | Native (`niri msg`) | Native (`niri msg` + KDL) | Native (`niri msg`) | Native event stream |
| **Qtile Wayland** | `wlr-randr` / GDK | Native (`qtile cmd-obj`) | Native (`qtile cmd-obj`) | Polling |
| **River** (`river-classic` / 0.3) | `wlr-randr` / GDK | Clickable `riverctl` tags | `lswt` + `wlrctl` | Polling |
| **Wayfire** | `wlr-randr` / GDK | `wayfire.ini` grid | `lswt` + `wlrctl` | Polling |
| **Labwc** | `wlr-randr` / GDK | `rc.xml` desktops | `lswt` + `wlrctl` | Polling |
| **MangoWC / dwl** | `wlr-randr` / GDK | Native (`mmsg`) | Native (`mmsg`) / `lswt` + `wlrctl` | Polling |

## Requirements

Required:
- Python 3.11+
- `gtk4` (>= 4.16) + `libadwaita` (>= 1.6) + `python-gobject` + `python-cairo`
- `gtk4-layer-shell`

Optional (only install what you actually use):
- `libpulse` (`pactl`, full Sound & Volume controls + output switcher) or `wireplumber` (`wpctl`, volume/mute controls)
- `networkmanager` (`nmcli`, full Network status, WiFi toggle + network picker) or `iwd` (`iwctl`, status + WiFi toggle; falls back to `/sys/class/net`)
- `bluez-utils` (`bluetoothctl` for Bluetooth power and paired device switching)
- `playerctl` (Media Player module and Now Playing wallpaper widget)
- `brightnessctl` or `light` (scroll and slider controls for Brightness)
- `swaync`, `mako`, `dunst`, or `fnott` (Notifications & DND module)
- `power-profiles-daemon` (`powerprofilesctl` for Power Profiles in Quick Settings)
- `hyprsunset`, `wlsunset`, or `gammastep` (Night Light toggle in Quick Settings)
- `nvidia-utils` (`nvidia-smi` for NVIDIA GPU usage, clock speed, and temperature telemetry)
- `wlr-randr`, `lswt`, and `wlrctl` (Monitor detection, Active Window, and clickable Window Taskbar on wlroots compositors like River, Labwc, Wayfire, MangoWC, and dwl)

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

Then launch "bar-gtk" from your menu or run `bar-gtk` for the studio, or `bar-gtk --bar` to start the live bar directly.

## WM Autostart

You can enable login autostart from Settings inside the studio, or add `bar-gtk --bar` directly to your compositor config:

- **Hyprland** (`~/.config/hypr/hyprland.conf`):
  ```ini
  exec-once = bar-gtk --bar
  ```
- **Sway** (`~/.config/sway/config`):
  ```
  exec bar-gtk --bar
  ```
- **Niri** (`~/.config/niri/config.kdl`):
  ```kdl
  spawn-at-startup "bar-gtk" "--bar"
  ```

## Running without installing (for testing)

Launch the GUI studio:

```bash
python3 src/app.py
```

Start the live bar directly (or detached in the background):

```bash
python3 src/app.py --bar
python3 src/app.py --start
```

Check status, reload, restart, toggle wallpaper widgets, or stop a running daemon from the CLI:

```bash
python3 src/app.py --status
python3 src/app.py --reload
python3 src/app.py --restart
python3 src/app.py --toggle-tiles
python3 src/app.py --stop
```

## Shortcuts

- `Ctrl+F` or `Ctrl+K` → search sidebar
- `F5` → refresh config, status, and reload bar

## File Locations (Editing in Vim / Terminal)

If you prefer editing your setup directly in Vim, Neovim, or any text editor, everything lives in standard XDG locations:

| File | Purpose |
|---|---|
| `~/.config/bar-gtk/config.json` | Main config (bars, monitor and workspace rules, modules, styling, wallpaper widgets, custom widgets) |
| `~/.config/bar-gtk/custom.css` | Custom GTK4 CSS overrides (loaded above built in bar and widget styles; stays in sync with the Studio CSS editor) |
| `~/.config/autostart/bar-gtk.desktop` | Login autostart entry (created when autostart is enabled in Settings) |
| `$XDG_RUNTIME_DIR/bar-gtk.sock` | Local Unix IPC socket used by `--status`, `--reload`, `--restart`, `--toggle-tiles`, and `--stop` |
| `~/.cache/bar-gtk/daemon.log` | Live bar daemon log output (including any custom CSS syntax warnings) |
| `/usr/share/bar-gtk/` and `/usr/bin/bar-gtk` | System install files when installed from the AUR or `install.sh` |

After editing `config.json` or `custom.css` by hand, apply changes live with:

```bash
bar-gtk --reload
```

Or press `F5` inside the GUI studio to pull your manual edits back into the studio and reload the bar.

## Uninstall

```bash
sudo ./uninstall.sh
```

## License

GPL-3.0

---

### Check out my other repos:

| [<img src="https://raw.githubusercontent.com/marleylinux/cpupower-gtk/main/src/assets/com.marley.cpupower-gtk.png" width="48" height="48" /><br/>cpupower-gtk](https://github.com/marleylinux/cpupower-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/Ryzenadj-gtk/main/src/assets/com.marley.ryzenadj-gtk.png" width="48" height="48" /><br/>Ryzenadj-gtk](https://github.com/marleylinux/Ryzenadj-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/FastFlowLM-gtk/main/src/assets/com.marley.FastFlowLM-gtk.png" width="48" height="48" /><br/>FastFlowLM-gtk](https://github.com/marleylinux/FastFlowLM-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/arch-gtk/main/src/assets/com.marley.arch-gtk.png" width="48" height="48" /><br/>arch-gtk](https://github.com/marleylinux/arch-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/bar-gtk/main/src/assets/com.marley.bar-gtk.png" width="48" height="48" /><br/>bar-gtk](https://github.com/marleylinux/bar-gtk) |
|---|---|---|---|---|
