"""Wayland window manager detection, workspace queries, and live event listeners."""
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)


def _is_unix_socket_live(path: str) -> bool:
    """Return True if a Unix domain socket exists and accepts a connection."""
    if not os.path.exists(path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            s.connect(path)
        return True
    except OSError:
        return False


_WM_ENV_CACHE_KEY: tuple[str, ...] | None = None
_NON_SOCKET_WM_TOKENS = (
    "river",
    "qtile",
    "wayfire",
    "labwc",
    "mangowc",
    "mango",
    "dwl",
    "gnome",
    "kde",
    "plasma",
    "cosmic",
)


def _wm_env_key() -> tuple[str, ...]:
    return (
        os.environ.get("XDG_RUNTIME_DIR", ""),
        os.environ.get("XDG_CURRENT_DESKTOP", ""),
        os.environ.get("DESKTOP_SESSION", ""),
        os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""),
        os.environ.get("SWAYSOCK", ""),
        os.environ.get("NIRI_SOCKET", ""),
        os.environ.get("WAYFIRE_CONFIG_FILE", ""),
        os.environ.get("LABWC_PID", ""),
    )


def _ensure_wm_env() -> None:
    """Auto discover live Wayland WM IPC sockets if launched from a minimal environment."""
    global _WM_ENV_CACHE_KEY
    key = _wm_env_key()
    if _WM_ENV_CACHE_KEY == key:
        return

    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not os.path.isdir(runtime):
        _WM_ENV_CACHE_KEY = key
        return
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        bus = os.path.join(runtime, "bus")
        if os.path.exists(bus):
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    # If the session already identifies its Wayland WM, do not scan for other live sockets
    if any(
        os.environ.get(v)
        for v in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "NIRI_SOCKET", "WAYFIRE_CONFIG_FILE", "LABWC_PID")
    ):
        _WM_ENV_CACHE_KEY = _wm_env_key()
        return

    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "").lower()
    if any(tok in desktop for tok in _NON_SOCKET_WM_TOKENS):
        _WM_ENV_CACHE_KEY = _wm_env_key()
        return

    want_hypr = (not desktop) or ("hyprland" in desktop)
    want_sway = (not desktop) or ("sway" in desktop)
    want_niri = (not desktop) or ("niri" in desktop)

    if want_hypr and not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        hypr_dir = os.path.join(runtime, "hypr")
        if os.path.isdir(hypr_dir):
            try:
                entries: list[tuple[float, str]] = []
                for entry in os.listdir(hypr_dir):
                    full = os.path.join(hypr_dir, entry)
                    try:
                        mtime = os.stat(full).st_mtime
                    except OSError:
                        mtime = 0.0
                    entries.append((mtime, entry))
                entries.sort(key=lambda item: item[0], reverse=True)
                for _mtime, entry in entries:
                    sock_path = os.path.join(hypr_dir, entry, ".socket.sock")
                    if _is_unix_socket_live(sock_path):
                        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = entry
                        break
            except OSError:
                pass
    if want_sway and not os.environ.get("SWAYSOCK"):
        try:
            for name in os.listdir(runtime):
                if name.startswith("sway-ipc.") and name.endswith(".sock"):
                    sock_path = os.path.join(runtime, name)
                    if _is_unix_socket_live(sock_path):
                        os.environ["SWAYSOCK"] = sock_path
                        break
        except OSError:
            pass
    if want_niri and not os.environ.get("NIRI_SOCKET"):
        try:
            for name in os.listdir(runtime):
                if name.startswith("niri.") and name.endswith(".sock"):
                    sock_path = os.path.join(runtime, name)
                    if _is_unix_socket_live(sock_path):
                        os.environ["NIRI_SOCKET"] = sock_path
                        break
        except OSError:
            pass

    _WM_ENV_CACHE_KEY = _wm_env_key()


def detect_wm() -> str:
    """Return canonical lowercase WM identifier for the current Wayland session."""
    _ensure_wm_env()
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if os.environ.get("SWAYSOCK"):
        return "sway"
    if os.environ.get("NIRI_SOCKET"):
        return "niri"
    if os.environ.get("WAYFIRE_CONFIG_FILE"):
        return "wayfire"
    if os.environ.get("LABWC_PID"):
        return "labwc"
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "").lower()
    for token, canonical in (
        ("hyprland", "hyprland"),
        ("swayfx", "sway"),
        ("sway", "sway"),
        ("niri", "niri"),
        ("river", "river"),
        ("wayfire", "wayfire"),
        ("labwc", "labwc"),
        ("mangowc", "mangowc"),
        ("mango", "mangowc"),
        ("dwl", "dwl"),
        ("qtile", "qtile"),
        ("cosmic", "cosmic"),
        ("gnome", "gnome"),
        ("kde", "kde"),
        ("plasma", "kde"),
    ):
        if token in desktop:
            return canonical
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "unknown"


def get_wm_display_name(wm_id: str | None = None) -> str:
    wm = wm_id or detect_wm()
    names = {
        "hyprland": "Hyprland",
        "sway": "Sway",
        "niri": "Niri",
        "river": "River",
        "wayfire": "Wayfire",
        "labwc": "Labwc",
        "mangowc": "MangoWC",
        "dwl": "dwl",
        "qtile": "Qtile Wayland",
        "cosmic": "COSMIC",
        "gnome": "GNOME",
        "kde": "KDE Plasma",
        "wayland": "Wayland",
        "unknown": "Unknown",
    }
    return names.get(wm, wm.capitalize())


def _clean_child_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("BAR_GTK_PRELOADED", None)
    preload = env.get("LD_PRELOAD", "")
    if preload:
        parts = [p for p in preload.split(":") if p and "libgtk4-layer-shell" not in p]
        if parts:
            env["LD_PRELOAD"] = ":".join(parts)
        else:
            env.pop("LD_PRELOAD", None)
    return env


def _run_text(cmd: list[str], timeout: float = 1.5) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_clean_child_env())
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def _run_json(cmd: list[str], timeout: float = 1.5):
    out = _run_text(cmd, timeout=timeout)
    if not out:
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def _run_fire_and_reap(cmd: list[str], timeout: float = 2.5) -> None:
    """Run a short WM control command in a background thread and reap it cleanly."""
    def worker():
        try:
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, env=_clean_child_env())
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()


