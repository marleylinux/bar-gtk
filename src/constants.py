"""Shared constants, defaults, presets, and theme palettes for bar-gtk."""
import copy
import os
import threading

APP_ID = "com.marley.bar-gtk"
DAEMON_APP_ID = "com.marley.bar-gtk.daemon"
APP_NAME = "bar-gtk"
APP_VER = "1.0.1"
REPO_URL = "https://github.com/marleylinux/bar-gtk"
ISSUE_URL = f"{REPO_URL}/issues"

_XDG_CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
CONFIG_DIR = os.path.join(_XDG_CONFIG_HOME, "bar-gtk")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
CUSTOM_CSS_PATH = os.path.join(CONFIG_DIR, "custom.css")
AUTOSTART_DIR = os.path.join(_XDG_CONFIG_HOME, "autostart")
AUTOSTART_PATH = os.path.join(AUTOSTART_DIR, "bar-gtk.desktop")

THEME_PALETTES = {
    "default": {
        "accent": None,
        "accent_text": None,
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#c77dff",
        "gpu_bg": "rgba(199, 125, 255, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "ryzen": {
        "accent": "#ed1c24",
        "accent_text": "#ed1c24",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#ed1c24",
        "gpu_bg": "rgba(237, 28, 36, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#a78bfa",
        "memory_bg": "rgba(167, 139, 250, 0.14)",
    },
    "geforce": {
        "accent": "#76b900",
        "accent_text": "#76b900",
        "accent_fg": "#0b1400",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#76b900",
        "gpu_bg": "rgba(118, 185, 0, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "intel": {
        "accent": "#0071c5",
        "accent_text": "#1e90ff",
        "cpu_fg": "#00c7fd",
        "cpu_bg": "rgba(0, 199, 253, 0.14)",
        "gpu_fg": "#5ac8fa",
        "gpu_bg": "rgba(90, 200, 250, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#a78bfa",
        "memory_bg": "rgba(167, 139, 250, 0.14)",
    },
    "arch": {
        "accent": "#1793d1",
        "accent_text": "#1793d1",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#38bdf8",
        "gpu_bg": "rgba(56, 189, 248, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#c084fc",
        "memory_bg": "rgba(192, 132, 252, 0.14)",
    },
    "saints": {
        "accent": "#7c3aed",
        "accent_text": "#7c3aed",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#a855f7",
        "gpu_bg": "rgba(168, 85, 247, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "noctua": {
        "accent": "#653025",
        "accent_text": "#c68b59",
        "accent_fg": "#f5ebe0",
        "cpu_fg": "#e7ceb5",
        "cpu_bg": "rgba(231, 206, 181, 0.14)",
        "gpu_fg": "#d4a373",
        "gpu_bg": "rgba(212, 163, 115, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#e7ceb5",
        "memory_bg": "rgba(231, 206, 181, 0.14)",
    },
}

