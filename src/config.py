"""Configuration loading, saving, preset helpers, and autostart management."""
import copy
import json
import logging
import os
import shutil
import sys

from constants import (
    AUTOSTART_PATH,
    BAR_COLOR_SCHEMES,
    CONFIG_PATH,
    CUSTOM_CSS_PATH,
    MODULE_CATALOG,
    STYLE_PRESETS,
    TILE_CATALOG,
    TILE_STYLE_PRESETS,
    atomic_write,
    make_default_bar,
    make_default_config,
    make_default_tile,
)

log = logging.getLogger(__name__)


def _merge_bar(raw: dict, idx: int) -> dict:
    base = make_default_bar(f"bar-{idx + 1}", f"Bar {idx + 1}")
    if not isinstance(raw, dict):
        return base
    for key, default_val in base.items():
        if key in ("modules_left", "modules_center", "modules_right"):
            val = raw.get(key)
            if isinstance(val, list):
                cleaned = []
                for item in val:
                    if isinstance(item, dict) and isinstance(item.get("type"), str):
                        entry = {
                            "id": str(item.get("id") or f"{item['type']}-{len(cleaned) + 1}"),
                            "type": item["type"],
                            "config": copy.deepcopy(item.get("config")) if isinstance(item.get("config"), dict) else {},
                        }
                        if item["type"] in MODULE_CATALOG:
                            for dk, dv in MODULE_CATALOG[item["type"]]["defaults"].items():
                                entry["config"].setdefault(dk, copy.deepcopy(dv))
                        cleaned.append(entry)
                base[key] = cleaned
        elif (
            key in ("opacity", "module_opacity", "border_opacity")
            and isinstance(raw.get(key), (int, float))
            and not isinstance(raw.get(key), bool)
        ):
            base[key] = max(0.0, min(1.0, float(raw[key])))
        elif key in raw and type(raw[key]) is type(default_val):
            base[key] = raw[key]
    if not str(base.get("id") or "").strip():
        base["id"] = f"bar-{idx + 1}"
    if base.get("edge") not in ("top", "bottom", "left", "right"):
        base["edge"] = "top"
    if base.get("layer") not in ("top", "bottom", "overlay", "background"):
        base["layer"] = "top"
    base["height"] = max(22, min(120, int(base.get("height", 36))))
    for mk in ("margin_top", "margin_bottom", "margin_left", "margin_right"):
        base[mk] = max(0, min(128, int(base.get(mk, 0))))
    base["border_radius"] = max(0, min(48, int(base.get("border_radius", 14))))
    base["module_radius"] = max(0, min(32, int(base.get("module_radius", 10))))
    base["border_width"] = max(0, min(8, int(base.get("border_width", 1))))
    base["font_size"] = max(9, min(32, int(base.get("font_size", 13))))
    base["font_weight"] = max(100, min(900, int(base.get("font_weight", 700))))
    base["icon_size"] = max(12, min(40, int(base.get("icon_size", 16))))
    base["module_spacing"] = max(0, min(32, int(base.get("module_spacing", 6))))
    base["padding_x"] = max(0, min(48, int(base.get("padding_x", 12))))
    base["auto_hide_delay"] = max(50, min(5000, int(base.get("auto_hide_delay", 600))))
    base["menu_width"] = max(160, min(480, int(base.get("menu_width", 220))))
    base["menu_padding"] = max(4, min(32, int(base.get("menu_padding", 14))))
    base["menu_radius"] = max(0, min(32, int(base.get("menu_radius", 16))))
    base["menu_font_size"] = max(10, min(24, int(base.get("menu_font_size", 13))))
    base["menu_item_padding"] = max(2, min(20, int(base.get("menu_item_padding", 8))))
    return base