def list_monitors(wm_id: str | None = None) -> list[dict]:
    """Return list of monitors with name, width, height, and focused flag."""
    wm = wm_id or detect_wm()
    monitors: list[dict] = []

    if wm == "hyprland" and shutil.which("hyprctl"):
        data = _run_json(["hyprctl", "monitors", "-j"])
        if isinstance(data, list):
            for idx, m in enumerate(data):
                if m.get("disabled"):
                    continue
                monitors.append({
                    "name": str(m.get("name", f"Monitor-{idx + 1}")),
                    "description": str(m.get("description", "")),
                    "width": int(m.get("width", 0)),
                    "height": int(m.get("height", 0)),
                    "focused": bool(m.get("focused", idx == 0)),
                })
            return monitors

    if wm == "sway" and shutil.which("swaymsg"):
        data = _run_json(["swaymsg", "-t", "get_outputs", "-r"])
        if isinstance(data, list):
            for idx, m in enumerate(data):
                if not m.get("active", True):
                    continue
                mode = m.get("current_mode") or {}
                monitors.append({
                    "name": str(m.get("name", f"Output-{idx + 1}")),
                    "description": str(m.get("model", "")),
                    "width": int(mode.get("width", 0)),
                    "height": int(mode.get("height", 0)),
                    "focused": bool(m.get("focused", idx == 0)),
                })
            return monitors

    if wm == "niri" and shutil.which("niri"):
        data = _run_json(["niri", "msg", "--json", "outputs"])
        if isinstance(data, dict):
            for name, m in data.items():
                logical = m.get("logical")
                if not isinstance(logical, dict):
                    continue
                monitors.append({
                    "name": str(name),
                    "description": str(m.get("model", "")),
                    "width": int(logical.get("width", 0)),
                    "height": int(logical.get("height", 0)),
                    "focused": False,
                })
            return monitors

    if shutil.which("wlr-randr"):
        data = _run_json(["wlr-randr", "--json"])
        if isinstance(data, list):
            for idx, m in enumerate(data):
                if not m.get("enabled", True):
                    continue
                cur = next((md for md in (m.get("modes") or []) if md.get("current")), {})
                monitors.append({
                    "name": str(m.get("name", f"Output-{idx + 1}")),
                    "description": str(m.get("description", "")),
                    "width": int(cur.get("width", 0)),
                    "height": int(cur.get("height", 0)),
                    "focused": idx == 0,
                })
            return monitors

    return monitors


def get_workspaces(wm_id: str | None = None, monitor_name: str | None = None) -> list[dict]:
    """Return sorted workspaces: [{id, name, active, urgent, occupied, monitor}]."""
    wm = wm_id or detect_wm()

    if wm == "hyprland" and shutil.which("hyprctl"):
        raw_ws = _run_json(["hyprctl", "workspaces", "-j"])
        ws_list = raw_ws if isinstance(raw_ws, list) else []
        raw_mons = _run_json(["hyprctl", "monitors", "-j"])
        mons = raw_mons if isinstance(raw_mons, list) else []
        mon_active: dict[str, int] = {}
        focused_ws_id = None
        for m in mons:
            if not isinstance(m, dict):
                continue
            aw = m.get("activeWorkspace") or {}
            if isinstance(aw, dict) and aw.get("id") is not None:
                wid = int(aw["id"])
                if m.get("name"):
                    mon_active[str(m["name"])] = wid
                if m.get("focused"):
                    focused_ws_id = wid

        items = []
        for ws in ws_list:
            if not isinstance(ws, dict):
                continue
            ws_id = int(ws.get("id", 0))
            ws_name = str(ws.get("name", ws_id))
            if ws_id == 0 or ws_name.lower().startswith("special:"):
                continue
            ws_mon = str(ws.get("monitor", ""))
            if monitor_name and ws_mon and ws_mon != monitor_name:
                continue
            if monitor_name and monitor_name in mon_active:
                is_active = ws_id == mon_active[monitor_name]
            elif not monitor_name:
                is_active = ws_id == mon_active.get(ws_mon, focused_ws_id)
            else:
                is_active = ws_id == focused_ws_id
            items.append({
                "id": ws_id,
                "name": ws_name,
                "active": bool(is_active),
                "urgent": False,
                "occupied": int(ws.get("windows", 0)) > 0,
                "monitor": ws_mon,
            })
        items.sort(key=lambda x: (0, x["id"], "") if x["id"] > 0 else (1, 0, x["name"].lower()))
        return items

    if wm == "sway" and shutil.which("swaymsg"):
        raw_ws = _run_json(["swaymsg", "-t", "get_workspaces", "-r"])
        ws_list = raw_ws if isinstance(raw_ws, list) else []
        items = []
        for ws in ws_list:
            if not isinstance(ws, dict):
                continue
            ws_mon = str(ws.get("output", ""))
            if monitor_name and ws_mon and ws_mon != monitor_name:
                continue
            items.append({
                "id": int(ws.get("num", 0)),
                "name": str(ws.get("name", "")),
                "active": bool(ws.get("focused", False) or ws.get("visible", False)),
                "urgent": bool(ws.get("urgent", False)),
                "occupied": True,
                "monitor": ws_mon,
            })
        items.sort(key=lambda x: (x["id"], x["name"]))
        return items

    if wm == "niri" and shutil.which("niri"):
        raw_ws = _run_json(["niri", "msg", "--json", "workspaces"])
        ws_list = raw_ws if isinstance(raw_ws, list) else []
        items = []
        for ws in ws_list:
            if not isinstance(ws, dict):
                continue
            ws_mon = str(ws.get("output", ""))
            if monitor_name and ws_mon and ws_mon != monitor_name:
                continue
            idx = int(ws.get("idx", ws.get("id", 0)))
            items.append({
                "id": idx,
                "name": str(ws.get("name") or idx),
                "active": bool(ws.get("is_active", False) or ws.get("is_focused", False)),
                "urgent": bool(ws.get("is_urgent", False)),
                "occupied": ws.get("active_window_id") is not None,
                "monitor": ws_mon,
            })
        items.sort(key=lambda x: x["id"])
        return items

    if wm == "qtile" and shutil.which("qtile"):
        data = _run_json(["qtile", "cmd-obj", "-o", "cmd", "-f", "groups"])
        if isinstance(data, dict):
            items = []
            for idx, (gname, info) in enumerate(data.items(), start=1):
                if not isinstance(info, dict):
                    continue
                items.append({
                    "id": idx,
                    "name": str(gname),
                    "active": info.get("screen") is not None,
                    "urgent": False,
                    "occupied": bool(info.get("windows")),
                    "monitor": "",
                })
            return items

    if wm == "river" and shutil.which("riverctl"):
        # River uses 1..9 bitmask tags; expose clickable tags 1..9
        return [
            {
                "id": i,
                "name": str(i),
                "active": i == 1,
                "urgent": False,
                "occupied": False,
                "monitor": monitor_name or "",
            }
            for i in range(1, 10)
        ]

    if wm == "mangowc" and shutil.which("mmsg"):
        out = _run_text(["mmsg", "-g", "-t"])
        items = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1] == "tag":
                if monitor_name and parts[0] != monitor_name:
                    continue
                try:
                    tid = int(parts[2])
                    state = int(parts[3])
                except ValueError:
                    continue
                occupied = state > 0
                if len(parts) >= 5:
                    try:
                        occupied = int(parts[4]) > 0
                    except ValueError:
                        pass
                items.append({
                    "id": tid,
                    "name": str(tid),
                    "active": state == 1,
                    "urgent": state == 2,
                    "occupied": occupied,
                    "monitor": parts[0],
                })
        if items:
            items.sort(key=lambda x: x["id"])
            return items

    return []