STYLE_PRESETS = {
    "full_width": {
        "label": "Minimal Full Width",
        "description": "Clean edge to edge bar anchored flush to the screen",
        "icon": "view-fullscreen-symbolic",
        "values": {
            "full_width": True,
            "height": 34,
            "margin_top": 0,
            "margin_bottom": 0,
            "margin_left": 0,
            "margin_right": 0,
            "border_radius": 0,
            "module_radius": 8,
            "island_mode": False,
            "opacity": 0.92,
            "module_opacity": 0.0,
            "border_width": 1,
            "border_opacity": 0.12,
            "shadow": False,
            "module_spacing": 6,
            "padding_x": 10,
            "font_size": 13,
        },
    },
    "floating": {
        "label": "Floating Rounded",
        "description": "Detached rounded pill bar with subtle outer margins",
        "icon": "window-maximize-symbolic",
        "values": {
            "full_width": True,
            "height": 36,
            "margin_top": 8,
            "margin_bottom": 0,
            "margin_left": 12,
            "margin_right": 12,
            "border_radius": 14,
            "module_radius": 10,
            "island_mode": False,
            "opacity": 0.88,
            "module_opacity": 0.06,
            "border_width": 1,
            "border_opacity": 0.14,
            "shadow": True,
            "module_spacing": 6,
            "padding_x": 12,
            "font_size": 13,
        },
    },
    "islands": {
        "label": "Floating Islands",
        "description": "Transparent bar container where each module floats in its own pill",
        "icon": "view-grid-symbolic",
        "values": {
            "full_width": True,
            "height": 36,
            "margin_top": 8,
            "margin_bottom": 0,
            "margin_left": 12,
            "margin_right": 12,
            "border_radius": 14,
            "module_radius": 12,
            "island_mode": True,
            "opacity": 0.90,
            "module_opacity": 0.90,
            "border_width": 1,
            "border_opacity": 0.14,
            "shadow": True,
            "module_spacing": 8,
            "padding_x": 4,
            "font_size": 13,
        },
    },
    "dock": {
        "label": "Compact Dock",
        "description": "Centered floating bar sized to fit its modules",
        "icon": "view-app-grid-symbolic",
        "values": {
            "full_width": False,
            "height": 42,
            "margin_top": 0,
            "margin_bottom": 10,
            "margin_left": 0,
            "margin_right": 0,
            "border_radius": 18,
            "module_radius": 12,
            "island_mode": False,
            "opacity": 0.90,
            "module_opacity": 0.06,
            "border_width": 1,
            "border_opacity": 0.16,
            "shadow": True,
            "module_spacing": 8,
            "padding_x": 14,
            "font_size": 13,
        },
    },
}

BAR_COLOR_SCHEMES = {
    "midnight_rice": {
        "label": "3AM Rice",
        "description": "Deep indigo slate with crisp snow text and electric blue accent",
        "values": {
            "bg_color": "#1a1b26",
            "fg_color": "#eceff4",
            "module_bg_color": "#ffffff",
            "border_color": "#ffffff",
            "opacity": 0.90,
            "module_opacity": 0.06,
            "border_opacity": 0.14,
            "sync_accent": False,
            "custom_accent": "#7aa2f7",
        },
    },
    "dotfile_lavender": {
        "label": "Dotfile Lavender",
        "description": "Warm dark base with pastel lavender highlight",
        "values": {
            "bg_color": "#1e1e2e",
            "fg_color": "#cdd6f4",
            "module_bg_color": "#cdd6f4",
            "border_color": "#cba6f7",
            "opacity": 0.92,
            "module_opacity": 0.07,
            "border_opacity": 0.18,
            "sync_accent": False,
            "custom_accent": "#cba6f7",
        },
    },
    "frosty_kernel": {
        "label": "Frosty Kernel",
        "description": "Cool arctic slate surfaces with frost cyan accent",
        "values": {
            "bg_color": "#2e3440",
            "fg_color": "#eceff4",
            "module_bg_color": "#d8dee9",
            "border_color": "#88c0d0",
            "opacity": 0.92,
            "module_opacity": 0.08,
            "border_opacity": 0.16,
            "sync_accent": False,
            "custom_accent": "#88c0d0",
        },
    },
    "retro_crt": {
        "label": "Retro CRT",
        "description": "Retro warm charcoal with cream text and bright orange accent",
        "values": {
            "bg_color": "#282828",
            "fg_color": "#ebdbb2",
            "module_bg_color": "#ebdbb2",
            "border_color": "#d5c4a1",
            "opacity": 0.94,
            "module_opacity": 0.07,
            "border_opacity": 0.16,
            "sync_accent": False,
            "custom_accent": "#fe8019",
        },
    },
    "flashbang_light": {
        "label": "Flashbang Light",
        "description": "Clean bright bar with dark ink text for light wallpapers",
        "values": {
            "bg_color": "#f6f5f4",
            "fg_color": "#241f31",
            "module_bg_color": "#000000",
            "border_color": "#000000",
            "opacity": 0.90,
            "module_opacity": 0.06,
            "border_opacity": 0.12,
            "sync_accent": False,
            "custom_accent": "#3584e4",
        },
    },
    "frosted_glass": {
        "label": "Frosted Glass",
        "description": "Airy translucent dark glass that blends with any wallpaper",
        "values": {
            "bg_color": "#11131a",
            "fg_color": "#ffffff",
            "module_bg_color": "#ffffff",
            "border_color": "#ffffff",
            "opacity": 0.62,
            "module_opacity": 0.08,
            "border_opacity": 0.22,
            "sync_accent": True,
            "custom_accent": "#3584e4",
        },
    },
}