def _merge_tile(raw: dict, idx: int) -> dict:
    ttype = raw.get("type") if isinstance(raw, dict) and raw.get("type") in TILE_CATALOG else "clock"
    base = make_default_tile(f"tile-{idx + 1}", ttype)
    if not isinstance(raw, dict):
        return base
    for key, default_val in base.items():
        if key == "type":
            continue
        if key == "config":
            if isinstance(raw.get("config"), dict):
                merged = copy.deepcopy(base["config"])
                merged.update(copy.deepcopy(raw["config"]))
                base["config"] = merged
        elif (
            key in ("opacity", "border_opacity", "pos_x", "pos_y")
            and isinstance(raw.get(key), (int, float))
            and not isinstance(raw.get(key), bool)
        ):
            base[key] = max(0.0, min(1.0, float(raw[key])))
        elif key in raw and type(raw[key]) is type(default_val):
            base[key] = raw[key]
    base["width"] = max(80, min(1200, int(base["width"])))
    base["height"] = max(64, min(900, int(base["height"])))
    base["border_radius"] = max(0, min(999, int(base.get("border_radius", 20))))
    base["border_width"] = max(0, min(8, int(base.get("border_width", 1))))
    base["offset_x"] = max(0, min(4000, int(base["offset_x"])))
    base["offset_y"] = max(0, min(4000, int(base["offset_y"])))
    if base.get("layer") not in ("background", "bottom", "top", "overlay"):
        base["layer"] = "bottom"
    if base.get("anchor") not in (
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
        "top",
        "bottom",
        "left",
        "right",
        "center",
    ):
        base["anchor"] = "top-left"
    if base.get("shape") not in ("square", "rectangle", "tall", "circle", "pill"):
        base["shape"] = "rectangle" if base["width"] > base["height"] * 1.25 else "square"
    if base["shape"] == "circle":
        base["height"] = base["width"]
    if base.get("text_align") not in ("auto", "left", "center", "right"):
        base["text_align"] = "auto"
    return base


def _merge_config_dict(loaded: dict) -> dict:
    cfg = make_default_config()
    if isinstance(loaded.get("ui"), dict):
        for k, v in cfg["ui"].items():
            if k in loaded["ui"] and type(loaded["ui"][k]) is type(v):
                cfg["ui"][k] = copy.deepcopy(loaded["ui"][k])

    if isinstance(loaded.get("autostart"), bool):
        cfg["autostart"] = loaded["autostart"]
    if isinstance(loaded.get("custom_css"), str):
        cfg["custom_css"] = loaded["custom_css"]

    if isinstance(loaded.get("custom_widgets"), list):
        widgets = []
        seen_wids: set[str] = set()
        for w in loaded["custom_widgets"]:
            if isinstance(w, dict) and w.get("id") and w.get("name"):
                try:
                    raw_int = w.get("interval", 5)
                    interval = max(0, int(raw_int)) if not isinstance(raw_int, bool) else 5
                except (TypeError, ValueError):
                    interval = 5
                wid = str(w["id"]).strip()
                if not wid:
                    continue
                if wid in seen_wids:
                    n = 2
                    while f"{wid}-{n}" in seen_wids:
                        n += 1
                    wid = f"{wid}-{n}"
                seen_wids.add(wid)
                widgets.append({
                    "id": wid,
                    "name": str(w["name"]),
                    "icon": str(w.get("icon", "utilities-terminal-symbolic")),
                    "command": str(w.get("command", "")),
                    "interval": interval,
                    "json_output": bool(w.get("json_output", False)),
                    "prefix": str(w.get("prefix", "")),
                    "suffix": str(w.get("suffix", "")),
                    "tooltip": str(w.get("tooltip", "")),
                    "on_click": str(w.get("on_click", "")),
                    "on_right_click": str(w.get("on_right_click", "")),
                    "on_scroll_up": str(w.get("on_scroll_up", "")),
                    "on_scroll_down": str(w.get("on_scroll_down", "")),
                    "css_class": str(w.get("css_class", "")),
                })
        cfg["custom_widgets"] = widgets

    if isinstance(loaded.get("tiles_visible"), bool):
        cfg["tiles_visible"] = loaded["tiles_visible"]
    elif isinstance(loaded.get("tile_board"), dict) and isinstance(loaded["tile_board"].get("visible"), bool):
        cfg["tiles_visible"] = loaded["tile_board"]["visible"]

    if isinstance(loaded.get("desktop_tiles"), list):
        tiles = [_merge_tile(t, i) for i, t in enumerate(loaded["desktop_tiles"]) if isinstance(t, dict)]
        seen_tids: set[str] = set()
        for i, t in enumerate(tiles):
            tid = str(t.get("id") or f"tile-{i + 1}").strip() or f"tile-{i + 1}"
            if tid in seen_tids:
                n = 2
                while f"{tid}-{n}" in seen_tids:
                    n += 1
                tid = f"{tid}-{n}"
            t["id"] = tid
            seen_tids.add(tid)
        cfg["desktop_tiles"] = tiles

    if isinstance(loaded.get("bars"), list):
        bars = [_merge_bar(b, i) for i, b in enumerate(loaded["bars"])]
        seen_bids: set[str] = set()
        for i, b in enumerate(bars):
            bid = str(b.get("id") or f"bar-{i + 1}").strip() or f"bar-{i + 1}"
            if bid in seen_bids:
                n = 2
                while f"{bid}-{n}" in seen_bids:
                    n += 1
                bid = f"{bid}-{n}"
            b["id"] = bid
            seen_bids.add(bid)
        cfg["bars"] = bars

    bar_ids = [b["id"] for b in cfg["bars"]]
    if not bar_ids:
        cfg["ui"]["selected_bar_id"] = ""
    elif cfg["ui"].get("selected_bar_id") not in bar_ids:
        cfg["ui"]["selected_bar_id"] = bar_ids[0]
    return cfg