_HYPR_LUA_MODE: bool | None = None


def _lua_str(val: str) -> str:
    s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return f'"{s}"'


def _is_hyprland_lua() -> bool:
    """Return True on Hyprland 0.56+ Lua mode (where `hyprctl eval` is supported)."""
    global _HYPR_LUA_MODE
    if _HYPR_LUA_MODE is not None:
        return _HYPR_LUA_MODE
    if not shutil.which("hyprctl"):
        return False
    try:
        res = subprocess.run(
            ["hyprctl", "eval", "return 1"],
            capture_output=True,
            text=True,
            timeout=1.5,
            env=_clean_child_env(),
        )
    except Exception:
        return False
    out = (res.stdout or "").strip().lower()
    err = (res.stderr or "").strip().lower()
    if res.returncode == 0 and out == "ok":
        _HYPR_LUA_MODE = True
        return True
    combined = f"{out} {err}".strip()
    # Cache False when Hyprland responded and rejected `eval` (legacy mode);
    # leave uncached only if the socket had no response yet.
    if combined or res.returncode == 0:
        _HYPR_LUA_MODE = False
    return False


def switch_workspace(ws_id: int | str, ws_name: str = "", wm_id: str | None = None) -> None:
    wm = wm_id or detect_wm()
    if wm == "hyprland" and shutil.which("hyprctl"):
        ws_tok = str(ws_id)
        is_pos_int = ws_tok.isdigit() and int(ws_tok) > 0
        if _is_hyprland_lua():
            ws_arg = ws_tok if is_pos_int else _lua_str(f"name:{ws_name or ws_tok}")
            _run_fire_and_reap(["hyprctl", "eval", f"hl.dispatch(hl.dsp.focus({{ workspace = {ws_arg} }}))"])
        else:
            target = ws_tok if is_pos_int else f"name:{ws_name or ws_tok}"
            _run_fire_and_reap(["hyprctl", "dispatch", "workspace", target])
    elif wm == "sway" and shutil.which("swaymsg"):
        if ws_name:
            name_str = str(ws_name)
            if any(c in name_str for c in (';', ',', ' ', '\t', '"', '\\')):
                escaped = name_str.replace('\\', '\\\\').replace('"', '\\"')
                name_arg = f'"{escaped}"'
            else:
                name_arg = name_str
            _run_fire_and_reap(["swaymsg", "--", "workspace", name_arg])
        else:
            _run_fire_and_reap(["swaymsg", "--", "workspace", "number", str(ws_id)])
    elif wm == "niri" and shutil.which("niri"):
        target = ws_name if (ws_name and not ws_name.isdigit()) else str(ws_id)
        _run_fire_and_reap(["niri", "msg", "action", "focus-workspace", target])
    elif wm == "river" and shutil.which("riverctl"):
        try:
            tag = max(1, min(32, int(ws_id)))
            _run_fire_and_reap(["riverctl", "set-focused-tags", str(1 << (tag - 1))])
        except ValueError:
            pass
    elif wm == "qtile" and shutil.which("qtile"):
        target = ws_name or str(ws_id)
        _run_fire_and_reap(["qtile", "cmd-obj", "-o", "group", target, "-f", "toscreen"])
    elif wm == "mangowc" and shutil.which("mmsg"):
        _run_fire_and_reap(["mmsg", "-t", str(ws_id)])


def cycle_workspace(direction: int, wm_id: str | None = None) -> None:
    """Switch to next (direction > 0) or previous (direction < 0) workspace."""
    wm = wm_id or detect_wm()
    if wm == "hyprland" and shutil.which("hyprctl"):
        arg = "e+1" if direction > 0 else "e-1"
        if _is_hyprland_lua():
            _run_fire_and_reap(["hyprctl", "eval", f"hl.dispatch(hl.dsp.focus({{ workspace = {_lua_str(arg)} }}))"])
        else:
            _run_fire_and_reap(["hyprctl", "dispatch", "workspace", arg])
    elif wm == "sway" and shutil.which("swaymsg"):
        arg = "next" if direction > 0 else "prev"
        _run_fire_and_reap(["swaymsg", "workspace", arg])
    elif wm == "niri" and shutil.which("niri"):
        arg = "focus-workspace-down" if direction > 0 else "focus-workspace-up"
        _run_fire_and_reap(["niri", "msg", "action", arg])
    elif wm == "qtile" and shutil.which("qtile"):
        fn = "next_group" if direction > 0 else "prev_group"
        _run_fire_and_reap(["qtile", "cmd-obj", "-o", "screen", "-f", fn])


def get_active_window(wm_id: str | None = None) -> tuple[str, str]:
    """Return (title, app_class) of the currently focused window."""
    wm = wm_id or detect_wm()

    if wm == "hyprland" and shutil.which("hyprctl"):
        data = _run_json(["hyprctl", "activewindow", "-j"])
        if isinstance(data, dict):
            return str(data.get("title") or ""), str(data.get("class") or "")

    if wm == "sway" and shutil.which("swaymsg"):
        tree = _run_json(["swaymsg", "-t", "get_tree", "-r"])
        if isinstance(tree, dict):
            found = _find_sway_focused(tree)
            if found:
                return found

    if wm == "niri" and shutil.which("niri"):
        data = _run_json(["niri", "msg", "--json", "focused-window"])
        if isinstance(data, dict):
            return str(data.get("title") or ""), str(data.get("app_id") or "")

    if wm == "qtile" and shutil.which("qtile"):
        data = _run_json(["qtile", "cmd-obj", "-o", "window", "-f", "info"])
        if isinstance(data, dict):
            cls_list = data.get("wm_class") or []
            cls = str(cls_list[0]) if isinstance(cls_list, list) and cls_list else ""
            return str(data.get("name") or ""), cls

    if wm == "mangowc" and shutil.which("mmsg"):
        out = _run_text(["mmsg", "-g", "-c"])
        if out:
            title, app_id = "", ""
            for line in out.splitlines():
                parts = line.split(None, 2)
                if len(parts) >= 3:
                    kind = parts[1].lower()
                    if kind == "title" and not title:
                        title = parts[2].strip()
                    elif kind in ("appid", "app_id") and not app_id:
                        app_id = parts[2].strip()
            if title or app_id:
                return title, app_id

    # Universal wlroots fallback via lswt (River, Labwc, Wayfire, dwl, MangoWC)
    if shutil.which("lswt"):
        out = _run_text(["lswt", "-j"])
        if out:
            try:
                data = json.loads(out)
                toplevels = data.get("toplevels") if isinstance(data, dict) else data
                if isinstance(toplevels, list):
                    for t in toplevels:
                        if isinstance(t, dict) and t.get("activated"):
                            return str(t.get("title") or ""), str(t.get("app-id") or t.get("app_id") or "")
            except Exception:
                pass

    return "", ""