MODULE_CATALOG = {
    "launcher": {
        "name": "App Launcher",
        "description": "Button that opens your preferred Wayland launcher",
        "icon": "view-app-grid-symbolic",
        "defaults": {
            "icon": "view-app-grid-symbolic",
            "label": "",
            "command": "",
            "tooltip": "Open application launcher",
        },
    },
    "workspaces": {
        "name": "Workspaces",
        "description": "Live workspace switcher for Hyprland, Sway, Niri, and wlroots",
        "icon": "view-paged-symbolic",
        "defaults": {
            "show_empty": False,
            "max_workspaces": 10,
            "scroll_switch": True,
            "label_style": "number",
        },
    },
    "window": {
        "name": "Active Window",
        "description": "Displays the currently focused window title",
        "icon": "window-maximize-symbolic",
        "defaults": {
            "max_chars": 44,
            "empty_text": "Desktop",
            "show_app_class": False,
            "on_click": "",
        },
    },
    "clock": {
        "name": "Clock & Calendar",
        "description": "Live time and date with a clickable calendar popover",
        "icon": "preferences-system-time-symbolic",
        "defaults": {
            "format": "%a %b %d  %H:%M",
            "format_12h": False,
            "show_seconds": False,
            "show_calendar": True,
        },
    },
    "audio": {
        "name": "Sound & Volume",
        "description": "Live PipeWire and PulseAudio volume with scroll control and slider popover",
        "icon": "audio-volume-high-symbolic",
        "defaults": {
            "step": 5,
            "max_volume": 150,
            "show_percent": True,
        },
    },
    "network": {
        "name": "Network",
        "description": "Live WiFi or wired connection indicator with status popover",
        "icon": "network-wireless-symbolic",
        "defaults": {
            "show_label": True,
            "interval": 5,
        },
    },
    "battery": {
        "name": "Battery",
        "description": "Laptop battery percentage and charging status (auto hides on desktops)",
        "icon": "battery-good-symbolic",
        "defaults": {
            "show_percent": True,
            "low_threshold": 20,
            "hide_when_missing": True,
            "on_click": "",
        },
    },
    "telemetry": {
        "name": "CPU & RAM",
        "description": "Lightweight live CPU and memory usage directly from /proc",
        "icon": "system-run-symbolic",
        "defaults": {
            "show_cpu": True,
            "show_ram": True,
            "interval": 2,
            "on_click": "",
        },
    },
    "cpu_usage": {
        "name": "CPU Usage",
        "description": "Live CPU load percentage directly from /proc/stat",
        "icon": "system-run-symbolic",
        "defaults": {
            "interval": 2,
            "on_click": "",
        },
    },
    "cpu_speed": {
        "name": "CPU Speed",
        "description": "Live average CPU clock frequency in GHz or MHz",
        "icon": "power-profile-performance-symbolic",
        "defaults": {
            "unit": "GHz",
            "interval": 2,
            "on_click": "",
        },
    },
    "gpu_usage": {
        "name": "GPU Usage",
        "description": "Live GPU utilization percentage from DRM sysfs or nvidia-smi",
        "icon": "video-display-symbolic",
        "defaults": {
            "interval": 2,
            "on_click": "",
        },
    },
    "gpu_speed": {
        "name": "GPU Speed",
        "description": "Live GPU clock frequency in MHz or GHz",
        "icon": "power-profile-performance-symbolic",
        "defaults": {
            "unit": "MHz",
            "interval": 2,
            "on_click": "",
        },
    },
    "ram_usage": {
        "name": "RAM Usage",
        "description": "Live memory usage percentage or GiB directly from /proc/meminfo",
        "icon": "drive-harddisk-symbolic",
        "defaults": {
            "display": "percent",
            "interval": 2,
            "on_click": "",
        },
    },
    "temperature": {
        "name": "Temperature",
        "description": "Live CPU and GPU temperatures from hwmon, thermal zones, or nvidia-smi",
        "icon": "weather-clear-symbolic",
        "defaults": {
            "source": "both",
            "unit": "C",
            "warn_temp": 80,
            "interval": 3,
            "on_click": "",
        },
    },
    "disk": {
        "name": "Disk Usage",
        "description": "Live filesystem free or used space with mounted drives popover",
        "icon": "drive-harddisk-symbolic",
        "defaults": {
            "path": "/",
            "display": "free",
            "warn_percent": 90,
            "interval": 30,
            "on_click": "",
        },
    },
    "media": {
        "name": "Media Player",
        "description": "Now playing track info and playback controls via MPRIS (playerctl)",
        "icon": "audio-x-generic-symbolic",
        "defaults": {
            "max_chars": 28,
            "hide_when_stopped": True,
            "interval": 2,
        },
    },
    "backlight": {
        "name": "Brightness",
        "description": "Laptop display brightness with scroll control (auto hides on desktops)",
        "icon": "display-brightness-symbolic",
        "defaults": {
            "step": 5,
            "show_percent": True,
            "hide_when_missing": True,
            "on_click": "",
        },
    },
    "bluetooth": {
        "name": "Bluetooth",
        "description": "Bluetooth power status and connected device count with quick toggle popover",
        "icon": "bluetooth-active-symbolic",
        "defaults": {
            "show_label": True,
            "interval": 6,
        },
    },
    "keyboard": {
        "name": "Keyboard Layout",
        "description": "Shows active keyboard layout and switches on click",
        "icon": "input-keyboard-symbolic",
        "defaults": {
            "short_name": True,
            "interval": 3,
        },
    },
    "caffeine": {
        "name": "Keep Awake",
        "description": "One click toggle to prevent screen sleep using systemd inhibit",
        "icon": "weather-clear-night-symbolic",
        "defaults": {
            "show_label": False,
        },
    },
    "tray": {
        "name": "System Tray",
        "description": "App tray icons via StatusNotifierItem with colored or monochrome style",
        "icon": "preferences-system-notifications-symbolic",
        "defaults": {
            "icon_style": "color",
            "icon_size": 18,
            "spacing": 6,
            "hide_when_empty": True,
        },
    },
    "notifications": {
        "name": "Notifications & DND",
        "description": "Notification center button with unread count and Do Not Disturb toggle",
        "icon": "preferences-system-notifications-symbolic",
        "defaults": {
            "show_count": True,
            "interval": 3,
        },
    },
    "taskbar": {
        "name": "Window Taskbar",
        "description": "Clickable open window icons on the current workspace for dock style bars",
        "icon": "view-app-grid-symbolic",
        "defaults": {
            "current_workspace_only": True,
            "show_titles": False,
            "max_windows": 10,
            "icon_size": 18,
            "right_click_menu": True,
        },
    },
    "bar_settings": {
        "name": "Bar Settings",
        "description": "Quick button on the bar to open the bar-gtk studio window",
        "icon": "preferences-system-symbolic",
        "defaults": {
            "icon": "preferences-system-symbolic",
        },
    },
    "tiles_toggle": {
        "name": "Wallpaper Widgets Toggle",
        "description": "One click button on the bar to show or hide your Wallpaper Widgets",
        "icon": "view-grid-symbolic",
        "defaults": {
            "icon": "view-grid-symbolic",
        },
    },
    "quick_settings": {
        "name": "Quick Settings Panel",
        "description": "Minimal control center popover with volume, mic, brightness, power profiles, WiFi, Bluetooth, DND, Night Light, Keep Awake, and power actions",
        "icon": "emblem-system-symbolic",
        "defaults": {
            "show_status_icons": True,
            "panel_width": 320,
            "step": 5,
            "show_mic": True,
            "show_brightness": True,
            "show_power_profiles": True,
            "show_night_light": True,
            "show_power": True,
        },
    },
    "separator": {
        "name": "Divider",
        "description": "Subtle vertical or horizontal hairline divider between modules",
        "icon": "view-more-symbolic",
        "defaults": {
            "margin": 4,
        },
    },
    "power": {
        "name": "Power Menu",
        "description": "Quick popover for lock, suspend, logout, reboot, and shutdown",
        "icon": "system-shutdown-symbolic",
        "defaults": {
            "icon": "system-shutdown-symbolic",
            "lock_cmd": "",
        },
    },
    "spacer": {
        "name": "Spacer",
        "description": "Empty gap or expanding divider between modules",
        "icon": "object-flip-horizontal-symbolic",
        "defaults": {
            "width": 12,
            "expand": False,
        },
    },
}