def load_custom_css_file(css_path: str = CUSTOM_CSS_PATH) -> str | None:
    """Read standalone custom.css if it exists on disk."""
    if not os.path.isfile(css_path):
        return None
    try:
        with open(css_path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as e:
        log.warning("Failed to read custom CSS from %s: %s", css_path, e)
        return None


def load_config(path: str = CONFIG_PATH) -> dict:
    cfg = make_default_config()
    had_external_css = False
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                had_external_css = bool(loaded.get("custom_css_file", False))
                cfg = _merge_config_dict(loaded)
        except Exception as e:
            log.warning("Failed to load config from %s: %s", path, e)
            if os.path.abspath(path) == os.path.abspath(CONFIG_PATH):
                try:
                    shutil.copy2(path, f"{path}.bak")
                except OSError:
                    pass
    if os.path.abspath(path) == os.path.abspath(CONFIG_PATH):
        ext_css = load_custom_css_file(CUSTOM_CSS_PATH)
        if ext_css is not None:
            cfg["custom_css"] = ext_css
            cfg["custom_css_file"] = True
        elif had_external_css:
            cfg["custom_css"] = ""
            cfg["custom_css_file"] = True
    return cfg


def import_config_from_file(path: str) -> dict | None:
    """Strictly parse and validate a full bar-gtk config JSON file for import."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, ValueError, TypeError) as e:
        log.warning("Failed to import config from %s: %s", path, e)
        return None
    if not isinstance(loaded, dict):
        return None
    if loaded.get("format") in ("bar-gtk-bar", "bar-gtk-widget"):
        return None
    bars = loaded.get("bars")
    if not isinstance(bars, list) or not all(isinstance(b, dict) for b in bars):
        return None
    if not bars and not isinstance(loaded.get("desktop_tiles"), list):
        return None
    return _merge_config_dict(loaded)


def save_config(cfg: dict, path: str = CONFIG_PATH, write_custom_css: bool = False) -> None:
    is_live_cfg = os.path.abspath(path) == os.path.abspath(CONFIG_PATH)
    if is_live_cfg:
        if write_custom_css:
            atomic_write(CUSTOM_CSS_PATH, str(cfg.get("custom_css") or ""))
            cfg["custom_css_file"] = True
        else:
            ext_css = load_custom_css_file(CUSTOM_CSS_PATH)
            if ext_css is not None:
                cfg["custom_css"] = ext_css
                cfg["custom_css_file"] = True
            elif cfg.get("custom_css_file"):
                cfg["custom_css"] = ""
            elif str(cfg.get("custom_css") or ""):
                atomic_write(CUSTOM_CSS_PATH, str(cfg.get("custom_css") or ""))
                cfg["custom_css_file"] = True
        atomic_write(path, json.dumps(cfg, indent=2) + "\n")
    else:
        payload = copy.deepcopy(cfg)
        payload.pop("custom_css_file", None)
        atomic_write(path, json.dumps(payload, indent=2) + "\n")


def apply_preset_to_bar(bar: dict, preset_key: str) -> bool:
    preset = STYLE_PRESETS.get(preset_key)
    if not preset:
        return False
    for k, v in preset["values"].items():
        bar[k] = v
    return True


def apply_color_scheme_to_bar(bar: dict, scheme_key: str) -> bool:
    scheme = BAR_COLOR_SCHEMES.get(scheme_key)
    if not scheme:
        return False
    for k, v in scheme["values"].items():
        bar[k] = v
    return True


def export_bar_to_file(bar: dict, path: str) -> None:
    payload = {
        "format": "bar-gtk-bar",
        "version": 1,
        "bar": copy.deepcopy(bar),
    }
    atomic_write(path, json.dumps(payload, indent=2) + "\n")


def import_bar_from_file(path: str, existing_ids: set[str] | None = None) -> dict | None:
    import uuid
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        log.warning("Failed to import bar from %s: %s", path, e)
        return None
    if not isinstance(raw, dict):
        return None
    if raw.get("format") == "bar-gtk-bar" and isinstance(raw.get("bar"), dict):
        bar_raw = raw["bar"]
    elif isinstance(raw.get("bars"), list) and raw["bars"] and isinstance(raw["bars"][0], dict):
        bar_raw = raw["bars"][0]
    elif "modules_left" in raw or "edge" in raw:
        bar_raw = raw
    else:
        return None
    bar = _merge_bar(bar_raw, 0)
    used = existing_ids or set()
    if not bar.get("id") or bar["id"] in used:
        bar["id"] = f"bar-{uuid.uuid4().hex[:8]}"
    return bar


def export_custom_widget_to_file(widget: dict, path: str) -> None:
    payload = {
        "format": "bar-gtk-widget",
        "version": 1,
        "widget": copy.deepcopy(widget),
    }
    atomic_write(path, json.dumps(payload, indent=2) + "\n")


def import_custom_widget_from_file(path: str, existing_ids: set[str] | None = None) -> dict | None:
    import uuid
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        log.warning("Failed to import custom widget from %s: %s", path, e)
        return None
    if not isinstance(raw, dict):
        return None
    if raw.get("format") == "bar-gtk-widget" and isinstance(raw.get("widget"), dict):
        w = raw["widget"]
    elif raw.get("name") and ("command" in raw or "on_click" in raw):
        w = raw
    else:
        return None
    name = str(w.get("name") or "").strip()
    if not name:
        return None
    try:
        raw_int = w.get("interval", 5)
        interval = max(0, int(raw_int)) if not isinstance(raw_int, bool) else 5
    except (TypeError, ValueError):
        interval = 5
    used = existing_ids or set()
    wid = str(w.get("id") or "").strip()
    if not wid or wid in used:
        wid = f"custom-{uuid.uuid4().hex[:8]}"
    return {
        "id": wid,
        "name": name,
        "icon": str(w.get("icon", "utilities-terminal-symbolic")),
        "command": str(w.get("command", "")),
        "interval": interval,
        "json_output": bool(w.get("json_output", False)),
        "prefix": str(w.get("prefix", "")),
        "suffix": str(w.get("suffix", "")),
        "tooltip": str(w.get("tooltip", "")),
        "on_click": str(w.get("on_click", "")),
        "on_right_click": str(w.get("on_right_click", "")),
        "on_scroll_up": str(w.get("on_scroll_up", "")),
        "on_scroll_down": str(w.get("on_scroll_down", "")),
        "css_class": str(w.get("css_class", "")),
    }


def apply_tile_style_preset(tiles: list[dict], preset_key: str) -> bool:
    """Apply a one click visual style preset to all desktop tiles."""
    preset = TILE_STYLE_PRESETS.get(preset_key)
    if not preset or not tiles:
        return False
    vals = preset["values"]
    for t in tiles:
        for k, v in vals.items():
            t[k] = copy.deepcopy(v)
    return True


def get_bar_by_id(cfg: dict, bar_id: str | None) -> dict | None:
    bars = cfg.get("bars") or []
    for b in bars:
        if b.get("id") == bar_id:
            return b
    if not bars:
        return None
    return bars[0]


def get_custom_widget_by_id(cfg: dict, widget_id: str) -> dict | None:
    for w in cfg.get("custom_widgets") or []:
        if w.get("id") == widget_id:
            return w
    return None


def get_exec_command_for_daemon(prefer_installed: bool = False) -> list[str]:
    """Resolve the best command to launch the live bar daemon."""
    if prefer_installed:
        installed = shutil.which("bar-gtk")
        if installed:
            return [installed, "--bar"]
    app_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    if os.path.isfile(app_py):
        return [sys.executable, app_py, "--bar"]
    installed = shutil.which("bar-gtk")
    if installed:
        return [installed, "--bar"]
    return [sys.executable, app_py, "--bar"]


def is_autostart_enabled() -> bool:
    return os.path.isfile(AUTOSTART_PATH)


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    try:
        if not enabled:
            if os.path.isfile(AUTOSTART_PATH):
                os.unlink(AUTOSTART_PATH)
            return True, ""
        def _quote_desktop_arg(arg: str) -> str:
            escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("%", "%%")
            if any(c in arg for c in (' ', '\t', '"', "'", '\\', '$', '`', ';', '&', '|', '(', ')')):
                return f'"{escaped}"'
            return escaped

        parts = [_quote_desktop_arg(a) for a in get_exec_command_for_daemon(prefer_installed=True)]
        cmd = " ".join(parts)
        desktop = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=bar-gtk\n"
            "Comment=GTK4 Wayland status bar daemon\n"
            f"Exec={cmd}\n"
            "Icon=com.marley.bar-gtk\n"
            "Terminal=false\n"
            "Categories=Utility;System;\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        atomic_write(AUTOSTART_PATH, desktop)
        return True, ""
    except OSError as e:
        return False, str(e)