def _find_sway_focused(node: dict) -> tuple[str, str] | None:
    if node.get("focused") and node.get("type") in ("con", "floating_con"):
        title = str(node.get("name") or "")
        app_id = str(node.get("app_id") or (node.get("window_properties") or {}).get("class") or "")
        return title, app_id
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key) or []:
            res = _find_sway_focused(child)
            if res:
                return res
    return None


def detect_default_launcher() -> str:
    """Pick the first installed Wayland application launcher."""
    candidates = [
        ("launcher-gtk", "launcher-gtk --toggle"),
        ("hyprlauncher", "hyprlauncher"),
        ("wofi", "wofi --show drun"),
        ("fuzzel", "fuzzel"),
        ("rofi", "rofi -show drun"),
        ("walker", "walker"),
        ("vicinae", "vicinae toggle"),
        ("tofi-drun", "tofi-drun --drun-launch=true"),
        ("anyrun", "anyrun"),
        ("nwg-drawer", "nwg-drawer"),
        ("sherlock", "sherlock"),
        ("bemenu-run", "bemenu-run"),
    ]
    for binary, cmd in candidates:
        if shutil.which(binary):
            return cmd
    return ""


def detect_color_scheme() -> str:
    """Read GNOME/XDG color scheme preference for GTK4/Libadwaita windows."""
    if shutil.which("gsettings"):
        out = _run_text(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], timeout=1.0)
        if out:
            return out.strip().strip("'\"")
    return ""


def detect_default_locker() -> str:
    for binary in ("hyprlock", "swaylock", "gtklock", "waylock"):
        if shutil.which(binary):
            return binary
    if shutil.which("loginctl"):
        return "loginctl lock-session"
    return ""


def get_missing_module_dep(mtype: str, wm_id: str | None = None) -> str | None:
    """Return a short user facing hint if an optional backend CLI for a bar module is missing."""
    if mtype == "audio" and not (shutil.which("pactl") or shutil.which("wpctl")):
        return "Needs pactl or wpctl"
    if mtype == "bluetooth" and not shutil.which("bluetoothctl"):
        return "Needs bluetoothctl"
    if mtype == "media" and not shutil.which("playerctl"):
        return "Needs playerctl"
    if mtype == "notifications" and not any(shutil.which(t) for t in ("swaync-client", "makoctl", "dunstctl", "fnottctl")):
        return "Needs swaync, mako, dunst, or fnott"
    if mtype == "backlight" and not (shutil.which("brightnessctl") or shutil.which("light")):
        return "Scroll needs brightnessctl or light"
    if mtype == "taskbar":
        cur_wm = wm_id or detect_wm()
        if cur_wm not in ("hyprland", "sway", "niri", "qtile"):
            if not shutil.which("lswt") and not shutil.which("wlrctl"):
                return "Needs lswt + wlrctl"
    return None


def run_logout(wm_id: str | None = None) -> None:
    wm = wm_id or detect_wm()
    if wm == "hyprland" and shutil.which("hyprctl"):
        if _is_hyprland_lua():
            _run_fire_and_reap(["hyprctl", "eval", "hl.dispatch(hl.dsp.exit())"])
        else:
            _run_fire_and_reap(["hyprctl", "dispatch", "exit"])
        return
    if wm == "sway" and shutil.which("swaymsg"):
        _run_fire_and_reap(["swaymsg", "exit"])
        return
    if wm == "niri" and shutil.which("niri"):
        _run_fire_and_reap(["niri", "msg", "action", "quit", "--skip-confirmation"])
        return
    if wm == "river" and shutil.which("riverctl"):
        _run_fire_and_reap(["riverctl", "exit"])
        return
    if wm == "labwc" and shutil.which("labwc"):
        _run_fire_and_reap(["labwc", "--exit"])
        return
    if wm == "qtile" and shutil.which("qtile"):
        _run_fire_and_reap(["qtile", "cmd-obj", "-o", "cmd", "-f", "shutdown"])
        return
    if wm == "mangowc" and shutil.which("mmsg"):
        _run_fire_and_reap(["mmsg", "-q"])
        return
    if shutil.which("loginctl"):
        sid = os.environ.get("XDG_SESSION_ID")
        if sid:
            _run_fire_and_reap(["loginctl", "terminate-session", sid])
        else:
            user = os.environ.get("USER") or ""
            if not user:
                try:
                    import pwd
                    user = pwd.getpwuid(os.getuid()).pw_name
                except Exception:
                    user = ""
            if user:
                _run_fire_and_reap(["loginctl", "terminate-user", user])