def make_default_bar(bar_id: str = "main", name: str = "Main Bar") -> dict:
    return {
        "id": bar_id,
        "name": name,
        "enabled": True,
        "edge": "top",
        "monitor": "all",
        "workspaces": "",
        "layer": "top",
        "exclusive_zone": True,
        "full_width": True,
        "auto_hide": False,
        "auto_hide_delay": 600,
        "height": 36,
        "margin_top": 8,
        "margin_bottom": 0,
        "margin_left": 12,
        "margin_right": 12,
        "border_radius": 14,
        "module_radius": 10,
        "island_mode": False,
        "opacity": 0.90,
        "bg_color": "#1a1b26",
        "fg_color": "#eceff4",
        "module_bg_color": "#ffffff",
        "module_opacity": 0.06,
        "border_color": "#ffffff",
        "border_width": 1,
        "border_opacity": 0.14,
        "shadow": True,
        "sync_accent": True,
        "custom_accent": "#3584e4",
        "font_family": "",
        "font_size": 13,
        "font_weight": 700,
        "icon_size": 16,
        "module_spacing": 6,
        "padding_x": 12,
        "menu_width": 220,
        "menu_padding": 14,
        "menu_radius": 16,
        "menu_font_size": 13,
        "menu_item_padding": 8,
        "modules_left": [
            {"id": "launcher-1", "type": "launcher", "config": copy.deepcopy(MODULE_CATALOG["launcher"]["defaults"])},
            {"id": "workspaces-1", "type": "workspaces", "config": copy.deepcopy(MODULE_CATALOG["workspaces"]["defaults"])},
            {"id": "window-1", "type": "window", "config": copy.deepcopy(MODULE_CATALOG["window"]["defaults"])},
        ],
        "modules_center": [
            {"id": "clock-1", "type": "clock", "config": copy.deepcopy(MODULE_CATALOG["clock"]["defaults"])},
        ],
        "modules_right": [
            {"id": "media-1", "type": "media", "config": copy.deepcopy(MODULE_CATALOG["media"]["defaults"])},
            {"id": "telemetry-1", "type": "telemetry", "config": copy.deepcopy(MODULE_CATALOG["telemetry"]["defaults"])},
            {"id": "audio-1", "type": "audio", "config": copy.deepcopy(MODULE_CATALOG["audio"]["defaults"])},
            {"id": "network-1", "type": "network", "config": copy.deepcopy(MODULE_CATALOG["network"]["defaults"])},
            {"id": "battery-1", "type": "battery", "config": copy.deepcopy(MODULE_CATALOG["battery"]["defaults"])},
            {"id": "tray-1", "type": "tray", "config": copy.deepcopy(MODULE_CATALOG["tray"]["defaults"])},
            {"id": "power-1", "type": "power", "config": copy.deepcopy(MODULE_CATALOG["power"]["defaults"])},
        ],
    }


BAR_TEMPLATES = {
    "standard_top": {
        "label": "Standard Top Bar",
        "description": "Full featured top status bar with workspaces, clock, telemetry, audio, network, tray, and power",
        "icon": "view-fullscreen-symbolic",
    },
    "bottom_dock": {
        "label": "Bottom App Dock",
        "description": "Centered compact dock at the bottom with App Launcher and Window Taskbar",
        "icon": "view-app-grid-symbolic",
    },
    "minimal_status": {
        "label": "Minimal Status Bar",
        "description": "Clean floating bar with just Workspaces, Clock, and Quick Settings Panel",
        "icon": "view-paged-symbolic",
    },
    "vertical_side": {
        "label": "Vertical Side Bar",
        "description": "Slim left edge vertical bar with Launcher, Workspaces, Clock, Audio, Tray, and Quick Settings",
        "icon": "sidebar-show-symbolic",
    },
}


def make_bar_from_template(template_key: str, bar_id: str, name: str) -> dict:
    """Create a new bar preconfigured from one of the built in BAR_TEMPLATES."""
    bar = make_default_bar(bar_id, name)

    def _mod(mtype: str, idx: int = 1, overrides: dict | None = None) -> dict:
        cfg = copy.deepcopy(MODULE_CATALOG[mtype]["defaults"])
        if overrides:
            cfg.update(overrides)
        return {"id": f"{mtype}-{idx}", "type": mtype, "config": cfg}

    if template_key == "bottom_dock":
        bar.update(copy.deepcopy(STYLE_PRESETS["dock"]["values"]))
        bar["edge"] = "bottom"
        bar["modules_left"] = [_mod("launcher", 1)]
        bar["modules_center"] = [_mod("taskbar", 1, {"current_workspace_only": False, "icon_size": 22})]
        bar["modules_right"] = [_mod("bar_settings", 1)]
    elif template_key == "minimal_status":
        bar.update(copy.deepcopy(STYLE_PRESETS["floating"]["values"]))
        bar["edge"] = "top"
        bar["modules_left"] = [_mod("workspaces", 1)]
        bar["modules_center"] = [_mod("clock", 1)]
        bar["modules_right"] = [_mod("tray", 1), _mod("quick_settings", 1)]
    elif template_key == "vertical_side":
        bar.update(copy.deepcopy(STYLE_PRESETS["floating"]["values"]))
        bar["edge"] = "left"
        bar["height"] = 44
        bar["margin_top"] = 10
        bar["margin_bottom"] = 10
        bar["margin_left"] = 8
        bar["margin_right"] = 0
        bar["padding_x"] = 6
        bar["modules_left"] = [_mod("launcher", 1), _mod("workspaces", 1)]
        bar["modules_center"] = [_mod("clock", 1)]
        bar["modules_right"] = [_mod("audio", 1, {"show_percent": False}), _mod("tray", 1), _mod("quick_settings", 1)]
    return bar