class WmEventMonitor:
    """Streams live workspace and active window events from the Wayland WM."""

    def __init__(self, on_workspace_event, on_window_event):
        self._wm = detect_wm()
        self._on_ws = on_workspace_event
        self._on_win = on_window_event
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass

    def _run(self) -> None:
        if self._wm == "hyprland":
            self._listen_hyprland()
        elif self._wm == "sway":
            self._listen_sway()
        elif self._wm == "niri":
            self._listen_niri()
        else:
            self._poll_fallback()

    def _listen_hyprland(self) -> None:
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        candidates = [
            os.path.join(runtime, "hypr", sig or "", ".socket2.sock"),
            f"/tmp/hypr/{sig}/.socket2.sock",
        ]
        sock_path = next((p for p in candidates if sig and os.path.exists(p)), None)
        if not sock_path:
            self._poll_fallback()
            return

        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(1.0)
                    s.connect(sock_path)
                    buf = ""
                    while not self._stop.is_set():
                        try:
                            chunk = s.recv(4096)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buf += chunk.decode("utf-8", errors="replace")
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            ev = line.split(">>", 1)[0]
                            try:
                                if ev in (
                                    "workspace",
                                    "workspacev2",
                                    "createworkspace",
                                    "createworkspacev2",
                                    "destroyworkspace",
                                    "destroyworkspacev2",
                                    "moveworkspace",
                                    "moveworkspacev2",
                                    "renameworkspace",
                                    "monitoradded",
                                    "monitorremoved",
                                    "focusedmon",
                                    "focusedmonv2",
                                    "openwindow",
                                    "closewindow",
                                    "movewindow",
                                    "movewindowv2",
                                ):
                                    self._on_ws()
                                if ev in ("activewindow", "activewindowv2", "windowtitle", "windowtitlev2", "openwindow", "closewindow", "movewindow", "movewindowv2"):
                                    self._on_win()
                            except Exception as cb_err:
                                log.debug("Hyprland event callback error: %s", cb_err)
            except Exception:
                if not self._stop.is_set():
                    self._stop.wait(1.0)

    def _listen_sway(self) -> None:
        if not shutil.which("swaymsg"):
            self._poll_fallback()
            return
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["swaymsg", "-m", "-t", "subscribe", '["workspace","window"]'],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    env=_clean_child_env(),
                )
                self._proc = proc
                if self._stop.is_set():
                    break
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop.is_set():
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        if isinstance(ev, dict):
                            if "current" in ev or "old" in ev:
                                self._on_ws()
                            if "container" in ev:
                                self._on_win()
                            continue
                    except Exception:
                        pass
                    if "workspace" in line or "focus" in line or "empty" in line:
                        self._on_ws()
                    if "window" in line or "title" in line or "container" in line:
                        self._on_win()
                proc.wait(timeout=1.0)
            except Exception:
                if self._stop.is_set():
                    break
            finally:
                if proc is not None:
                    if self._proc is proc:
                        self._proc = None
                    if proc.stdout is not None:
                        try:
                            proc.stdout.close()
                        except Exception:
                            pass
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                            proc.wait(timeout=0.5)
                        except Exception:
                            try:
                                proc.kill()
                                proc.wait(timeout=0.5)
                            except Exception:
                                pass
            if not self._stop.is_set():
                self._stop.wait(1.0)

    def _listen_niri(self) -> None:
        if not shutil.which("niri"):
            self._poll_fallback()
            return
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["niri", "msg", "--json", "event-stream"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    env=_clean_child_env(),
                )
                self._proc = proc
                if self._stop.is_set():
                    break
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop.is_set():
                        break
                    if "Workspace" in line:
                        self._on_ws()
                    if "Window" in line:
                        self._on_win()
                proc.wait(timeout=1.0)
            except Exception:
                if self._stop.is_set():
                    break
            finally:
                if proc is not None:
                    if self._proc is proc:
                        self._proc = None
                    if proc.stdout is not None:
                        try:
                            proc.stdout.close()
                        except Exception:
                            pass
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                            proc.wait(timeout=0.5)
                        except Exception:
                            try:
                                proc.kill()
                                proc.wait(timeout=0.5)
                            except Exception:
                                pass
            if not self._stop.is_set():
                self._stop.wait(1.0)

    def _poll_fallback(self) -> None:
        while not self._stop.is_set():
            try:
                self._on_ws()
                self._on_win()
            except Exception as cb_err:
                log.debug("WM poll callback error: %s", cb_err)
            self._stop.wait(1.5)


def get_open_windows(
    wm_id: str | None = None,
    current_workspace_only: bool = True,
    monitor_name: str | None = None,
) -> list[dict]:
    """Return open top level windows as [{id, title, app_id, focused}] across major Wayland WMs."""
    wm = wm_id or detect_wm()
    windows: list[dict] = []

    if wm == "hyprland" and shutil.which("hyprctl"):
        raw_clients = _run_json(["hyprctl", "clients", "-j"])
        clients = raw_clients if isinstance(raw_clients, list) else []
        raw_active = _run_json(["hyprctl", "activewindow", "-j"])
        active_win = raw_active if isinstance(raw_active, dict) else {}
        active_addr = str(active_win.get("address") or "")
        active_ws_id = None
        if current_workspace_only:
            if monitor_name:
                raw_mons = _run_json(["hyprctl", "monitors", "-j"])
                for m in (raw_mons if isinstance(raw_mons, list) else []):
                    if isinstance(m, dict) and m.get("name") == monitor_name:
                        active_ws_id = (m.get("activeWorkspace") or {}).get("id")
                        break
            if active_ws_id is None:
                raw_ws_obj = _run_json(["hyprctl", "activeworkspace", "-j"])
                ws_obj = raw_ws_obj if isinstance(raw_ws_obj, dict) else {}
                active_ws_id = ws_obj.get("id")

        for c in clients:
            if not isinstance(c, dict) or not c.get("mapped"):
                continue
            ws_info = c.get("workspace") or {}
            ws_id = ws_info.get("id")
            ws_name = str(ws_info.get("name") or "")
            is_minimized = ws_name == "special:minimized"
            if current_workspace_only and active_ws_id is not None and ws_id != active_ws_id and not is_minimized:
                continue
            addr = str(c.get("address") or "")
            if not addr:
                continue
            if isinstance(ws_id, int) and ws_id > 0:
                ws_token = str(ws_id)
            else:
                ws_token = ws_name
            windows.append({
                "id": addr,
                "title": str(c.get("title") or c.get("class") or "Window"),
                "app_id": str(c.get("class") or c.get("initialClass") or ""),
                "focused": bool(active_addr and addr == active_addr),
                "pid": int(c.get("pid") or 0),
                "workspace": ws_token,
                "minimized": is_minimized,
            })
        return windows

    if wm == "sway" and shutil.which("swaymsg"):
        tree = _run_json(["swaymsg", "-t", "get_tree", "-r"])
        if isinstance(tree, dict):
            def _has_focus(node: dict) -> bool:
                if node.get("focused"):
                    return True
                return any(_has_focus(ch) for ch in (node.get("nodes") or []) + (node.get("floating_nodes") or []))

            def _collect(
                node: dict,
                inside_active_ws: bool,
                cur_output: str = "",
                cur_output_ws: str = "",
                cur_ws_name: str = "",
            ) -> None:
                ntype = node.get("type")
                if ntype == "output":
                    cur_output = str(node.get("name") or "")
                    cur_output_ws = str(node.get("current_workspace") or "")
                elif ntype == "workspace":
                    cur_ws_name = str(node.get("name") or "")
                    ws_output = str(node.get("output") or cur_output)
                    if cur_ws_name == "__i3_scratch":
                        inside_active_ws = True
                    elif not current_workspace_only:
                        inside_active_ws = True
                    elif monitor_name:
                        if ws_output != monitor_name:
                            inside_active_ws = False
                        else:
                            is_visible = bool(node.get("visible")) or (bool(cur_output_ws) and cur_ws_name == cur_output_ws)
                            inside_active_ws = is_visible or _has_focus(node)
                    else:
                        inside_active_ws = _has_focus(node)
                elif ntype in ("con", "floating_con") and node.get("pid") and inside_active_ws:
                    app_id = node.get("app_id") or (node.get("window_properties") or {}).get("class") or ""
                    windows.append({
                        "id": str(node.get("id")),
                        "title": str(node.get("name") or app_id or "Window"),
                        "app_id": str(app_id),
                        "focused": bool(node.get("focused")),
                        "pid": int(node.get("pid") or 0),
                        "workspace": cur_ws_name,
                        "minimized": cur_ws_name == "__i3_scratch",
                    })
                for ch in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
                    if isinstance(ch, dict):
                        _collect(ch, inside_active_ws, cur_output, cur_output_ws, cur_ws_name)

            _collect(tree, not current_workspace_only)
        return windows

    if wm == "niri" and shutil.which("niri"):
        raw_wins = _run_json(["niri", "msg", "--json", "windows"])
        wins = raw_wins if isinstance(raw_wins, list) else []
        active_ws_id = None
        if current_workspace_only:
            raw_niri_ws = _run_json(["niri", "msg", "--json", "workspaces"])
            niri_ws = raw_niri_ws if isinstance(raw_niri_ws, list) else []
            if not monitor_name:
                for ws in niri_ws:
                    if isinstance(ws, dict) and ws.get("is_focused"):
                        active_ws_id = ws.get("id")
                        break
            if active_ws_id is None:
                for ws in niri_ws:
                    if isinstance(ws, dict) and ws.get("is_active") and (not monitor_name or ws.get("output") == monitor_name):
                        active_ws_id = ws.get("id")
                        break
        for w in wins:
            if not isinstance(w, dict):
                continue
            if current_workspace_only and active_ws_id is not None and w.get("workspace_id") != active_ws_id:
                continue
            windows.append({
                "id": str(w.get("id", "")),
                "title": str(w.get("title") or w.get("app_id") or "Window"),
                "app_id": str(w.get("app_id") or ""),
                "focused": bool(w.get("is_focused")),
                "pid": int(w.get("pid") or 0),
                "workspace": str(w.get("workspace_id") or ""),
            })
        return windows

    if wm == "qtile" and shutil.which("qtile"):
        wins = _run_json(["qtile", "cmd-obj", "-o", "cmd", "-f", "windows"]) or []
        cur_group = ""
        active_win_id = None
        if current_workspace_only:
            ginfo = _run_json(["qtile", "cmd-obj", "-o", "group", "-f", "info"]) or {}
            if isinstance(ginfo, dict):
                cur_group = str(ginfo.get("name") or "")
        winfo = _run_json(["qtile", "cmd-obj", "-o", "window", "-f", "info"]) or {}
        if isinstance(winfo, dict):
            active_win_id = winfo.get("id")
        for w in wins:
            if not isinstance(w, dict):
                continue
            if current_workspace_only and cur_group and str(w.get("group") or "") != cur_group:
                continue
            cls_list = w.get("wm_class") or []
            app_id = str(cls_list[0]) if isinstance(cls_list, list) and cls_list else ""
            wid = w.get("id")
            windows.append({
                "id": str(wid),
                "title": str(w.get("name") or app_id or "Window"),
                "app_id": app_id,
                "focused": bool(active_win_id is not None and wid == active_win_id),
                "group": str(w.get("group") or ""),
            })
        return windows

    # Universal wlroots toplevel support (River, Labwc, Wayfire, MangoWC, dwl) via lswt or wlrctl
    if shutil.which("lswt"):
        data = _run_json(["lswt", "-j"])
        toplevels = data.get("toplevels") if isinstance(data, dict) else data
        if isinstance(toplevels, list):
            for idx, t in enumerate(toplevels):
                if not isinstance(t, dict):
                    continue
                app_id = str(t.get("app-id") or t.get("app_id") or "")
                title = str(t.get("title") or app_id or "Window")
                windows.append({
                    "id": str(t.get("identifier") or idx),
                    "title": title,
                    "app_id": app_id,
                    "focused": bool(t.get("activated", False)),
                })
            return windows

    if shutil.which("wlrctl"):
        out = _run_text(["wlrctl", "toplevel", "list"])
        for idx, line in enumerate(out.splitlines()):
            if ":" in line:
                app_id, title = line.split(":", 1)
                app_id, title = app_id.strip(), title.strip()
            else:
                app_id, title = line.strip(), line.strip()
            if not (app_id or title):
                continue
            windows.append({
                "id": str(idx),
                "title": title or app_id,
                "app_id": app_id,
                "focused": False,
            })
        return windows

    return windows


def _add_ws_entry(seen: dict[str, dict], raw_id: str, raw_name: str = "") -> None:
    wid = str(raw_id or "").strip()
    wname = str(raw_name or wid).strip()
    if wid.startswith("-") and wname and not wname.startswith("-"):
        wid = wname
    if not wid or wid.startswith("-") or wname.lower().startswith("special:"):
        return
    if wid not in seen:
        seen[wid] = {"id": wid, "name": wname or wid}