def make_default_custom_widgets() -> list[dict]:
    return [
        {
            "id": "custom-kernel",
            "name": "Kernel Version",
            "icon": "computer-symbolic",
            "command": "uname -r",
            "interval": 60,
            "json_output": False,
            "prefix": "",
            "suffix": "",
            "tooltip": "Running Linux kernel",
            "on_click": "",
            "on_right_click": "",
            "on_scroll_up": "",
            "on_scroll_down": "",
            "css_class": "",
        }
    ]


# Shape presets: key -> (Label, width, height, border_radius)
TILE_SHAPES = {
    "square": ("Square", 180, 180, 22),
    "rectangle": ("Rectangle", 320, 160, 20),
    "tall": ("Tall", 180, 310, 22),
    "circle": ("Circle", 180, 180, 999),
    "pill": ("Pill", 320, 96, 999),
}

# One click wallpaper widget style presets
TILE_STYLE_PRESETS = {
    "glass": {
        "label": "Frosted Glass",
        "description": "Dark translucent cards with a crisp subtle border and soft shadow",
        "icon": "preferences-desktop-appearance-symbolic",
        "values": {
            "bg_color": "#1a1b26",
            "fg_color": "#eceff4",
            "opacity": 0.84,
            "border_width": 1,
            "border_opacity": 0.14,
            "shadow": True,
            "use_accent_bg": False,
        },
    },
    "wallpaper_text": {
        "label": "Wallpaper Text Only",
        "description": "Completely transparent background so live text floats directly on your wallpaper",
        "icon": "preferences-desktop-wallpaper-symbolic",
        "values": {
            "bg_color": "#1a1b26",
            "fg_color": "#ffffff",
            "opacity": 0.0,
            "border_width": 0,
            "border_opacity": 0.0,
            "shadow": False,
            "use_accent_bg": False,
        },
    },
    "solid_accent": {
        "label": "Solid Accent Cards",
        "description": "Bold live tiles filled with your active studio accent color",
        "icon": "starred-symbolic",
        "values": {
            "opacity": 0.94,
            "border_width": 0,
            "border_opacity": 0.0,
            "shadow": True,
            "sync_accent": True,
            "use_accent_bg": True,
        },
    },
}