def get_configured_workspaces(wm_id: str | None = None) -> list[dict]:
    """Return real active and configured workspaces across mainline Wayland WMs."""
    wm = wm_id or detect_wm()
    seen: dict[str, dict] = {}

    # 1. Start with live active/existing workspaces from the WM
    for ws in get_workspaces(wm):
        raw_id = str(ws.get("id", "")).strip()
        raw_name = str(ws.get("name", "")).strip()
        if wm == "qtile" and raw_name:
            _add_ws_entry(seen, raw_name, raw_name)
        else:
            _add_ws_entry(seen, raw_id, raw_name)

    # 2. Merge WM specific configured / persistent workspaces
    if wm == "hyprland" and shutil.which("hyprctl"):
        rules = _run_json(["hyprctl", "workspacerules", "-j"]) or []
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            ws_str = str(rule.get("workspaceString") or "").strip()
            if not ws_str or ws_str.startswith("-") or ws_str.lower().startswith("special:"):
                continue
            if re.match(r"^[wfrsm]\[", ws_str):
                continue
            if ws_str.startswith("name:"):
                wname = ws_str.split(":", 1)[1].strip()
                _add_ws_entry(seen, wname, wname)
            else:
                _add_ws_entry(seen, ws_str, ws_str)

    elif wm == "sway" and shutil.which("swaymsg"):
        cfg_data = _run_json(["swaymsg", "-t", "get_config", "-r"])
        cfg_txt = str(cfg_data.get("config", "")) if isinstance(cfg_data, dict) else ""
        if cfg_txt:
            # Match `workspace number 1`, `workspace 1`, `workspace "web"` (skip next/prev/back_and_forth/current)
            skip_kw = {"next", "prev", "next_on_output", "prev_on_output", "back_and_forth", "current", "output", "number"}
            for m in re.finditer(r'(?m)^\s*(?:(?:bindsym|bindcode)\b[^\n]*?\b)?workspace\s+(?:number\s+)?(?:"([^"]+)"|(\S+))', cfg_txt):
                tok = (m.group(1) or m.group(2) or "").strip().strip(";,")
                if not tok or tok.startswith("$") or tok.lower() in skip_kw:
                    continue
                num_m = re.match(r"^(\d+)", tok)
                wid = num_m.group(1) if num_m else tok
                _add_ws_entry(seen, wid, tok)

    elif wm == "niri":
        niri_cfg = os.path.expanduser("~/.config/niri/config.kdl")
        if os.path.isfile(niri_cfg):
            try:
                with open(niri_cfg, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                for m in re.finditer(r'(?m)^\s*workspace\s+"([^"]+)"', txt):
                    wname = m.group(1).strip()
                    _add_ws_entry(seen, wname, wname)
            except OSError:
                pass

    elif wm == "wayfire":
        wf_cfg = os.path.expanduser("~/.config/wayfire.ini")
        if os.path.isfile(wf_cfg):
            try:
                with open(wf_cfg, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                vw = re.search(r"(?m)^\s*vwidth\s*=\s*(\d+)", txt)
                vh = re.search(r"(?m)^\s*vheight\s*=\s*(\d+)", txt)
                total = max(1, min(16, int(vw.group(1)) * int(vh.group(1)))) if (vw and vh) else 0
                for n in range(1, total + 1):
                    _add_ws_entry(seen, str(n), str(n))
            except Exception:
                pass

    elif wm == "labwc":
        rc_xml = os.path.expanduser("~/.config/labwc/rc.xml")
        if os.path.isfile(rc_xml):
            try:
                root = ET.parse(rc_xml).getroot()
                names = [el.text.strip() for el in root.findall(".//{*}desktops/{*}names/{*}name") if el.text and el.text.strip()]
                if names:
                    for n in names:
                        _add_ws_entry(seen, n, n)
                else:
                    num_el = root.find(".//{*}desktops/{*}number")
                    if num_el is not None and num_el.text and num_el.text.strip().isdigit():
                        for n in range(1, max(1, min(16, int(num_el.text.strip()))) + 1):
                            _add_ws_entry(seen, str(n), str(n))
            except Exception:
                pass

    result = list(seen.values())
    result.sort(key=lambda w: (0, int(w["id"]), "") if w["id"].isdigit() else (1, 0, w["id"].lower()))
    return result


def focus_window(
    win_id: str,
    wm_id: str | None = None,
    app_id: str = "",
    title: str = "",
    group: str = "",
    workspace: str = "",
) -> None:
    """Switch to the window's workspace and focus it without moving it to the current workspace."""
    wm = wm_id or detect_wm()
    if wm == "hyprland" and win_id and shutil.which("hyprctl"):
        ws = str(workspace or "").strip()
        if _is_hyprland_lua():
            addr = _lua_str(f"address:{win_id}")
            if ws == "special:minimized":
                code = (
                    f"hl.dispatch(hl.dsp.window.move({{ window = {addr}, workspace = \"+0\" }})); "
                    f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
                )
            elif ws.startswith("special:"):
                spec_name = ws.split(":", 1)[1].strip()
                if spec_name:
                    code = (
                        f"hl.dispatch(hl.dsp.workspace.toggle_special({_lua_str(spec_name)})); "
                        f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
                    )
                else:
                    code = f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
            elif ws.isdigit() and int(ws) > 0:
                code = (
                    f"hl.dispatch(hl.dsp.focus({{ workspace = {int(ws)} }})); "
                    f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
                )
            elif ws and not ws.startswith("-"):
                code = (
                    f"hl.dispatch(hl.dsp.focus({{ workspace = {_lua_str('name:' + ws)} }})); "
                    f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
                )
            else:
                code = f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))"
            _run_fire_and_reap(["hyprctl", "eval", code])
            return

        safe_win_id = str(win_id).replace(";", "").replace("\n", "").replace("\r", "")
        safe_ws = ws.replace(";", "").replace("\n", "").replace("\r", "")
        if safe_ws == "special:minimized":
            _run_fire_and_reap(
                ["hyprctl", "--batch", f"dispatch movetoworkspace +0,address:{safe_win_id} ; dispatch focuswindow address:{safe_win_id}"]
            )
        elif safe_ws.startswith("special:"):
            spec_name = safe_ws.split(":", 1)[1].strip()
            if spec_name:
                _run_fire_and_reap(
                    ["hyprctl", "--batch", f"dispatch togglespecialworkspace {spec_name} ; dispatch focuswindow address:{safe_win_id}"]
                )
            else:
                _run_fire_and_reap(["hyprctl", "dispatch", "focuswindow", f"address:{safe_win_id}"])
        elif safe_ws.isdigit() and int(safe_ws) > 0:
            _run_fire_and_reap(
                ["hyprctl", "--batch", f"dispatch workspace {safe_ws} ; dispatch focuswindow address:{safe_win_id}"]
            )
        elif safe_ws and not safe_ws.startswith("-"):
            _run_fire_and_reap(
                ["hyprctl", "--batch", f"dispatch workspace name:{safe_ws} ; dispatch focuswindow address:{safe_win_id}"]
            )
        else:
            _run_fire_and_reap(["hyprctl", "dispatch", "focuswindow", f"address:{safe_win_id}"])
        return
    if wm == "sway" and win_id and shutil.which("swaymsg"):
        _run_fire_and_reap(["swaymsg", f"[con_id={win_id}]", "focus"])
        return
    if wm == "niri" and win_id and shutil.which("niri"):
        _run_fire_and_reap(["niri", "msg", "action", "focus-window", "--id", str(win_id)])
        return
    if wm == "qtile" and win_id and shutil.which("qtile"):
        def _qtile_focus():
            if group:
                _run_text(["qtile", "cmd-obj", "-o", "group", group, "-f", "toscreen"], timeout=2.5)
            _run_text(["qtile", "cmd-obj", "-o", "window", str(win_id), "-f", "focus"], timeout=2.5)

        threading.Thread(target=_qtile_focus, daemon=True).start()
        return
    # Universal wlroots focus via wlrctl (River, Labwc, Wayfire, MangoWC, dwl)
    if shutil.which("wlrctl"):
        args = ["wlrctl", "toplevel", "activate"]
        if app_id:
            args.append(f"app_id:{app_id}")
        if title:
            args.append(f"title:{title}")
        if len(args) > 3:
            _run_fire_and_reap(args)


def window_action(
    action: str,
    win_id: str,
    wm_id: str | None = None,
    app_id: str = "",
    title: str = "",
    group: str = "",
    pid: int = 0,
    workspace: str = "",
) -> None:
    """Run a taskbar window action (focus, fullscreen, floating, minimize, close, kill) across mainline Wayland WMs."""
    if action == "focus":
        focus_window(win_id, wm_id, app_id=app_id, title=title, group=group, workspace=workspace)
        return

    if action == "kill" and pid and pid > 1:
        try:
            os.kill(int(pid), 9)
            return
        except OSError:
            pass
        action = "close"

    wm = wm_id or detect_wm()

    if wm == "hyprland" and win_id and shutil.which("hyprctl"):
        ws = str(workspace or "").strip()
        if _is_hyprland_lua():
            addr = _lua_str(f"address:{win_id}")
            if action == "close":
                _run_fire_and_reap(["hyprctl", "eval", f"hl.dispatch(hl.dsp.window.close({{ window = {addr} }}))"])
            elif action == "fullscreen":
                parts: list[str] = []
                if ws.isdigit() and int(ws) > 0:
                    parts.append(f"hl.dispatch(hl.dsp.focus({{ workspace = {int(ws)} }}))")
                elif ws and not ws.startswith("-") and not ws.startswith("special:"):
                    parts.append(f"hl.dispatch(hl.dsp.focus({{ workspace = {_lua_str('name:' + ws)} }}))")
                parts.append(f"hl.dispatch(hl.dsp.focus({{ window = {addr} }}))")
                parts.append(f"hl.dispatch(hl.dsp.window.fullscreen({{ window = {addr}, action = \"toggle\" }}))")
                _run_fire_and_reap(["hyprctl", "eval", "; ".join(parts)])
            elif action == "floating":
                _run_fire_and_reap(["hyprctl", "eval", f"hl.dispatch(hl.dsp.window.float({{ window = {addr}, action = \"toggle\" }}))"])
            elif action == "minimize":
                _run_fire_and_reap(
                    ["hyprctl", "eval", f"hl.dispatch(hl.dsp.window.move({{ window = {addr}, workspace = \"special:minimized\", follow = false }}))"]
                )
            return

        safe_win_id = str(win_id).replace(";", "").replace("\n", "").replace("\r", "")
        safe_ws = ws.replace(";", "").replace("\n", "").replace("\r", "")
        if action == "close":
            _run_fire_and_reap(["hyprctl", "dispatch", "closewindow", f"address:{safe_win_id}"])
        elif action == "fullscreen":
            batch: list[str] = []
            if safe_ws.isdigit() and int(safe_ws) > 0:
                batch.append(f"dispatch workspace {safe_ws}")
            elif safe_ws and not safe_ws.startswith("-") and not safe_ws.startswith("special:"):
                batch.append(f"dispatch workspace name:{safe_ws}")
            batch.append(f"dispatch focuswindow address:{safe_win_id}")
            batch.append("dispatch fullscreen 0")
            _run_fire_and_reap(["hyprctl", "--batch", " ; ".join(batch)])
        elif action == "floating":
            _run_fire_and_reap(["hyprctl", "dispatch", "togglefloating", f"address:{safe_win_id}"])
        elif action == "minimize":
            _run_fire_and_reap(["hyprctl", "dispatch", "movetoworkspacesilent", f"special:minimized,address:{safe_win_id}"])
        return

    if wm == "sway" and win_id and shutil.which("swaymsg"):
        if action == "close":
            _run_fire_and_reap(["swaymsg", f"[con_id={win_id}]", "kill"])
        elif action == "fullscreen":
            _run_fire_and_reap(["swaymsg", f"[con_id={win_id}] focus; [con_id={win_id}] fullscreen toggle"])
        elif action == "floating":
            _run_fire_and_reap(["swaymsg", f"[con_id={win_id}]", "floating", "toggle"])
        elif action == "minimize":
            _run_fire_and_reap(["swaymsg", f"[con_id={win_id}]", "move", "scratchpad"])
        return

    if wm == "niri" and win_id and shutil.which("niri"):
        if action == "close":
            _run_fire_and_reap(["niri", "msg", "action", "close-window", "--id", str(win_id)])
        elif action == "fullscreen":
            def _niri_fs():
                _run_text(["niri", "msg", "action", "focus-window", "--id", str(win_id)])
                _run_text(["niri", "msg", "action", "fullscreen-window"])
            threading.Thread(target=_niri_fs, daemon=True).start()
        elif action == "floating":
            def _niri_fl():
                _run_text(["niri", "msg", "action", "focus-window", "--id", str(win_id)])
                _run_text(["niri", "msg", "action", "toggle-window-floating"])
            threading.Thread(target=_niri_fl, daemon=True).start()
        return

    if wm == "qtile" and win_id and shutil.which("qtile"):
        if action == "fullscreen":
            def _qtile_fs():
                if group:
                    _run_text(["qtile", "cmd-obj", "-o", "group", group, "-f", "toscreen"], timeout=2.5)
                _run_text(["qtile", "cmd-obj", "-o", "window", str(win_id), "-f", "focus"], timeout=2.5)
                _run_text(["qtile", "cmd-obj", "-o", "window", str(win_id), "-f", "toggle_fullscreen"], timeout=2.5)
            threading.Thread(target=_qtile_fs, daemon=True).start()
            return
        fn_map = {
            "close": "kill",
            "floating": "toggle_floating",
            "minimize": "toggle_minimize",
        }
        qfn = fn_map.get(action)
        if qfn:
            _run_fire_and_reap(["qtile", "cmd-obj", "-o", "window", str(win_id), "-f", qfn])
        return

    if shutil.which("wlrctl"):
        wlr_map = {"close": "close", "fullscreen": "fullscreen", "minimize": "minimize"}
        sub = wlr_map.get(action)
        if sub:
            args = ["wlrctl", "toplevel", sub]
            if app_id:
                args.append(f"app_id:{app_id}")
            if title:
                args.append(f"title:{title}")
            if len(args) > 3:
                _run_fire_and_reap(args)