TILE_CATALOG = {
    "clock": {
        "name": "Live Clock",
        "description": "Big bold clock and calendar date sitting cleanly on your wallpaper",
        "icon": "preferences-system-time-symbolic",
        "size": "wide",
        "defaults": {
            "format_12h": False,
            "show_seconds": False,
            "show_date": True,
        },
    },
    "system": {
        "name": "System Monitor",
        "description": "Live CPU and RAM usage bars styled like modern glass cards",
        "icon": "system-run-symbolic",
        "size": "wide",
        "defaults": {
            "show_cpu": True,
            "show_ram": True,
            "show_battery": True,
            "interval": 2,
        },
    },
    "cpu_usage": {
        "name": "CPU Usage",
        "description": "Dedicated live CPU load percentage card with level bar",
        "icon": "system-run-symbolic",
        "size": "small",
        "defaults": {
            "interval": 2,
        },
    },
    "cpu_speed": {
        "name": "CPU Speed",
        "description": "Dedicated live CPU clock frequency card with speed bar",
        "icon": "power-profile-performance-symbolic",
        "size": "small",
        "defaults": {
            "unit": "GHz",
            "interval": 2,
        },
    },
    "gpu_usage": {
        "name": "GPU Usage",
        "description": "Dedicated live GPU load percentage card with level bar",
        "icon": "video-display-symbolic",
        "size": "small",
        "defaults": {
            "interval": 2,
        },
    },
    "gpu_speed": {
        "name": "GPU Speed",
        "description": "Dedicated live GPU clock frequency card with speed bar",
        "icon": "power-profile-performance-symbolic",
        "size": "small",
        "defaults": {
            "unit": "MHz",
            "interval": 2,
        },
    },
    "ram_usage": {
        "name": "RAM Usage",
        "description": "Dedicated live memory usage card with GiB readout and level bar",
        "icon": "drive-harddisk-symbolic",
        "size": "small",
        "defaults": {
            "interval": 2,
        },
    },
    "temps": {
        "name": "CPU & GPU Temps",
        "description": "Live CPU and GPU temperatures with thermal level bars",
        "icon": "weather-clear-symbolic",
        "size": "wide",
        "defaults": {
            "show_cpu": True,
            "show_gpu": True,
            "unit": "C",
            "warn_temp": 80,
            "interval": 2,
        },
    },
    "clocks": {
        "name": "CPU & GPU Speed",
        "description": "Live CPU and GPU clock frequencies and GPU load",
        "icon": "power-profile-performance-symbolic",
        "size": "wide",
        "defaults": {
            "show_cpu": True,
            "show_gpu": True,
            "unit": "GHz",
            "interval": 2,
        },
    },
    "disk": {
        "name": "Disk Usage",
        "description": "Live storage usage bars for your root or all mounted drives",
        "icon": "drive-harddisk-symbolic",
        "size": "wide",
        "defaults": {
            "path": "/",
            "show_all_mounts": False,
            "interval": 30,
        },
    },
    "module": {
        "name": "Bar Module Widget",
        "description": "Run any bar module (Workspaces, Audio, Network, Quick Settings, Tray, etc.) right on your wallpaper",
        "icon": "view-grid-symbolic",
        "size": "wide",
        "defaults": {
            "module_type": "workspaces",
            "module_config": {},
            "show_header": True,
            "orientation": "horizontal",
        },
    },
    "media": {
        "name": "Now Playing",
        "description": "MPRIS track title with clickable play, pause, and skip controls",
        "icon": "audio-x-generic-symbolic",
        "size": "wide",
        "defaults": {
            "interval": 2,
        },
    },
    "weather": {
        "name": "Weather",
        "description": "Current temperature and conditions from wttr.in",
        "icon": "weather-few-clouds-symbolic",
        "size": "small",
        "defaults": {
            "location": "",
            "units": "metric",
            "interval": 900,
        },
    },
    "shortcut": {
        "name": "App Shortcut",
        "description": "Big clickable widget that launches an app or command",
        "icon": "view-app-grid-symbolic",
        "size": "small",
        "defaults": {
            "icon": "utilities-terminal-symbolic",
            "subtitle": "Launch",
            "command": "kitty",
        },
    },
    "note": {
        "name": "Sticky Note",
        "description": "Pinned note, todo list, or reminder right on your wallpaper",
        "icon": "document-edit-symbolic",
        "size": "wide",
        "defaults": {
            "body": "Welcome to bar-gtk wallpaper widgets.\nEdit this note in Wallpaper Widgets.",
        },
    },
    "command": {
        "name": "Custom Script",
        "description": "Runs any shell command or JSON script and displays a live widget",
        "icon": "utilities-terminal-symbolic",
        "size": "small",
        "defaults": {
            "icon": "utilities-terminal-symbolic",
            "command": "uname -r",
            "interval": 30,
            "json_output": False,
            "on_click": "",
        },
    },
}


def make_default_tile(
    tile_id: str,
    tile_type: str = "clock",
    title: str | None = None,
    anchor: str = "top-left",
    offset_x: int = 24,
    offset_y: int = 64,
) -> dict:
    meta = TILE_CATALOG.get(tile_type, TILE_CATALOG["clock"])
    shape_key = "rectangle" if meta.get("size", "small") == "wide" else "square"
    _sname, w, h, rad = TILE_SHAPES.get(shape_key, ("Square", 180, 180, 22))
    return {
        "id": tile_id,
        "title": title or meta["name"],
        "type": tile_type,
        "shape": shape_key,
        "free_pos": True,
        "pos_x": 0.04,
        "pos_y": 0.12,
        "click_through": False,
        "enabled": True,
        "layer": "bottom",
        "monitor": "primary",
        "workspaces": "",
        "anchor": anchor,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "width": w,
        "height": h,
        "bg_color": "#1a1b26",
        "fg_color": "#eceff4",
        "opacity": 0.86,
        "border_radius": rad,
        "border_width": 1,
        "border_color": "#ffffff",
        "border_opacity": 0.10,
        "text_align": "auto",
        "show_title": True,
        "shadow": True,
        "sync_accent": True,
        "custom_accent": "#3584e4",
        "use_accent_bg": False,
        "config": copy.deepcopy(meta["defaults"]),
    }


def make_default_desktop_tiles() -> list[dict]:
    """Clean default wallpaper widget layout ready to drag on the virtual screen."""
    t_clock = make_default_tile("tile-clock", "clock", "Clock")
    t_clock["shape"], t_clock["width"], t_clock["height"], t_clock["border_radius"] = "rectangle", 320, 160, 20
    t_clock["pos_x"], t_clock["pos_y"] = 0.03, 0.12

    t_weather = make_default_tile("tile-weather", "weather", "Weather")
    t_weather["shape"], t_weather["width"], t_weather["height"], t_weather["border_radius"] = "square", 180, 180, 22
    t_weather["pos_x"], t_weather["pos_y"] = 0.03, 0.34

    t_term = make_default_tile("tile-terminal", "shortcut", "Terminal")
    t_term["shape"], t_term["width"], t_term["height"], t_term["border_radius"] = "circle", 180, 180, 999
    t_term["pos_x"], t_term["pos_y"] = 0.16, 0.34
    t_term["use_accent_bg"] = True

    t_sys = make_default_tile("tile-system", "system", "System")
    t_sys["shape"], t_sys["width"], t_sys["height"], t_sys["border_radius"] = "rectangle", 320, 160, 20
    t_sys["pos_x"], t_sys["pos_y"] = 0.03, 0.58

    return [t_clock, t_weather, t_term, t_sys]


def make_default_config() -> dict:
    return {
        "version": 1,
        "ui": {
            "theme": "default",
            "sidebar_expanded": ["Bars", "Bar Styling", "Widgets"],
            "selected_bar_id": "main",
        },
        "autostart": False,
        "custom_css": "",
        "custom_widgets": make_default_custom_widgets(),
        "tiles_visible": True,
        "desktop_tiles": make_default_desktop_tiles(),
        "bars": [make_default_bar("main", "Main Bar")],
    }


def atomic_write(path: str, content: str) -> None:
    """Write text atomically, resolving symlinks and cleaning up temp files on error."""
    target = os.path.realpath(path) if os.path.islink(path) else path
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise
