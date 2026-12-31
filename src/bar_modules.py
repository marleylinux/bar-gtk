"""Live bar modules rendered inside each Wayland bar window."""
import glob
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

import sni_tray
import wm
from config import get_custom_widget_by_id

log = logging.getLogger(__name__)


def _clean_child_env() -> dict[str, str]:
    """Strip bar-gtk's libgtk4-layer-shell LD_PRELOAD so launched apps (e.g. nwg-drawer, wofi, gtklock) work natively."""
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


def _safe_int(cfg: dict, key: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    val = cfg.get(key, default)
    if isinstance(val, bool):
        res = default
    else:
        try:
            res = int(val)
        except (TypeError, ValueError):
            res = default
    if lo is not None:
        res = max(lo, res)
    if hi is not None:
        res = min(hi, res)
    return res


def _find_backlight_device() -> str | None:
    """Find the best sysfs backlight device, preferring native GPU drivers over acpi_video*."""
    devs = sorted(glob.glob("/sys/class/backlight/*"))
    if not devs:
        return None
    devs.sort(key=lambda p: (1 if os.path.basename(p).startswith("acpi_video") else 0, os.path.basename(p)))
    return devs[0]


def _stop_process_group_async(proc: subprocess.Popen | None) -> None:
    """Terminate a process group and reap it in a short lived helper thread without blocking GTK."""
    if proc is None:
        return

    def _reap(p: subprocess.Popen) -> None:
        try:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                p.terminate()
            try:
                p.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                p.wait(timeout=0.5)
        except Exception:
            pass

    threading.Thread(target=_reap, args=(proc,), daemon=True).start()


def _spawn_detached_argv(argv: list[str]) -> bool:
    """Spawn a detached process via GLib without leaving a Python thread blocked in proc.wait()."""
    if not argv:
        return False
    env_list = [f"{k}={v}" for k, v in _clean_child_env().items()]
    flags = (
        GLib.SpawnFlags.SEARCH_PATH
        | GLib.SpawnFlags.STDIN_FROM_DEV_NULL
        | GLib.SpawnFlags.STDOUT_TO_DEV_NULL
        | GLib.SpawnFlags.STDERR_TO_DEV_NULL
    )
    try:
        res = GLib.spawn_async_with_pipes(None, argv, env_list, flags, None, None)
        return bool(res and res[0])
    except Exception as e:
        log.debug("GLib.spawn_async_with_pipes failed for %r: %s", argv, e)
        return False


def _spawn_shell(cmd: str) -> None:
    """Launch a detached shell command without leaking zombie processes or long lived waiter threads."""
    if not cmd or not cmd.strip():
        return
    if _spawn_detached_argv(["/bin/sh", "-c", cmd]):
        return

    def worker():
        try:
            proc = subprocess.Popen(
                ["/bin/sh", "-c", cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_clean_child_env(),
                start_new_session=True,
            )
            proc.wait()
        except OSError as e:
            log.debug("Failed to run command %r: %s", cmd, e)

    threading.Thread(target=worker, daemon=True).start()


def _clean_css_classes(raw: str) -> list[str]:
    out = []
    for tok in str(raw or "").split():
        cleaned = re.sub(r"[^A-Za-z0-9_-]", "", tok)
        if cleaned and not cleaned[0].isdigit():
            out.append(cleaned)
    return out


def _run_cmd(argv: list[str], timeout: float = 1.5) -> str:
    try:
        env = _clean_child_env()
        env["LC_ALL"] = "C"
        res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def _unparent_popovers(widget: Gtk.Widget) -> None:
    """Close and unparent any Gtk.Popover children before removing a widget."""
    child = widget.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        if isinstance(child, Gtk.Popover):
            child.popdown()
            child.unparent()
        child = nxt


def _has_visible_popover(container: Gtk.Widget) -> bool:
    """Return True if any child or grandchild of container is currently a visible Gtk.Popover."""
    child = container.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Popover) and child.get_visible():
            return True
        gchild = child.get_first_child()
        while gchild is not None:
            if isinstance(gchild, Gtk.Popover) and gchild.get_visible():
                return True
            gchild = gchild.get_next_sibling()
        child = child.get_next_sibling()
    return False


def _detect_default_sysmon() -> str:
    """Detect an installed GUI or terminal system monitor for CPU & RAM click action."""
    for gui in ("missioncenter", "gnome-system-monitor", "plasma-systemmonitor", "xfce4-taskmanager"):
        if shutil.which(gui):
            return gui
    tui = next((t for t in ("btop", "htop", "top") if shutil.which(t)), None)
    if tui:
        env_term = (os.environ.get("TERMINAL") or "").strip()
        if env_term:
            try:
                term_parts = shlex.split(env_term)
            except ValueError:
                term_parts = env_term.split()
            term_bin = term_parts[0] if term_parts else ""
            if term_bin and shutil.which(term_bin):
                quoted_term = " ".join(shlex.quote(p) for p in term_parts)
                if os.path.basename(term_bin) == "foot":
                    return f"{quoted_term} {tui}"
                if os.path.basename(term_bin) == "wezterm":
                    return f"{quoted_term} start {tui}"
                return f"{quoted_term} -e {tui}"
        for term, flag in (
            ("kitty", "-e"),
            ("alacritty", "-e"),
            ("ghostty", "-e"),
            ("foot", ""),
            ("wezterm", "start"),
            ("gnome-terminal", "--"),
        ):
            if shutil.which(term):
                return f"{term} {flag} {tui}".strip() if flag else f"{term} {tui}"
    return ""


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _audio_backend() -> str | None:
    if shutil.which("pactl"):
        return "pactl"
    if shutil.which("wpctl"):
        return "wpctl"
    return None


def _parse_wpctl_volume(raw: str) -> tuple[int | None, bool]:
    """Parse `wpctl get-volume` output like 'Volume: 0.65 [MUTED]'."""
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", raw or "")
    if not m:
        return None, False
    pct = int(round(float(m.group(1)) * 100.0))
    muted = "[MUTED]" in (raw or "").upper()
    return pct, muted


def _get_audio_state(target: str = "sink") -> tuple[int | None, bool]:
    backend = _audio_backend()
    if backend == "pactl":
        if target == "source":
            vout = _run_cmd(["pactl", "get-source-volume", "@DEFAULT_SOURCE@"])
            mout = _run_cmd(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"])
        else:
            vout = _run_cmd(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
            mout = _run_cmd(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
        m = re.search(r"(\d+)%", vout)
        if not m:
            return None, False
        return int(m.group(1)), "yes" in mout.lower()
    if backend == "wpctl":
        node = "@DEFAULT_AUDIO_SOURCE@" if target == "source" else "@DEFAULT_AUDIO_SINK@"
        return _parse_wpctl_volume(_run_cmd(["wpctl", "get-volume", node]))
    return None, False


def _set_audio_volume_cmd(target: str, vol: int, max_vol: int = 150) -> None:
    backend = _audio_backend()
    if backend == "pactl":
        if target == "source":
            _run_cmd(["pactl", "set-source-volume", "@DEFAULT_SOURCE@", f"{vol}%"])
        else:
            _run_cmd(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{vol}%"])
    elif backend == "wpctl":
        node = "@DEFAULT_AUDIO_SOURCE@" if target == "source" else "@DEFAULT_AUDIO_SINK@"
        limit = max(1.0, max_vol / 100.0)
        _run_cmd(["wpctl", "set-volume", "-l", f"{limit:.2f}", node, f"{vol}%"])


def _toggle_audio_mute_cmd(target: str) -> None:
    backend = _audio_backend()
    if backend == "pactl":
        if target == "source":
            _run_cmd(["pactl", "set-source-mute", "@DEFAULT_SOURCE@", "toggle"])
        else:
            _run_cmd(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
    elif backend == "wpctl":
        node = "@DEFAULT_AUDIO_SOURCE@" if target == "source" else "@DEFAULT_AUDIO_SINK@"
        _run_cmd(["wpctl", "set-mute", node, "toggle"])


def _set_brightness_step(step: int, decrease: bool) -> None:
    if shutil.which("brightnessctl"):
        arg = f"{step}%-" if decrease else f"+{step}%"
        _run_cmd(["brightnessctl", "set", arg])
    elif shutil.which("light"):
        _run_cmd(["light", "-U" if decrease else "-A", str(step)])


def _set_brightness_abs(pct: int) -> None:
    if shutil.which("brightnessctl"):
        _run_cmd(["brightnessctl", "set", f"{pct}%"])
    elif shutil.which("light"):
        _run_cmd(["light", "-S", str(pct)])


def _parse_iwctl_devices(raw: str) -> tuple[str | None, bool]:
    """Return (station_device_name, powered_bool) from `iwctl device list`."""
    clean = _ANSI_RE.sub("", raw or "")
    for line in clean.splitlines():
        parts = line.split()
        if len(parts) >= 4 and "station" in parts:
            dev = parts[0]
            if dev.lower() in ("name", "devices", "----") or dev.startswith("-"):
                continue
            powered = "on" in [p.lower() for p in parts[2:]]
            return dev, powered
    return None, False


def _parse_iwctl_station(raw: str) -> tuple[bool, str]:
    """Return (connected, ssid) from `iwctl station <dev> show`."""
    clean = _ANSI_RE.sub("", raw or "")
    connected = False
    ssid = ""
    for line in clean.splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("state"):
            connected = "connected" in low and "disconnected" not in low
        elif low.startswith("connected network"):
            val = s[len("Connected network"):].strip()
            if val:
                ssid = val
    return connected, ssid


def _fetch_iwctl_status() -> tuple[str, bool, str, str, str] | None:
    """Return (dev, wifi_on, kind, label, detail) using iwctl, or None if unavailable."""
    if not shutil.which("iwctl"):
        return None
    dev_out = _run_cmd(["iwctl", "device", "list"])
    dev, powered = _parse_iwctl_devices(dev_out)
    if not dev:
        return None
    if not powered:
        return dev, False, "offline", "Offline", f"WiFi ({dev}): Off"
    st_out = _run_cmd(["iwctl", "station", dev, "show"])
    connected, ssid = _parse_iwctl_station(st_out)
    if connected:
        lbl = ssid or "WiFi"
        return dev, True, "wifi", lbl, f"WiFi: {lbl}\nInterface: {dev} (iwd)"
    return dev, True, "offline", "Offline", f"WiFi ({dev}): Disconnected"


def _launch_studio() -> None:
    """Open the bar-gtk studio matching the running installation."""
    app_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    if os.path.isfile(app_py):
        _spawn_shell(f"{shlex.quote(sys.executable)} {shlex.quote(app_py)}")
        return
    installed = shutil.which("bar-gtk")
    if installed:
        _spawn_shell(shlex.quote(installed))


def _attach_click_cmd(widget: Gtk.Widget, cmd_fn) -> None:
    """Attach a left click gesture that runs the resolved command."""
    gest = Gtk.GestureClick.new()
    gest.set_button(1)

    def _on_rel(_g, _n, x, y):
        if not widget.contains(x, y):
            return
        cmd = cmd_fn() if callable(cmd_fn) else str(cmd_fn or "")
        if cmd and cmd.strip():
            _spawn_shell(cmd.strip())

    gest.connect("released", _on_rel)
    widget.add_controller(gest)


# ── Shared Hardware Telemetry Helpers (CPU/GPU Temps, Clocks, Disk) ───────────

_CPU_HWMON_PRIORITY = (
    "k10temp",
    "zenpower",
    "coretemp",
    "cpu_thermal",
    "soc_thermal",
    "thinkpad",
    "dell_smm",
    "asus",
    "acpitz",
)
_GPU_HWMON_DRIVERS = ("amdgpu", "radeon", "nouveau", "i915", "xe", "nvidia")
_REAL_FS_TYPES = {
    "ext2",
    "ext3",
    "ext4",
    "btrfs",
    "xfs",
    "zfs",
    "f2fs",
    "bcachefs",
    "ntfs",
    "ntfs3",
    "fuseblk",
    "vfat",
    "exfat",
    "jfs",
    "reiserfs",
    "nfs",
    "nfs4",
    "cifs",
    "smb3",
}


def _read_text_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_hwmon_temps(hwmon_dir: str) -> list[tuple[str, float]]:
    readings: list[tuple[str, float]] = []
    for inp in sorted(glob.glob(os.path.join(hwmon_dir, "temp*_input"))):
        raw = _read_text_file(inp)
        if not raw:
            continue
        try:
            c = int(raw) / 1000.0
        except ValueError:
            continue
        if not (-20.0 <= c <= 150.0):
            continue
        lbl_path = inp[:-6] + "_label"
        lbl = _read_text_file(lbl_path) or os.path.basename(inp).replace("_input", "")
        readings.append((lbl, c))
    return readings


def format_temp(temp_c: float, unit: str = "C") -> str:
    if str(unit).upper() == "F":
        return f"{int(round(temp_c * 9.0 / 5.0 + 32.0))}°F"
    return f"{int(round(temp_c))}°C"


def format_freq(mhz: float, unit: str = "GHz") -> str:
    if str(unit).lower() == "mhz" or mhz < 1000.0:
        return f"{int(round(mhz))} MHz"
    return f"{mhz / 1000.0:.2f} GHz"


def format_bytes_short(num_bytes: int) -> str:
    val = float(max(0, num_bytes))
    for suffix in ("B", "K", "M", "G", "T", "P"):
        if val < 1024.0 or suffix == "P":
            if suffix in ("B", "K", "M"):
                return f"{int(round(val))}{suffix}"
            return f"{val:.1f}{suffix}" if val < 100.0 else f"{int(round(val))}{suffix}"
        val /= 1024.0
    return f"{int(round(val))}B"


def read_cpu_temp() -> tuple[float | None, str]:
    """Return (temp_c, label) for the primary CPU thermal sensor."""
    best_rank = 999
    best_val: tuple[float | None, str] = (None, "")

    for hdir in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        drv = _read_text_file(os.path.join(hdir, "name")).lower()
        if not drv or drv in _GPU_HWMON_DRIVERS:
            continue
        rank = _CPU_HWMON_PRIORITY.index(drv) if drv in _CPU_HWMON_PRIORITY else 500
        if rank >= best_rank:
            continue
        readings = _read_hwmon_temps(hdir)
        if not readings:
            continue
        chosen = readings[0]
        for pref in ("tctl", "tdie", "package id 0", "package", "cpu", "core 0"):
            hit = next((r for r in readings if pref in r[0].lower()), None)
            if hit is not None:
                chosen = hit
                break
        best_rank = rank
        best_val = (chosen[1], f"{drv} ({chosen[0]})")

    if best_val[0] is not None:
        return best_val

    # Fallback to /sys/class/thermal/thermal_zone*
    fallback: tuple[float | None, str] = (None, "")
    for zdir in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        ztype = _read_text_file(os.path.join(zdir, "type"))
        raw = _read_text_file(os.path.join(zdir, "temp"))
        if not raw:
            continue
        try:
            c = int(raw) / 1000.0
        except ValueError:
            continue
        if not (-20.0 <= c <= 150.0):
            continue
        low = ztype.lower()
        if any(k in low for k in ("x86_pkg", "cpu", "tctl", "core", "soc")):
            return c, ztype or "CPU"
        if fallback[0] is None:
            fallback = (c, ztype or os.path.basename(zdir))
    return fallback


def read_gpu_temp() -> tuple[float | None, str]:
    """Return (temp_c, label) for the primary GPU thermal sensor."""
    for hdir in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        drv = _read_text_file(os.path.join(hdir, "name")).lower()
        if drv not in _GPU_HWMON_DRIVERS:
            continue
        readings = _read_hwmon_temps(hdir)
        if not readings:
            continue
        chosen = readings[0]
        for pref in ("edge", "gpu", "junction", "temp1"):
            hit = next((r for r in readings if pref in r[0].lower()), None)
            if hit is not None:
                chosen = hit
                break
        return chosen[1], f"{drv} ({chosen[0]})"

    if shutil.which("nvidia-smi"):
        out = _run_cmd(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], timeout=1.5)
        if out:
            first = out.splitlines()[0].strip()
            try:
                c = float(first)
                if -20.0 <= c <= 150.0:
                    return c, "NVIDIA GPU"
            except ValueError:
                pass
    return None, ""


def read_all_temps() -> list[tuple[str, float]]:
    """Return a clean list of (sensor_name, temp_c) for popovers."""
    items: list[tuple[str, float]] = []
    seen: set[str] = set()

    cpu_t, cpu_lbl = read_cpu_temp()
    if cpu_t is not None:
        items.append((f"CPU · {cpu_lbl}" if cpu_lbl else "CPU", cpu_t))
        seen.add(cpu_lbl.lower())

    gpu_t, gpu_lbl = read_gpu_temp()
    if gpu_t is not None:
        items.append((f"GPU · {gpu_lbl}" if gpu_lbl else "GPU", gpu_t))
        seen.add(gpu_lbl.lower())

    for hdir in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        drv = _read_text_file(os.path.join(hdir, "name"))
        if not drv:
            continue
        for lbl, c in _read_hwmon_temps(hdir):
            key = f"{drv.lower()} ({lbl.lower()})"
            if key in seen:
                continue
            seen.add(key)
            items.append((f"{drv} ({lbl})", c))
            if len(items) >= 10:
                return items
    return items


def read_cpu_freq_mhz() -> tuple[float | None, float | None]:
    """Return (current_avg_mhz, max_mhz) from cpufreq sysfs or /proc/cpuinfo."""
    cur_vals: list[float] = []
    max_vals: list[float] = []
    for path in sorted(glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")):
        raw = _read_text_file(path)
        if raw.isdigit():
            cur_vals.append(int(raw) / 1000.0)
        base = os.path.dirname(path)
        mraw = _read_text_file(os.path.join(base, "cpuinfo_max_freq")) or _read_text_file(os.path.join(base, "scaling_max_freq"))
        if mraw.isdigit():
            max_vals.append(int(mraw) / 1000.0)

    if cur_vals:
        avg_cur = sum(cur_vals) / len(cur_vals)
        max_mhz = max(max_vals) if max_vals else max(cur_vals)
        return avg_cur, max_mhz

    try:
        freqs: list[float] = []
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.lower().startswith("cpu mhz"):
                    parts = line.split(":", 1)
                    if len(parts) == 2:
                        freqs.append(float(parts[1].strip()))
        if freqs:
            return sum(freqs) / len(freqs), max(freqs)
    except Exception:
        pass
    return None, None


def _parse_amd_pp_dpm_sclk(raw: str) -> tuple[float | None, float | None]:
    cur_mhz: float | None = None
    max_mhz: float | None = None
    for line in (raw or "").splitlines():
        m = re.search(r"(\d+)\s*mhz", line, re.IGNORECASE)
        if not m:
            continue
        val = float(int(m.group(1)))
        if max_mhz is None or val > max_mhz:
            max_mhz = val
        if "*" in line:
            cur_mhz = val
    return cur_mhz, max_mhz


_NVIDIA_SMI_LOCK = threading.Lock()
_NVIDIA_SMI_CACHE: tuple[float, tuple[float | None, float | None, int | None]] = (0.0, (None, None, None))


def _read_nvidia_smi_gpu() -> tuple[float | None, float | None, int | None]:
    """Query NVIDIA GPU clocks and utilization via nvidia-smi with a 1 second TTL cache."""
    global _NVIDIA_SMI_CACHE
    now = time.monotonic()
    with _NVIDIA_SMI_LOCK:
        ts, cached = _NVIDIA_SMI_CACHE
        if ts > 0.0 and (now - ts) < 1.0:
            return cached

    result: tuple[float | None, float | None, int | None] = (None, None, None)
    if shutil.which("nvidia-smi"):
        out = _run_cmd(
            ["nvidia-smi", "--query-gpu=clocks.current.graphics,clocks.max.graphics,utilization.gpu", "--format=csv,noheader,nounits"],
            timeout=1.5,
        )
        if out:
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            if len(parts) >= 3:
                try:
                    cur = float(parts[0])
                    mx = float(parts[1]) if parts[1].replace(".", "", 1).isdigit() else None
                    util = int(round(float(parts[2]))) if parts[2].replace(".", "", 1).isdigit() else None
                    result = (cur, mx, util)
                except ValueError:
                    pass

    with _NVIDIA_SMI_LOCK:
        _NVIDIA_SMI_CACHE = (time.monotonic(), result)
    return result


def read_gpu_freq_mhz() -> tuple[float | None, float | None, int | None]:
    """Return (current_mhz, max_mhz, utilization_pct) for AMD, Intel, or NVIDIA GPUs."""
    fallback_util: int | None = None
    drm_no_util: tuple[float | None, float | None, int | None] | None = None
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        if "-" in os.path.basename(card):
            continue
        dev = os.path.join(card, "device")
        util_pct: int | None = None
        busy_raw = _read_text_file(os.path.join(dev, "gpu_busy_percent"))
        if busy_raw.isdigit():
            util_pct = max(0, min(100, int(busy_raw)))
            if fallback_util is None:
                fallback_util = util_pct

        found_cur: float | None = None
        found_max: float | None = None

        sclk_raw = _read_text_file(os.path.join(dev, "pp_dpm_sclk"))
        if sclk_raw:
            cur_mhz, max_mhz = _parse_amd_pp_dpm_sclk(sclk_raw)
            if cur_mhz is not None:
                found_cur, found_max = cur_mhz, max_mhz

        if found_cur is None:
            gt_cur = _read_text_file(os.path.join(card, "gt_cur_freq_mhz"))
            if gt_cur.isdigit():
                gt_max = _read_text_file(os.path.join(card, "gt_max_freq_mhz"))
                found_cur = float(int(gt_cur))
                found_max = float(int(gt_max)) if gt_max.isdigit() else None

        if found_cur is None:
            xe_cur = _read_text_file(os.path.join(dev, "tile0", "gt0", "freq0", "cur_freq"))
            if xe_cur.isdigit():
                xe_max = _read_text_file(os.path.join(dev, "tile0", "gt0", "freq0", "max_freq"))
                found_cur = float(int(xe_cur))
                found_max = float(int(xe_max)) if xe_max.isdigit() else None

        if found_cur is None:
            for hdir in sorted(glob.glob(os.path.join(dev, "hwmon", "hwmon*"))):
                fraw = _read_text_file(os.path.join(hdir, "freq1_input"))
                if fraw.isdigit():
                    found_cur = int(fraw) / 1_000_000.0
                    break

        if found_cur is not None:
            if util_pct is not None:
                return found_cur, found_max, util_pct
            if drm_no_util is None:
                drm_no_util = (found_cur, found_max, None)

    nv_cur, nv_mx, nv_util = _read_nvidia_smi_gpu()
    if nv_cur is not None or nv_util is not None:
        if nv_cur is not None:
            return nv_cur, nv_mx, nv_util
        if drm_no_util is not None:
            return drm_no_util[0], drm_no_util[1], nv_util
        return None, None, nv_util

    if drm_no_util is not None:
        return drm_no_util

    return None, None, fallback_util


def read_disk_usage(mount_path: str = "/") -> tuple[int, int, int, int] | None:
    """Return (used_pct, used_bytes, free_bytes, total_bytes) via os.statvfs."""
    target = (mount_path or "/").strip() or "/"
    try:
        st = os.statvfs(target)
        total = st.f_blocks * st.f_frsize
        if total <= 0:
            return None
        free = st.f_bavail * st.f_frsize
        used = max(0, total - (st.f_bfree * st.f_frsize))
        pct = max(0, min(100, int(round((used / total) * 100))))
        return pct, used, free, total
    except OSError:
        return None


def list_mounted_disks() -> list[dict]:
    """Return real mounted filesystems from /proc/mounts with live statvfs usage."""
    disks: list[dict] = []
    seen_devs: set[str] = set()
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        lines = []

    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype not in _REAL_FS_TYPES:
            continue
        if dev.startswith("/dev/loop") or mnt.startswith(("/snap/", "/boot/efi", "/run/", "/var/lib/docker")):
            continue
        key = f"{dev}:{mnt}"
        if dev in seen_devs and mnt != "/":
            continue
        usage = read_disk_usage(mnt)
        if usage is None:
            continue
        pct, used, free, total = usage
        if total < 256 * 1024 * 1024:
            continue
        seen_devs.add(dev)
        seen_devs.add(key)
        disks.append({
            "mount": mnt,
            "device": dev,
            "fstype": fstype,
            "pct": pct,
            "used": used,
            "free": free,
            "total": total,
        })

    if not disks:
        root_u = read_disk_usage("/")
        if root_u is not None:
            pct, used, free, total = root_u
            disks.append({"mount": "/", "device": "/", "fstype": "", "pct": pct, "used": used, "free": free, "total": total})

    disks.sort(key=lambda d: (0 if d["mount"] == "/" else 1, d["mount"]))
    return disks


class BarModule:
    """Base wrapper for a live bar module with timer lifecycle cleanup."""

    def __init__(self, widget: Gtk.Widget):
        self.widget = widget
        self._timers: list[int] = []
        self._destroyed = False

    def add_timer(self, interval_ms: int, callback) -> None:
        tid = GLib.timeout_add(interval_ms, callback)
        self._timers.append(tid)

    def refresh_workspaces(self) -> None:
        pass

    def refresh_window(self) -> None:
        pass

    def cleanup(self) -> None:
        self._destroyed = True
        for tid in self._timers:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
        self._timers.clear()
        w = self.widget
        if isinstance(w, Gtk.MenuButton):
            pop = w.get_popover()
            if pop is not None:
                try:
                    pop.popdown()
                except Exception:
                    pass
                try:
                    w.set_popover(None)
                except Exception:
                    pass
        elif isinstance(w, Gtk.Widget):
            ch = w.get_first_child()
            while ch is not None:
                if isinstance(ch, Gtk.MenuButton):
                    pop = ch.get_popover()
                    if pop is not None:
                        try:
                            pop.popdown()
                        except Exception:
                            pass
                        try:
                            ch.set_popover(None)
                        except Exception:
                            pass
                ch = ch.get_next_sibling()


class LauncherModule(BarModule):
    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        btn = Gtk.Button()
        btn.add_css_class("bar-btn")
        btn.add_css_class("bar-module")

        is_vert = orientation == Gtk.Orientation.VERTICAL
        box = Gtk.Box(orientation=orientation, spacing=2 if is_vert else 6)
        box.set_halign(Gtk.Align.CENTER)
        icon_name = cfg.get("icon") or "view-app-grid-symbolic"
        box.append(Gtk.Image.new_from_icon_name(icon_name))
        label_txt = (cfg.get("label") or "").strip()
        if label_txt and not is_vert:
            box.append(Gtk.Label(label=label_txt))
        btn.set_child(box)

        tooltip = cfg.get("tooltip") or "Open application launcher"
        btn.set_tooltip_text(tooltip)

        cmd = (cfg.get("command") or "").strip()

        def on_click(_b):
            target = cmd or wm.detect_default_launcher()
            if target:
                _spawn_shell(target)

        btn.connect("clicked", on_click)
        super().__init__(btn)


class WorkspacesModule(BarModule):
    def __init__(self, cfg: dict, orientation: Gtk.Orientation, monitor_name: str | None = None):
        self._cfg = cfg
        self._monitor_name = monitor_name
        self._wm = wm.detect_wm()
        self._busy = False
        self._rerun = False

        self._box = Gtk.Box(orientation=orientation, spacing=4)
        self._box.add_css_class("bar-module")
        self._box.add_css_class("bar-ws-box")

        if cfg.get("scroll_switch", True):
            scroll = Gtk.EventControllerScroll.new(
                Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
            )
            scroll.connect("scroll", self._on_scroll)
            self._box.add_controller(scroll)

        super().__init__(self._box)
        self.refresh_workspaces()

    def _on_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy > 0:
            wm.cycle_workspace(1, self._wm)
        elif dy < 0:
            wm.cycle_workspace(-1, self._wm)
        return True

    def refresh_workspaces(self) -> None:
        if self._destroyed:
            return
        if self._busy:
            self._rerun = True
            return
        self._busy = True
        self._rerun = False
        threading.Thread(target=self._fetch_ws, daemon=True).start()

    def _fetch_ws(self) -> None:
        scheduled = False
        try:
            items = wm.get_workspaces(self._wm, self._monitor_name)
            if not self._destroyed:
                GLib.idle_add(self._apply_ws, items)
                scheduled = True
        except Exception as e:
            log.debug("Workspaces fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ws(self, items: list[dict]) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        while child := self._box.get_first_child():
            self._box.remove(child)

        show_empty = bool(self._cfg.get("show_empty", False))
        max_ws = _safe_int(self._cfg, "max_workspaces", 10, lo=1, hi=50)
        label_style = str(self._cfg.get("label_style", "number"))

        by_id = {w["id"]: w for w in items}
        display_list: list[dict] = []
        if show_empty:
            for i in range(1, max_ws + 1):
                if i in by_id:
                    display_list.append(by_id[i])
                else:
                    display_list.append({
                        "id": i,
                        "name": str(i),
                        "active": False,
                        "urgent": False,
                        "occupied": False,
                    })
            # Preserve any named or extra workspaces beyond 1..max_ws (Sway, Niri, Qtile)
            for w in items:
                wid = w.get("id")
                if not (isinstance(wid, int) and 1 <= wid <= max_ws):
                    display_list.append(w)
        else:
            display_list = items[:max_ws]

        if not display_list:
            lbl = Gtk.Label(label="1")
            lbl.add_css_class("bar-ws-btn")
            lbl.add_css_class("active")
            self._box.append(lbl)
        else:
            for ws in display_list:
                text = "●" if label_style == "dots" else str(ws.get("name") or ws["id"])
                btn = Gtk.Button(label=text)
                btn.add_css_class("bar-ws-btn")
                if ws.get("active"):
                    btn.add_css_class("active")
                elif ws.get("occupied"):
                    btn.add_css_class("occupied")
                if ws.get("urgent"):
                    btn.add_css_class("urgent")
                btn.set_tooltip_text(f"Workspace {ws.get('name') or ws['id']}")
                btn.connect("clicked", lambda _b, wid=ws["id"], wname=str(ws.get("name") or ""): wm.switch_workspace(wid, wname, self._wm))
                self._box.append(btn)

        if self._rerun:
            self._rerun = False
            self.refresh_workspaces()
        return False


class ActiveWindowModule(BarModule):
    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._wm = wm.detect_wm()
        self._busy = False
        self._rerun = False

        self._box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._box.add_css_class("bar-module")

        self._lbl = Gtk.Label(label=cfg.get("empty_text") or "Desktop")
        self._lbl.add_css_class("bar-window-lbl")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        max_chars = 6 if self._vertical else _safe_int(cfg, "max_chars", 44, lo=8, hi=200)
        self._lbl.set_max_width_chars(max_chars)
        self._box.append(self._lbl)

        on_click = (cfg.get("on_click") or "").strip()
        if on_click:
            _attach_click_cmd(self._box, on_click)

        super().__init__(self._box)
        self.refresh_window()

    def refresh_window(self) -> None:
        if self._destroyed:
            return
        if self._busy:
            self._rerun = True
            return
        self._busy = True
        self._rerun = False
        threading.Thread(target=self._fetch_win, daemon=True).start()

    def _fetch_win(self) -> None:
        scheduled = False
        try:
            title, app_class = wm.get_active_window(self._wm)
            if not self._destroyed:
                GLib.idle_add(self._apply_win, title, app_class)
                scheduled = True
        except Exception as e:
            log.debug("ActiveWindow fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_win(self, title: str, app_class: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        empty = self._cfg.get("empty_text") or "Desktop"
        if not title:
            self._lbl.set_text(empty)
            self._box.set_tooltip_text(empty)
        else:
            if self._cfg.get("show_app_class") and app_class:
                text = f"{app_class}: {title}"
            else:
                text = title
            self._lbl.set_text(text)
            self._box.set_tooltip_text(title)

        if self._rerun:
            self._rerun = False
            self.refresh_window()
        return False


class ClockModule(BarModule):
    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL

        self._lbl = Gtk.Label()
        self._lbl.set_justify(Gtk.Justification.CENTER)

        if cfg.get("show_calendar", True):
            self._btn: Gtk.Widget = Gtk.MenuButton()
            self._btn.add_css_class("bar-btn")
            self._btn.add_css_class("bar-module")
            self._btn.add_css_class("bar-clock-btn")
            self._btn.set_child(self._lbl)

            pop = Gtk.Popover()
            pop.add_css_class("bar-popover")
            pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

            self._pop_date_lbl = Gtk.Label()
            self._pop_date_lbl.add_css_class("bar-popover-title")
            self._pop_date_lbl.set_halign(Gtk.Align.START)
            pop_box.append(self._pop_date_lbl)

            cal = Gtk.Calendar()
            pop_box.append(cal)
            pop.set_child(pop_box)
            pop.connect("show", lambda _p, c=cal: c.select_day(GLib.DateTime.new_now_local()))
            self._btn.set_popover(pop)
        else:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            box.set_halign(Gtk.Align.CENTER)
            box.add_css_class("bar-module")
            box.add_css_class("bar-clock-btn")
            box.append(self._lbl)
            self._btn = box
            self._pop_date_lbl = None

        self._last_text = ""
        self._last_date = ""
        super().__init__(self._btn)
        self._tick()
        self.add_timer(1000, self._tick)

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        fmt = (self._cfg.get("format") or "").strip()
        use_12h = bool(self._cfg.get("format_12h", False)) or ("%I" in fmt)
        show_sec = bool(self._cfg.get("show_seconds", False)) or ("%S" in fmt)
        if self._vertical and "\n" not in fmt:
            if use_12h:
                fmt = "%I\n%M\n%S" if show_sec else "%I\n%M"
            else:
                fmt = "%H\n%M\n%S" if show_sec else "%H\n%M"
        elif not fmt:
            if use_12h:
                fmt = "%a %b %d  %I:%M:%S %p" if show_sec else "%a %b %d  %I:%M %p"
            else:
                fmt = "%a %b %d  %H:%M:%S" if show_sec else "%a %b %d  %H:%M"
        try:
            now_txt = time.strftime(fmt)
        except Exception:
            now_txt = time.strftime("%H:%M")
        if now_txt != self._last_text:
            self._last_text = now_txt
            self._lbl.set_text(now_txt)
        full_date = time.strftime("%A, %B %d, %Y")
        if full_date != self._last_date:
            self._last_date = full_date
            self._btn.set_tooltip_text(full_date)
            if self._pop_date_lbl is not None:
                self._pop_date_lbl.set_text(full_date)
        return True


class AudioModule(BarModule):
    """PipeWire and PulseAudio volume indicator with scroll and slider popover."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._syncing_scale = False
        self._last_user_set = 0.0
        self._vol = 0
        self._muted = False
        self._vol_debounce_id: int | None = None
        self._pending_vol: int | None = None

        self._btn = Gtk.MenuButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        inner = Gtk.Box(orientation=orientation, spacing=4 if orientation == Gtk.Orientation.VERTICAL else 6)
        self._icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_visible(bool(cfg.get("show_percent", True)))
        inner.append(self._lbl)
        self._btn.set_child(inner)

        # Popover with volume slider and mute button
        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        pbox.set_size_request(230, -1)

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Sound Output")
        title.add_css_class("bar-popover-title")
        title.set_halign(Gtk.Align.START)
        title.set_hexpand(True)
        hdr.append(title)
        self._pop_pct = Gtk.Label(label="0%")
        self._pop_pct.add_css_class("bar-popover-sub")
        hdr.append(self._pop_pct)
        pbox.append(hdr)

        max_vol = _safe_int(cfg, "max_volume", 150, lo=100, hi=200)
        self._scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, max_vol, 1)
        self._scale.set_hexpand(True)
        self._scale.connect("value-changed", self._on_scale_changed)
        pbox.append(self._scale)

        self._mute_btn = Gtk.Button(label="Toggle Mute")
        self._mute_btn.add_css_class("flat")
        self._mute_btn.add_css_class("bar-power-action")
        self._mute_btn.connect("clicked", lambda _b: self._toggle_mute())
        pbox.append(self._mute_btn)

        self._sinks_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self._sinks_sep.set_visible(False)
        pbox.append(self._sinks_sep)

        self._sinks_lbl = Gtk.Label(label="Output Devices")
        self._sinks_lbl.add_css_class("bar-popover-sub")
        self._sinks_lbl.set_halign(Gtk.Align.START)
        self._sinks_lbl.set_visible(False)
        pbox.append(self._sinks_lbl)

        self._sinks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._sinks_box.set_visible(False)
        pbox.append(self._sinks_box)

        mixer_cmd = next((c for c in ("pavucontrol", "pwvucontrol") if shutil.which(c)), None)
        if mixer_cmd:
            pbox.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            b_mix = Gtk.Button(label="Open Sound Mixer")
            b_mix.add_css_class("flat")
            b_mix.add_css_class("bar-power-action")
            b_mix.connect("clicked", lambda _b, c=mixer_cmd: (pop.popdown(), _spawn_shell(c)))
            pbox.append(b_mix)

        pop.connect("show", lambda _p: self._refresh_sinks_async())
        pop.set_child(pbox)
        self._btn.set_popover(pop)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", self._on_scroll)
        self._btn.add_controller(scroll)

        mid_click = Gtk.GestureClick.new()
        mid_click.set_button(2)
        mid_click.connect("pressed", lambda *_a: self._toggle_mute())
        self._btn.add_controller(mid_click)

        super().__init__(self._btn)
        self._poll_async()
        self.add_timer(2000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _on_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy == 0:
            return True
        step = _safe_int(self._cfg, "step", 5, lo=1, hi=50)
        max_vol = _safe_int(self._cfg, "max_volume", 150, lo=100, hi=200)
        new_vol = max(0, min(max_vol, self._vol + (-step if dy > 0 else step)))
        self._set_volume(new_vol)
        return True

    def _on_scale_changed(self, sc) -> None:
        if self._syncing_scale:
            return
        self._set_volume(int(round(sc.get_value())))

    def _set_volume(self, vol: int) -> None:
        if not _audio_backend():
            return
        self._last_user_set = time.monotonic()
        self._vol = vol
        self._apply_ui(vol, self._muted, from_user=True)
        self._pending_vol = vol
        if self._vol_debounce_id is None:
            self._vol_debounce_id = GLib.timeout_add(50, self._flush_volume)

    def _flush_volume(self) -> bool:
        self._vol_debounce_id = None
        if self._destroyed or self._pending_vol is None:
            return False
        vol = self._pending_vol
        self._pending_vol = None
        max_vol = _safe_int(self._cfg, "max_volume", 150, lo=100, hi=200)
        threading.Thread(
            target=lambda v=vol, mv=max_vol: _set_audio_volume_cmd("sink", v, mv),
            daemon=True,
        ).start()
        return False

    def cleanup(self) -> None:
        if self._vol_debounce_id is not None:
            try:
                GLib.source_remove(self._vol_debounce_id)
            except Exception:
                pass
            self._vol_debounce_id = None
        super().cleanup()

    def _toggle_mute(self) -> None:
        if not _audio_backend():
            return
        self._last_user_set = 0.0

        def worker():
            _toggle_audio_mute_cmd("sink")
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _refresh_sinks_async(self) -> None:
        if not shutil.which("pactl"):
            return

        def worker():
            default_sink = _run_cmd(["pactl", "get-default-sink"]).strip()
            out = _run_cmd(["pactl", "list", "sinks"])
            sinks: list[tuple[str, str]] = []
            cur_name = ""
            cur_desc = ""
            for line in out.splitlines():
                s = line.strip()
                if s.startswith("Name:"):
                    if cur_name:
                        sinks.append((cur_name, cur_desc or cur_name))
                    cur_name = s.split(":", 1)[1].strip()
                    cur_desc = ""
                elif s.startswith("Description:"):
                    cur_desc = s.split(":", 1)[1].strip()
            if cur_name:
                sinks.append((cur_name, cur_desc or cur_name))
            if not self._destroyed:
                GLib.idle_add(self._apply_sinks_ui, sinks, default_sink)

        threading.Thread(target=worker, daemon=True).start()

    def _switch_sink(self, sink_name: str) -> None:
        if not shutil.which("pactl"):
            return

        def worker():
            _run_cmd(["pactl", "set-default-sink", sink_name])
            inputs = _run_cmd(["pactl", "list", "short", "sink-inputs"])
            for line in inputs.splitlines():
                parts = line.split()
                if parts and parts[0].isdigit():
                    _run_cmd(["pactl", "move-sink-input", parts[0], sink_name])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)
                GLib.idle_add(lambda: (self._refresh_sinks_async(), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _apply_sinks_ui(self, sinks: list[tuple[str, str]], default_sink: str) -> bool:
        if self._destroyed:
            return False
        while (child := self._sinks_box.get_first_child()) is not None:
            self._sinks_box.remove(child)

        show = len(sinks) > 1
        self._sinks_sep.set_visible(show)
        self._sinks_lbl.set_visible(show)
        self._sinks_box.set_visible(show)
        if not show:
            return False

        for name, desc in sinks[:8]:
            is_cur = name == default_sink
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ic = Gtk.Image.new_from_icon_name("object-select-symbolic" if is_cur else "audio-speakers-symbolic")
            row.append(ic)
            lbl = Gtk.Label(label=desc)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_max_width_chars(24)
            lbl.set_hexpand(True)
            row.append(lbl)
            b.set_child(row)
            b.connect("clicked", lambda _b, sn=name: self._switch_sink(sn))
            self._sinks_box.append(b)
        return False

    def _poll_async(self) -> None:
        if self._busy:
            return
        if not _audio_backend():
            self._lbl.set_text("N/A")
            self._btn.set_tooltip_text("Install wireplumber (wpctl) or pulseaudio (pactl) for live volume")
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            vol, muted = _get_audio_state("sink")
            vol = 0 if vol is None else vol
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, vol, muted)
                scheduled = True
        except Exception as e:
            log.debug("Audio fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, vol: int, muted: bool, from_user: bool = False) -> bool:
        if not from_user:
            self._busy = False
            if time.monotonic() - self._last_user_set < 0.8:
                return False
        if self._destroyed:
            return False
        self._vol = vol
        self._muted = muted

        if muted or vol == 0:
            icon = "audio-volume-muted-symbolic"
        elif vol < 35:
            icon = "audio-volume-low-symbolic"
        elif vol < 75:
            icon = "audio-volume-medium-symbolic"
        else:
            icon = "audio-volume-high-symbolic"
        self._icon.set_from_icon_name(icon)

        if muted:
            self._btn.add_css_class("bar-muted")
            self._lbl.set_text("Mute" if self._vertical else "Muted")
            self._mute_btn.set_label("Unmute")
        else:
            self._btn.remove_css_class("bar-muted")
            self._lbl.set_text(f"{vol}%")
            self._mute_btn.set_label("Mute")

        self._pop_pct.set_text("Muted" if muted else f"{vol}%")
        self._btn.set_tooltip_text(f"Volume: {'Muted' if muted else f'{vol}%'} (scroll to adjust, middle click to mute)")

        self._syncing_scale = True
        try:
            self._scale.set_value(vol)
        finally:
            self._syncing_scale = False
        return False


class NetworkModule(BarModule):
    """Live WiFi or wired network indicator using nmcli or /sys/class/net."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False

        self._btn = Gtk.MenuButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("network-offline-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl.set_max_width_chars(18)
        self._lbl.set_visible(bool(cfg.get("show_label", True)) and not self._vertical)
        inner.append(self._lbl)
        self._btn.set_child(inner)

        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        pbox.set_size_request(210, -1)
        title = Gtk.Label(label="Network Status")
        title.add_css_class("bar-popover-title")
        title.set_halign(Gtk.Align.START)
        pbox.append(title)
        self._pop_info = Gtk.Label(label="Checking...")
        self._pop_info.add_css_class("bar-popover-sub")
        self._pop_info.set_halign(Gtk.Align.START)
        self._pop_info.set_wrap(True)
        pbox.append(self._pop_info)

        self._wifi_on = True
        self._iwd_dev: str | None = None
        self._wifi_toggle_btn = None
        self._wifi_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self._wifi_sep.set_visible(False)
        self._wifi_lbl = Gtk.Label(label="WiFi Networks")
        self._wifi_lbl.add_css_class("bar-popover-sub")
        self._wifi_lbl.set_halign(Gtk.Align.START)
        self._wifi_lbl.set_visible(False)
        self._wifi_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self._wifi_list_box.set_visible(False)

        if shutil.which("nmcli") or shutil.which("iwctl"):
            self._wifi_toggle_btn = Gtk.Button(label="Toggle WiFi")
            self._wifi_toggle_btn.add_css_class("flat")
            self._wifi_toggle_btn.add_css_class("bar-power-action")
            self._wifi_toggle_btn.connect("clicked", lambda _b: self._toggle_wifi())
            pbox.append(self._wifi_toggle_btn)
            if shutil.which("nmcli"):
                self._wifi_rescan_btn = Gtk.Button(label="Rescan WiFi")
                self._wifi_rescan_btn.add_css_class("flat")
                self._wifi_rescan_btn.add_css_class("bar-power-action")
                self._wifi_rescan_btn.connect("clicked", lambda _b: self._refresh_wifi_list_async(rescan=True))
                pbox.append(self._wifi_rescan_btn)
            pbox.append(self._wifi_sep)
            pbox.append(self._wifi_lbl)
            pbox.append(self._wifi_list_box)

        self._net_mgr = next((c for c in ("nm-connection-editor", "iwgtk") if shutil.which(c)), None)
        if self._net_mgr:
            b_nm = Gtk.Button(label="Network Settings")
            b_nm.add_css_class("flat")
            b_nm.add_css_class("bar-power-action")
            b_nm.connect("clicked", lambda _b, c=self._net_mgr: (pop.popdown(), _spawn_shell(c)))
            pbox.append(b_nm)

        pop.connect("show", lambda _p: self._refresh_wifi_list_async())
        pop.set_child(pbox)
        self._btn.set_popover(pop)

        super().__init__(self._btn)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 5, lo=2)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _toggle_wifi(self) -> None:
        target = "off" if self._wifi_on else "on"
        iwd_dev = self._iwd_dev
        expect_on = target == "on"

        def worker():
            if iwd_dev and shutil.which("iwctl"):
                _run_cmd(["iwctl", "device", iwd_dev, "set-property", "Powered", target])
            elif shutil.which("nmcli"):
                _run_cmd(["nmcli", "radio", "wifi", target])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)
                GLib.idle_add(lambda eo=expect_on: (self._refresh_wifi_list_async(force_wifi_on=eo), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_wifi_list_async(self, force_wifi_on: bool | None = None, rescan: bool = False) -> None:
        if not shutil.which("nmcli"):
            return
        wifi_on = self._wifi_on if force_wifi_on is None else bool(force_wifi_on)

        def worker():
            if not wifi_on:
                if not self._destroyed:
                    GLib.idle_add(self._apply_wifi_list_ui, [])
                return
            rescan_arg = "yes" if rescan else "no"
            timeout = 6.0 if rescan else 2.5
            out = _run_cmd(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL", "dev", "wifi", "list", "--rescan", rescan_arg], timeout=timeout)
            seen: set[str] = set()
            nets: list[tuple[str, bool, int]] = []
            for line in out.splitlines():
                parts = [p.replace(r"\:", ":") for p in re.split(r"(?<!\\):", line)]
                if len(parts) < 3:
                    continue
                in_use = parts[0].strip() == "*"
                ssid = parts[1].strip()
                if not ssid or ssid in seen:
                    continue
                seen.add(ssid)
                sig = int(parts[2]) if parts[2].isdigit() else 0
                nets.append((ssid, in_use, sig))
            nets.sort(key=lambda x: (not x[1], -x[2]))
            if not self._destroyed:
                GLib.idle_add(self._apply_wifi_list_ui, nets[:6])

        threading.Thread(target=worker, daemon=True).start()

    def _connect_wifi(self, ssid: str) -> None:
        if not shutil.which("nmcli"):
            return

        def worker():
            try:
                res = subprocess.run(
                    ["nmcli", "dev", "wifi", "connect", "--", ssid],
                    capture_output=True,
                    text=True,
                    timeout=8.0,
                    env=_clean_child_env(),
                )
                if res.returncode != 0 and self._net_mgr:
                    _spawn_shell(self._net_mgr)
            except Exception:
                pass
            if not self._destroyed:
                GLib.idle_add(self._poll_once)
                GLib.idle_add(lambda: (self._refresh_wifi_list_async(), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _apply_wifi_list_ui(self, nets: list[tuple[str, bool, int]]) -> bool:
        if self._destroyed:
            return False
        while (child := self._wifi_list_box.get_first_child()) is not None:
            self._wifi_list_box.remove(child)
        show = bool(nets)
        self._wifi_sep.set_visible(show)
        self._wifi_lbl.set_visible(show)
        self._wifi_list_box.set_visible(show)
        if not show:
            return False
        for ssid, in_use, sig in nets:
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ic_name = "object-select-symbolic" if in_use else "network-wireless-symbolic"
            row.append(Gtk.Image.new_from_icon_name(ic_name))
            lbl = Gtk.Label(label=ssid)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_max_width_chars(18)
            lbl.set_hexpand(True)
            row.append(lbl)
            sig_lbl = Gtk.Label(label=f"{sig}%")
            sig_lbl.add_css_class("bar-popover-sub")
            row.append(sig_lbl)
            b.set_child(row)
            b.connect("clicked", lambda _b, s=ssid: self._connect_wifi(s))
            self._wifi_list_box.append(b)
        return False

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            kind = "offline"
            label = "Offline"
            detail = "No active network connection"
            wifi_on = self._wifi_on
            iwd_dev: str | None = None

            nmcli_ok = False
            if shutil.which("nmcli"):
                out = _run_cmd(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION,DEVICE", "dev", "status"])
                if out:
                    nmcli_ok = True
                    radio_out = _run_cmd(["nmcli", "radio", "wifi"]).strip().lower()
                    wifi_on = radio_out != "disabled"
                    for line in out.splitlines():
                        parts = [p.replace(r"\:", ":") for p in re.split(r"(?<!\\):", line)]
                        if len(parts) >= 4 and parts[1].startswith("connected"):
                            ntype, _state, conn, dev = parts[0], parts[1], parts[2], parts[3]
                            if ntype == "wifi":
                                kind = "wifi"
                                label = conn or "WiFi"
                                detail = f"WiFi: {label}\nInterface: {dev}"
                                break
                            if ntype == "ethernet":
                                kind = "wired"
                                label = "Wired"
                                detail = f"Ethernet: {conn or dev}\nInterface: {dev}"
                                break
            if not nmcli_ok:
                iwd_res = _fetch_iwctl_status()
                if iwd_res is not None:
                    iwd_dev, wifi_on, kind, label, detail = iwd_res
                    nmcli_ok = True

            if not nmcli_ok:
                for path in sorted(glob.glob("/sys/class/net/*")):
                    iface = os.path.basename(path)
                    if iface == "lo":
                        continue
                    try:
                        with open(os.path.join(path, "operstate"), "r", encoding="utf-8") as f:
                            if f.read().strip() == "up":
                                is_wifi = os.path.isdir(os.path.join(path, "wireless"))
                                kind = "wifi" if is_wifi else "wired"
                                label = "WiFi" if is_wifi else "Wired"
                                detail = f"Interface: {iface} (up)"
                                break
                    except OSError:
                        continue

            if not self._destroyed:
                GLib.idle_add(self._apply_ui, kind, label, detail, wifi_on, iwd_dev)
                scheduled = True
        except Exception as e:
            log.debug("Network fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, kind: str, label: str, detail: str, wifi_on: bool = False, iwd_dev: str | None = None) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        self._wifi_on = wifi_on
        self._iwd_dev = iwd_dev
        icon_map = {
            "wifi": "network-wireless-symbolic",
            "wired": "network-wired-symbolic",
            "offline": "network-offline-symbolic",
        }
        self._icon.set_from_icon_name(icon_map.get(kind, "network-offline-symbolic"))
        self._lbl.set_text(label)
        self._pop_info.set_text(detail)
        self._btn.set_tooltip_text(detail)
        if self._wifi_toggle_btn is not None:
            self._wifi_toggle_btn.set_label("Turn WiFi Off" if self._wifi_on else "Turn WiFi On")
        return False


class BatteryModule(BarModule):
    """Pure sysfs battery module that hides automatically on desktop machines."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        is_vert = orientation == Gtk.Orientation.VERTICAL
        self._box = Gtk.Box(orientation=orientation, spacing=2 if is_vert else 6)
        self._box.set_halign(Gtk.Align.CENTER)
        self._box.add_css_class("bar-module")

        self._icon = Gtk.Image.new_from_icon_name("battery-good-symbolic")
        self._box.append(self._icon)
        self._lbl = Gtk.Label(label="")
        self._lbl.set_visible(bool(cfg.get("show_percent", True)))
        self._box.append(self._lbl)

        on_click = (cfg.get("on_click") or "").strip()
        if on_click:
            _attach_click_cmd(self._box, on_click)

        super().__init__(self._box)
        self._tick()
        self.add_timer(10000, self._tick)

    def _read_battery(self) -> tuple[int | None, str]:
        for base in sorted(glob.glob("/sys/class/power_supply/BAT*")):
            cap_path = os.path.join(base, "capacity")
            stat_path = os.path.join(base, "status")
            try:
                with open(cap_path, "r", encoding="utf-8") as f:
                    pct = int(f.read().strip())
                status = "Unknown"
                if os.path.isfile(stat_path):
                    with open(stat_path, "r", encoding="utf-8") as f:
                        status = f.read().strip()
                return max(0, min(100, pct)), status
            except Exception:
                continue
        return None, "No Battery"

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        pct, status = self._read_battery()
        if pct is None:
            if self._cfg.get("hide_when_missing", True):
                self._box.set_visible(False)
            else:
                self._box.set_visible(True)
                self._icon.set_from_icon_name("battery-missing-symbolic")
                self._lbl.set_text("AC")
                self._box.set_tooltip_text("No battery detected")
            return True

        self._box.set_visible(True)
        charging = status.lower() in ("charging", "full")
        low_thr = _safe_int(self._cfg, "low_threshold", 20, lo=5, hi=95)

        self._box.remove_css_class("bar-charging")
        self._box.remove_css_class("bar-low")
        if charging:
            self._box.add_css_class("bar-charging")
        elif pct <= low_thr:
            self._box.add_css_class("bar-low")

        level = (pct // 10) * 10
        suffix = "-charging" if status.lower() == "charging" else ""
        if pct >= 95 and status.lower() == "full":
            icon = "battery-level-100-charged-symbolic"
        else:
            icon = f"battery-level-{level}{suffix}-symbolic"
        self._icon.set_from_icon_name(icon)
        self._lbl.set_text(f"{pct}%")
        self._box.set_tooltip_text(f"Battery: {pct}% ({status})")
        return True


class TelemetryModule(BarModule):
    """Lightweight /proc CPU and RAM telemetry pill with zero subprocesses."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._prev_idle = 0
        self._prev_total = 0

        self._btn = Gtk.Button()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")
        self._box = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        self._box.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("system-run-symbolic")
        self._box.append(self._icon)
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_justify(Gtk.Justification.CENTER)
        self._box.append(self._lbl)
        self._btn.set_child(self._box)

        custom_click = (cfg.get("on_click") or "").strip()

        def _on_click(_b):
            cmd = custom_click or _detect_default_sysmon()
            if cmd:
                _spawn_shell(cmd)

        self._btn.connect("clicked", _on_click)

        super().__init__(self._btn)
        self._tick()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._tick)

    def _read_cpu_pct(self) -> int:
        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                parts = f.readline().split()
            nums = [int(x) for x in parts[1:9]]
            idle = nums[3] + nums[4]
            total = sum(nums)
            if self._prev_total == 0:
                self._prev_idle = idle
                self._prev_total = total
                return 0
            d_idle = idle - self._prev_idle
            d_total = total - self._prev_total
            self._prev_idle = idle
            self._prev_total = total
            if d_total <= 0:
                return 0
            return max(0, min(100, int(round((1.0 - d_idle / d_total) * 100))))
        except Exception:
            return 0

    def _read_ram(self) -> tuple[int, float, float]:
        try:
            info = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.strip().split()[0])
            total_kb = info.get("MemTotal", 0)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
            if total_kb <= 0:
                return 0, 0.0, 0.0
            used_kb = max(0, total_kb - avail_kb)
            pct = int(round((used_kb / total_kb) * 100))
            return pct, used_kb / (1024 * 1024), total_kb / (1024 * 1024)
        except Exception:
            return 0, 0.0, 0.0

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        parts = []
        tips = []
        if self._cfg.get("show_cpu", True):
            cpu = self._read_cpu_pct()
            parts.append(f"{cpu}%" if self._vertical else f"CPU {cpu}%")
            tips.append(f"CPU Load: {cpu}%")
        if self._cfg.get("show_ram", True):
            ram_pct, used_g, total_g = self._read_ram()
            parts.append(f"{ram_pct}%" if self._vertical else f"RAM {ram_pct}%")
            tips.append(f"Memory: {used_g:.1f} / {total_g:.1f} GiB ({ram_pct}%)")
        sep = "\n" if self._vertical else "  "
        self._lbl.set_text(sep.join(parts) if parts else "Sys")
        self._btn.set_tooltip_text("\n".join(tips))
        return True


class TemperatureModule(BarModule):
    """Live CPU and GPU temperature indicator with full sensor popover."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._popover_box: Gtk.Box | None = None

        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 5)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("weather-clear-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_justify(Gtk.Justification.CENTER)
        inner.append(self._lbl)

        custom_click = (cfg.get("on_click") or "").strip()
        if custom_click:
            btn = Gtk.Button()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-module")
            btn.set_child(inner)
            btn.connect("clicked", lambda _b, c=custom_click: _spawn_shell(c))
            root_widget: Gtk.Widget = btn
        else:
            btn = Gtk.MenuButton()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-module")
            btn.set_has_frame(False)
            btn.set_child(inner)

            pop = Gtk.Popover()
            pop.add_css_class("bar-popover")
            self._popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self._popover_box.set_size_request(230, -1)
            pop.set_child(self._popover_box)
            pop.connect("show", lambda _p: self._poll_async(include_all=True))
            btn.set_popover(pop)
            root_widget = btn

        self._root = root_widget
        super().__init__(root_widget)
        self._poll_async(include_all=False)
        interval = _safe_int(cfg, "interval", 3, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async(include_all=False)
        return True

    def _poll_async(self, include_all: bool = False) -> None:
        if self._busy and not include_all:
            return
        self._busy = True

        def worker():
            scheduled = False
            try:
                src = str(self._cfg.get("source", "both")).lower()
                cpu_t, cpu_lbl = read_cpu_temp() if src in ("cpu", "both") else (None, "")
                gpu_t, gpu_lbl = read_gpu_temp() if src in ("gpu", "both") else (None, "")
                all_sensors = read_all_temps() if include_all else None
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, cpu_t, cpu_lbl, gpu_t, gpu_lbl, all_sensors)
                    scheduled = True
            except Exception as e:
                log.debug("Temperature fetch error: %s", e)
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(
        self,
        cpu_t: float | None,
        cpu_lbl: str,
        gpu_t: float | None,
        gpu_lbl: str,
        all_sensors: list[tuple[str, float]] | None,
    ) -> bool:
        self._busy = False
        if self._destroyed:
            return False

        unit = str(self._cfg.get("unit", "C")).upper()
        warn_c = float(_safe_int(self._cfg, "warn_temp", 80, lo=30, hi=120))
        src = str(self._cfg.get("source", "both")).lower()

        parts: list[str] = []
        tips: list[str] = []
        hot = False

        if src in ("cpu", "both") and cpu_t is not None:
            parts.append(format_temp(cpu_t, unit) if (self._vertical or src == "cpu") else f"CPU {format_temp(cpu_t, unit)}")
            tips.append(f"CPU ({cpu_lbl}): {format_temp(cpu_t, unit)}")
            if cpu_t >= warn_c:
                hot = True
        if src in ("gpu", "both") and gpu_t is not None:
            parts.append(format_temp(gpu_t, unit) if (self._vertical or src == "gpu") else f"GPU {format_temp(gpu_t, unit)}")
            tips.append(f"GPU ({gpu_lbl}): {format_temp(gpu_t, unit)}")
            if gpu_t >= warn_c:
                hot = True

        sep = "\n" if self._vertical else "  "
        self._lbl.set_text(sep.join(parts) if parts else "N/A")
        self._root.set_tooltip_text("\n".join(tips) if tips else "No thermal sensors detected")
        self._icon.set_from_icon_name("weather-severe-alert-symbolic" if hot else "weather-clear-symbolic")
        if hot:
            self._root.add_css_class("bar-low")
        else:
            self._root.remove_css_class("bar-low")

        if all_sensors is not None and self._popover_box is not None:
            while child := self._popover_box.get_first_child():
                self._popover_box.remove(child)
            hdr = Gtk.Label(label="Thermal Sensors")
            hdr.add_css_class("bar-popover-title")
            hdr.set_halign(Gtk.Align.START)
            self._popover_box.append(hdr)
            if not all_sensors:
                empty = Gtk.Label(label="No thermal sensors found")
                empty.add_css_class("bar-popover-sub")
                empty.set_halign(Gtk.Align.START)
                self._popover_box.append(empty)
            else:
                for name, tc in all_sensors:
                    row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    nl = Gtk.Label(label=name)
                    nl.set_halign(Gtk.Align.START)
                    nl.set_hexpand(True)
                    nl.set_ellipsize(Pango.EllipsizeMode.END)
                    vl = Gtk.Label(label=format_temp(tc, unit))
                    vl.set_halign(Gtk.Align.END)
                    if tc >= warn_c:
                        vl.add_css_class("bar-low")
                    top.append(nl)
                    top.append(vl)
                    row.append(top)
                    bar = Gtk.ProgressBar()
                    bar.set_fraction(max(0.0, min(1.0, tc / 100.0)))
                    row.append(bar)
                    self._popover_box.append(row)
        return False


class DiskModule(BarModule):
    """Live filesystem usage indicator with mounted drives popover."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._popover_box: Gtk.Box | None = None

        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 5)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("drive-harddisk-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_justify(Gtk.Justification.CENTER)
        inner.append(self._lbl)

        custom_click = (cfg.get("on_click") or "").strip()
        if custom_click:
            btn = Gtk.Button()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-module")
            btn.set_child(inner)
            btn.connect("clicked", lambda _b, c=custom_click: _spawn_shell(c))
            root_widget: Gtk.Widget = btn
        else:
            btn = Gtk.MenuButton()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-module")
            btn.set_has_frame(False)
            btn.set_child(inner)

            pop = Gtk.Popover()
            pop.add_css_class("bar-popover")
            self._popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self._popover_box.set_size_request(240, -1)
            pop.set_child(self._popover_box)
            pop.connect("show", lambda _p: self._refresh_popover())
            btn.set_popover(pop)
            root_widget = btn

        self._root = root_widget
        self._busy = False
        self._pop_busy = False
        super().__init__(root_widget)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 30, lo=5, hi=3600)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy or self._destroyed:
            return
        self._busy = True
        path = str(self._cfg.get("path") or "/").strip() or "/"

        def worker():
            scheduled = False
            try:
                usage = read_disk_usage(path)
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, path, usage)
                    scheduled = True
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, path: str, usage) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        display = str(self._cfg.get("display", "free")).lower()
        warn_pct = _safe_int(self._cfg, "warn_percent", 90, lo=10, hi=100)
        if usage is None:
            self._lbl.set_text("N/A")
            self._root.set_tooltip_text(f"Cannot read {path}")
            self._root.remove_css_class("bar-low")
            return False
        pct, used, free, total = usage
        if display == "percent":
            txt = f"{pct}%"
        elif display == "used":
            txt = f"{format_bytes_short(used)}" if self._vertical else f"{format_bytes_short(used)}/{format_bytes_short(total)}"
        else:
            txt = f"{format_bytes_short(free)}" if self._vertical else f"{format_bytes_short(free)} free"
        self._lbl.set_text(txt)
        self._root.set_tooltip_text(
            f"{path}\nUsed: {format_bytes_short(used)} / {format_bytes_short(total)} ({pct}%)\nFree: {format_bytes_short(free)}"
        )
        if pct >= warn_pct:
            self._root.add_css_class("bar-low")
        else:
            self._root.remove_css_class("bar-low")
        return False

    def _refresh_popover(self) -> None:
        if self._popover_box is None or self._destroyed or self._pop_busy:
            return
        self._pop_busy = True

        def worker():
            scheduled = False
            try:
                disks = list_mounted_disks()
                if not self._destroyed:
                    GLib.idle_add(self._apply_popover_ui, disks)
                    scheduled = True
            finally:
                if not scheduled:
                    self._pop_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_popover_ui(self, disks: list[dict]) -> bool:
        self._pop_busy = False
        if self._popover_box is None or self._destroyed:
            return False
        while child := self._popover_box.get_first_child():
            self._popover_box.remove(child)
        hdr = Gtk.Label(label="Storage & Drives")
        hdr.add_css_class("bar-popover-title")
        hdr.set_halign(Gtk.Align.START)
        self._popover_box.append(hdr)

        warn_pct = _safe_int(self._cfg, "warn_percent", 90, lo=10, hi=100)
        if not disks:
            empty = Gtk.Label(label="No mounted drives detected")
            empty.add_css_class("bar-popover-sub")
            empty.set_halign(Gtk.Align.START)
            self._popover_box.append(empty)
            return False
        for d in disks[:8]:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ml = Gtk.Label(label=d["mount"])
            ml.set_halign(Gtk.Align.START)
            ml.set_hexpand(True)
            ml.set_ellipsize(Pango.EllipsizeMode.END)
            vl = Gtk.Label(label=f"{format_bytes_short(d['used'])} / {format_bytes_short(d['total'])} ({d['pct']}%)")
            vl.set_halign(Gtk.Align.END)
            if d["pct"] >= warn_pct:
                vl.add_css_class("bar-low")
            top.append(ml)
            top.append(vl)
            row.append(top)
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.0, min(1.0, d["pct"] / 100.0)))
            row.append(bar)
            self._popover_box.append(row)
        return False


class MediaModule(BarModule):
    """MPRIS now playing indicator and popover controls via playerctl."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False

        self._btn = Gtk.MenuButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("audio-x-generic-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl.set_max_width_chars(_safe_int(cfg, "max_chars", 28, lo=10, hi=120))
        self._lbl.set_visible(not self._vertical)
        inner.append(self._lbl)
        self._btn.set_child(inner)

        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        pbox.set_size_request(240, -1)

        self._pop_title = Gtk.Label(label="Nothing Playing")
        self._pop_title.add_css_class("bar-popover-title")
        self._pop_title.set_halign(Gtk.Align.START)
        self._pop_title.set_wrap(True)
        pbox.append(self._pop_title)

        ctrls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrls.set_halign(Gtk.Align.CENTER)
        self._pop_play_btn: Gtk.Button | None = None
        for ic, arg in (
            ("media-skip-backward-symbolic", "previous"),
            ("media-playback-start-symbolic", "play-pause"),
            ("media-skip-forward-symbolic", "next"),
        ):
            b = Gtk.Button(icon_name=ic)
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            b.connect("clicked", lambda _b, a=arg: self._send_playerctl(a))
            if arg == "play-pause":
                self._pop_play_btn = b
            ctrls.append(b)
        pbox.append(ctrls)
        pop.set_child(pbox)
        self._btn.set_popover(pop)

        mid = Gtk.GestureClick.new()
        mid.set_button(2)
        mid.connect("pressed", lambda *_a: self._send_playerctl("play-pause"))
        self._btn.add_controller(mid)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", self._on_scroll)
        self._btn.add_controller(scroll)

        super().__init__(self._btn)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy > 0:
            self._send_playerctl("next")
        elif dy < 0:
            self._send_playerctl("previous")
        return True

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _send_playerctl(self, action: str) -> None:
        if not shutil.which("playerctl"):
            return
        def worker():
            _run_cmd(["playerctl", action])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        if not shutil.which("playerctl"):
            if self._cfg.get("hide_when_stopped", True):
                self._btn.set_visible(False)
            else:
                self._btn.set_visible(True)
                self._lbl.set_text("No playerctl")
                self._pop_title.set_text("Install playerctl for media controls")
                self._btn.set_tooltip_text("Install playerctl to display and control media players")
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            status = _run_cmd(["playerctl", "status"])
            if status in ("Playing", "Paused"):
                meta = _run_cmd(["playerctl", "metadata", "--format", "{{artist}} · {{title}}"])
                meta = meta.strip(" ·")
            else:
                meta = ""
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, status, meta)
                scheduled = True
        except Exception as e:
            log.debug("Media fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, status: str, meta: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        if not meta:
            if self._cfg.get("hide_when_stopped", True):
                self._btn.set_visible(False)
            else:
                self._btn.set_visible(True)
                self._icon.set_from_icon_name("audio-x-generic-symbolic")
                if self._pop_play_btn is not None:
                    self._pop_play_btn.set_icon_name("media-playback-start-symbolic")
                self._lbl.set_text("Idle")
                self._pop_title.set_text("Nothing Playing")
                self._btn.set_tooltip_text("Nothing Playing")
            return False

        self._btn.set_visible(True)
        self._icon.set_from_icon_name(
            "media-playback-start-symbolic" if status == "Playing" else "media-playback-pause-symbolic"
        )
        if self._pop_play_btn is not None:
            self._pop_play_btn.set_icon_name(
                "media-playback-pause-symbolic" if status == "Playing" else "media-playback-start-symbolic"
            )
        self._lbl.set_text(meta)
        self._pop_title.set_text(meta)
        self._btn.set_tooltip_text(f"{status}: {meta}")
        return False


class BacklightModule(BarModule):
    """Laptop display brightness indicator with scroll adjustment."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        is_vert = orientation == Gtk.Orientation.VERTICAL
        self._dev_path = self._find_device()

        self._box = Gtk.Box(orientation=orientation, spacing=2 if is_vert else 6)
        self._box.set_halign(Gtk.Align.CENTER)
        self._box.add_css_class("bar-module")
        self._icon = Gtk.Image.new_from_icon_name("display-brightness-symbolic")
        self._box.append(self._icon)
        self._lbl = Gtk.Label(label="")
        self._lbl.set_visible(bool(cfg.get("show_percent", True)))
        self._box.append(self._lbl)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", self._on_scroll)
        self._box.add_controller(scroll)

        on_click = (cfg.get("on_click") or "").strip()
        if on_click:
            _attach_click_cmd(self._box, on_click)

        super().__init__(self._box)
        self._tick()
        self.add_timer(3000, self._tick)

    def _find_device(self) -> str | None:
        return _find_backlight_device()

    def _read_pct(self) -> int | None:
        if not self._dev_path:
            return None
        try:
            with open(os.path.join(self._dev_path, "brightness"), "r", encoding="utf-8") as f:
                cur = int(f.read().strip())
            with open(os.path.join(self._dev_path, "max_brightness"), "r", encoding="utf-8") as f:
                mx = int(f.read().strip())
            if mx <= 0:
                return None
            return max(0, min(100, int(round((cur / mx) * 100))))
        except Exception:
            return None

    def _on_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy == 0 or not (shutil.which("brightnessctl") or shutil.which("light")):
            return True
        step = _safe_int(self._cfg, "step", 5, lo=1, hi=50)
        decrease = dy > 0

        def worker(s=step, d=decrease):
            _set_brightness_step(s, d)
            if not self._destroyed:
                GLib.idle_add(self._tick_once)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _tick_once(self) -> bool:
        self._tick()
        return False

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        pct = self._read_pct()
        if pct is None:
            show = not bool(self._cfg.get("hide_when_missing", True))
            self._box.set_visible(show)
            if show:
                self._lbl.set_text("N/A")
                self._box.set_tooltip_text("No backlight device detected")
            return True
        self._box.set_visible(True)
        self._lbl.set_text(f"{pct}%")
        self._box.set_tooltip_text(f"Brightness: {pct}% (scroll to adjust)")
        return True


class BluetoothModule(BarModule):
    """Bluetooth status indicator and quick power toggle via bluetoothctl."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._powered = False
        self._last_devs_sig: tuple | None = None

        self._btn = Gtk.MenuButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("bluetooth-disabled-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="Off")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl.set_max_width_chars(18)
        self._lbl.set_visible(bool(cfg.get("show_label", True)) and not self._vertical)
        inner.append(self._lbl)
        self._btn.set_child(inner)

        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        pbox.set_size_request(215, -1)

        title = Gtk.Label(label="Bluetooth")
        title.add_css_class("bar-popover-title")
        title.set_halign(Gtk.Align.START)
        pbox.append(title)

        self._pop_info = Gtk.Label(label="Checking...")
        self._pop_info.add_css_class("bar-popover-sub")
        self._pop_info.set_halign(Gtk.Align.START)
        self._pop_info.set_wrap(True)
        pbox.append(self._pop_info)

        self._toggle_btn = Gtk.Button(label="Turn On")
        self._toggle_btn.add_css_class("flat")
        self._toggle_btn.add_css_class("bar-power-action")
        self._toggle_btn.connect("clicked", lambda _b: self._toggle_power())
        pbox.append(self._toggle_btn)

        self._devs_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self._devs_sep.set_visible(False)
        pbox.append(self._devs_sep)

        self._devs_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._devs_box.set_visible(False)
        pbox.append(self._devs_box)

        bt_mgr = next((c for c in ("blueman-manager", "overskride") if shutil.which(c)), None)
        if bt_mgr:
            pbox.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            b_mgr = Gtk.Button(label="Bluetooth Manager")
            b_mgr.add_css_class("flat")
            b_mgr.add_css_class("bar-power-action")
            b_mgr.connect("clicked", lambda _b, c=bt_mgr: (pop.popdown(), _spawn_shell(c)))
            pbox.append(b_mgr)

        pop.connect("show", lambda _p: self._poll_async())
        pop.set_child(pbox)
        self._btn.set_popover(pop)

        super().__init__(self._btn)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 6, lo=3, hi=120)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _toggle_power(self) -> None:
        if not shutil.which("bluetoothctl"):
            return
        target = "off" if self._powered else "on"

        def worker():
            _run_cmd(["bluetoothctl", "power", target])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _poll_async(self) -> None:
        if self._busy:
            return
        if not shutil.which("bluetoothctl"):
            self._btn.set_visible(False)
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _toggle_device(self, mac: str, is_connected: bool) -> None:
        if not shutil.which("bluetoothctl"):
            return
        action = "disconnect" if is_connected else "connect"

        def worker():
            _run_cmd(["bluetoothctl", action, mac], timeout=6.0)
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            show_out = _run_cmd(["bluetoothctl", "show"])
            powered = "Powered: yes" in show_out
            connected_macs: set[str] = set()
            connected: list[str] = []
            paired: list[tuple[str, str, bool]] = []
            if powered:
                dev_out = _run_cmd(["bluetoothctl", "devices", "Connected"])
                for line in dev_out.splitlines():
                    parts = line.split(" ", 2)
                    if len(parts) == 3 and parts[0] == "Device":
                        connected_macs.add(parts[1].strip())
                        connected.append(parts[2].strip())
                paired_out = _run_cmd(["bluetoothctl", "devices", "Paired"])
                for line in paired_out.splitlines():
                    parts = line.split(" ", 2)
                    if len(parts) == 3 and parts[0] == "Device":
                        mac = parts[1].strip()
                        paired.append((mac, parts[2].strip(), mac in connected_macs))
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, powered, connected, paired)
                scheduled = True
        except Exception as e:
            log.debug("Bluetooth fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, powered: bool, connected: list[str], paired: list[tuple[str, str, bool]]) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        self._powered = powered
        self._btn.set_visible(True)
        if not powered:
            self._icon.set_from_icon_name("bluetooth-disabled-symbolic")
            self._lbl.set_text("Off")
            self._pop_info.set_text("Bluetooth is turned off")
            self._toggle_btn.set_label("Turn On")
            self._btn.set_tooltip_text("Bluetooth: Off")
        elif connected:
            self._icon.set_from_icon_name("bluetooth-active-symbolic")
            self._lbl.set_text(connected[0] if len(connected) == 1 else f"{len(connected)} connected")
            self._pop_info.set_text("Connected:\n" + "\n".join(connected))
            self._toggle_btn.set_label("Turn Off")
            self._btn.set_tooltip_text("Bluetooth: " + ", ".join(connected))
        else:
            self._icon.set_from_icon_name("bluetooth-symbolic")
            self._lbl.set_text("On")
            self._pop_info.set_text("Bluetooth is on (no devices connected)")
            self._toggle_btn.set_label("Turn Off")
            self._btn.set_tooltip_text("Bluetooth: On")

        show_devs = powered and bool(paired)
        devs_sig = (show_devs, tuple(paired[:6]) if show_devs else ())
        if devs_sig != self._last_devs_sig:
            self._last_devs_sig = devs_sig
            while (child := self._devs_box.get_first_child()) is not None:
                _unparent_popovers(child)
                self._devs_box.remove(child)
            self._devs_sep.set_visible(show_devs)
            self._devs_box.set_visible(show_devs)
            if show_devs:
                for mac, name, is_conn in paired[:6]:
                    b = Gtk.Button()
                    b.add_css_class("flat")
                    b.add_css_class("bar-power-action")
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    ic = Gtk.Image.new_from_icon_name("object-select-symbolic" if is_conn else "bluetooth-symbolic")
                    row.append(ic)
                    lbl = Gtk.Label(label=name)
                    lbl.set_halign(Gtk.Align.START)
                    lbl.set_ellipsize(Pango.EllipsizeMode.END)
                    lbl.set_max_width_chars(22)
                    lbl.set_hexpand(True)
                    row.append(lbl)
                    b.set_child(row)
                    b.set_tooltip_text("Click to disconnect" if is_conn else "Click to connect")
                    b.connect("clicked", lambda _b, m=mac, c=is_conn: self._toggle_device(m, c))
                    self._devs_box.append(b)
        return False


class KeyboardModule(BarModule):
    """Active keyboard layout indicator with click to switch on Hyprland, Sway, and Niri."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._wm = wm.detect_wm()
        self._busy = False

        self._btn = Gtk.Button()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        self._vertical = orientation == Gtk.Orientation.VERTICAL
        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        inner.set_halign(Gtk.Align.CENTER)
        inner.append(Gtk.Image.new_from_icon_name("input-keyboard-symbolic"))
        self._lbl = Gtk.Label(label="KB")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl.set_max_width_chars(4 if self._vertical else 18)
        inner.append(self._lbl)
        self._btn.set_child(inner)
        self._btn.connect("clicked", lambda _b: self._switch_layout())

        super().__init__(self._btn)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 3, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _switch_layout(self) -> None:
        def worker():
            if self._wm == "hyprland" and shutil.which("hyprctl"):
                _run_cmd(["hyprctl", "switchxkblayout", "all", "next"])
            elif self._wm == "sway" and shutil.which("swaymsg"):
                _run_cmd(["swaymsg", "input", "type:keyboard", "xkb_switch_layout", "next"])
            elif self._wm == "niri" and shutil.which("niri"):
                _run_cmd(["niri", "msg", "action", "switch-layout", "next"])
            elif self._wm == "qtile" and shutil.which("qtile"):
                _run_cmd(["qtile", "cmd-obj", "-o", "widget", "keyboardlayout", "-f", "next_keyboard"])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            layout = ""
            if self._wm == "hyprland" and shutil.which("hyprctl"):
                out = _run_cmd(["hyprctl", "devices", "-j"])
                try:
                    data = json.loads(out) if out else {}
                    for kb in data.get("keyboards") or []:
                        if kb.get("main") and kb.get("active_keymap"):
                            layout = str(kb["active_keymap"])
                            break
                    if not layout and (data.get("keyboards") or []):
                        layout = str(data["keyboards"][0].get("active_keymap") or "")
                except Exception:
                    pass
            elif self._wm == "sway" and shutil.which("swaymsg"):
                out = _run_cmd(["swaymsg", "-t", "get_inputs", "-r"])
                try:
                    for inp in json.loads(out) if out else []:
                        if inp.get("type") == "keyboard" and inp.get("xkb_active_layout_name"):
                            layout = str(inp["xkb_active_layout_name"])
                            break
                except Exception:
                    pass
            elif self._wm == "niri" and shutil.which("niri"):
                out = _run_cmd(["niri", "msg", "--json", "keyboard-layouts"])
                try:
                    data = json.loads(out) if out else {}
                    names = data.get("names") or []
                    idx = int(data.get("current_idx", 0))
                    if 0 <= idx < len(names):
                        layout = str(names[idx])
                except Exception:
                    pass
            elif self._wm == "qtile" and shutil.which("qtile"):
                out = _run_cmd(["qtile", "cmd-obj", "-o", "widget", "keyboardlayout", "-f", "info"])
                try:
                    data = json.loads(out) if out else {}
                    if isinstance(data, dict) and data.get("text"):
                        layout = str(data["text"]).strip()
                except Exception:
                    pass
            if not layout and shutil.which("localectl"):
                out = _run_cmd(["localectl", "status"])
                m = re.search(r"X11 Layout:\s*(\S+)", out)
                if m:
                    layout = m.group(1).strip()
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, layout)
                scheduled = True
        except Exception as e:
            log.debug("Keyboard fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, layout: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        if not layout:
            self._lbl.set_text("KB")
            self._btn.set_tooltip_text("Keyboard layout (click to switch)")
            return False
        use_short = self._vertical or bool(self._cfg.get("short_name", True))
        short = layout[:2].upper() if use_short else layout
        self._lbl.set_text(short)
        self._btn.set_tooltip_text(f"Keyboard: {layout} (click to switch)")
        return False


class CaffeineModule(BarModule):
    """Toggle idle inhibition using systemd-inhibit cleanly with zero extra deps."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._proc: subprocess.Popen | None = None
        self._syncing = False

        self._btn = Gtk.ToggleButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        is_vert = orientation == Gtk.Orientation.VERTICAL
        inner = Gtk.Box(orientation=orientation, spacing=2 if is_vert else 6)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("weather-clear-night-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="Sleep")
        self._lbl.set_visible(bool(cfg.get("show_label", False)) and not is_vert)
        inner.append(self._lbl)
        self._btn.set_child(inner)
        self._btn.set_tooltip_text("Keep Awake: Off (click to prevent screen sleep)")
        self._btn.connect("toggled", self._on_toggled)
        super().__init__(self._btn)

    def _on_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        if btn.get_active():
            self._start_inhibit()
        else:
            self._stop_inhibit()

    def _start_inhibit(self) -> None:
        self._stop_inhibit()
        if shutil.which("systemd-inhibit"):
            try:
                self._proc = subprocess.Popen(
                    ["systemd-inhibit", "--what=idle", "--who=bar-gtk", "--why=Keep Awake toggle", "sleep", "infinity"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=_clean_child_env(),
                    start_new_session=True,
                )
            except OSError:
                self._proc = None
        if self._proc is None:
            self._syncing = True
            try:
                self._btn.set_active(False)
            finally:
                self._syncing = False
            self._btn.set_tooltip_text("Keep Awake: Unavailable (systemd-inhibit failed)")
            return
        self._btn.add_css_class("bar-charging")
        self._icon.set_from_icon_name("weather-clear-symbolic")
        self._lbl.set_text("Awake")
        self._btn.set_tooltip_text("Keep Awake: On (screen sleep inhibited)")

    def _stop_inhibit(self) -> None:
        proc = self._proc
        self._proc = None
        _stop_process_group_async(proc)
        self._btn.remove_css_class("bar-charging")
        self._icon.set_from_icon_name("weather-clear-night-symbolic")
        self._lbl.set_text("Sleep")
        self._btn.set_tooltip_text("Keep Awake: Off (click to prevent screen sleep)")

    def cleanup(self) -> None:
        self._stop_inhibit()
        super().cleanup()


class BarSettingsModule(BarModule):
    """Quick button on the bar that launches the bar-gtk studio window."""

    def __init__(self, cfg: dict):
        btn = Gtk.Button()
        btn.add_css_class("bar-btn")
        btn.add_css_class("bar-module")
        btn.set_icon_name(cfg.get("icon") or "preferences-system-symbolic")
        btn.set_tooltip_text("Open bar-gtk studio")

        btn.connect("clicked", lambda _b: _launch_studio())
        super().__init__(btn)


class TilesToggleModule(BarModule):
    """One click button on the bar that toggles Wallpaper Widgets visibility."""

    def __init__(self, cfg: dict):
        btn = Gtk.Button()
        btn.add_css_class("bar-btn")
        btn.add_css_class("bar-module")
        btn.set_icon_name(cfg.get("icon") or "view-grid-symbolic")
        btn.set_tooltip_text("Toggle Wallpaper Widgets")

        def toggle(_b):
            import ipc
            threading.Thread(target=ipc.toggle_tiles_daemon, daemon=True).start()

        btn.connect("clicked", toggle)
        super().__init__(btn)


class SeparatorModule(BarModule):
    """Subtle vertical or horizontal hairline divider between modules."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation):
        sep_orient = (
            Gtk.Orientation.VERTICAL
            if orientation == Gtk.Orientation.HORIZONTAL
            else Gtk.Orientation.HORIZONTAL
        )
        sep = Gtk.Separator(orientation=sep_orient)
        sep.add_css_class("bar-separator")
        margin = _safe_int(cfg, "margin", 4, lo=0, hi=64)
        if orientation == Gtk.Orientation.HORIZONTAL:
            sep.set_margin_start(margin)
            sep.set_margin_end(margin)
            sep.set_margin_top(6)
            sep.set_margin_bottom(6)
        else:
            sep.set_margin_top(margin)
            sep.set_margin_bottom(margin)
            sep.set_margin_start(6)
            sep.set_margin_end(6)
        super().__init__(sep)


class PowerModule(BarModule):
    def __init__(self, cfg: dict):
        btn = Gtk.MenuButton()
        btn.add_css_class("bar-btn")
        btn.add_css_class("bar-module")
        btn.add_css_class("bar-power-btn")
        btn.set_icon_name(cfg.get("icon") or "system-shutdown-symbolic")
        btn.set_tooltip_text("Power Menu")

        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_size_request(185, -1)

        title = Gtk.Label(label="Power")
        title.add_css_class("bar-popover-title")
        title.set_halign(Gtk.Align.START)
        box.append(title)

        lock_cmd = (cfg.get("lock_cmd") or "").strip()
        actions = [
            ("Lock Screen", "system-lock-screen-symbolic", False, False, lambda: _spawn_shell(lock_cmd or wm.detect_default_locker())),
            ("Suspend", "media-playback-pause-symbolic", False, False, lambda: _spawn_shell("systemctl suspend")),
            ("Log Out", "system-log-out-symbolic", False, True, lambda: wm.run_logout()),
            ("Restart", "system-reboot-symbolic", True, True, lambda: _spawn_shell("systemctl reboot")),
            ("Shut Down", "system-shutdown-symbolic", True, True, lambda: _spawn_shell("systemctl poweroff")),
        ]

        armed: dict = {"lbl": None, "orig": "", "tid": None}
        self._armed = armed

        def _reset_armed(from_timeout: bool = False) -> bool:
            tid = armed["tid"]
            armed["tid"] = None
            if tid is not None and not from_timeout:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
            if armed["lbl"] is not None:
                if not self._destroyed:
                    armed["lbl"].set_text(armed["orig"])
                armed["lbl"] = None
                armed["orig"] = ""
            return False

        self._reset_armed = _reset_armed
        pop.connect("closed", lambda _p: _reset_armed(from_timeout=False))

        for label, icon, destructive, needs_confirm, fn in actions:
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            if destructive:
                b.add_css_class("destructive")
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            inner.append(Gtk.Image.new_from_icon_name(icon))
            lbl = Gtk.Label(label=label)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            inner.append(lbl)
            b.set_child(inner)

            def _run(_btn, callback=fn, confirm=needs_confirm, lwidget=lbl, orig_text=label):
                if confirm and armed["lbl"] is not lwidget:
                    _reset_armed(from_timeout=False)
                    armed["lbl"] = lwidget
                    armed["orig"] = orig_text
                    lwidget.set_text(f"Confirm {orig_text}?")
                    armed["tid"] = GLib.timeout_add(4000, lambda: _reset_armed(from_timeout=True))
                    return
                _reset_armed(from_timeout=False)
                pop.popdown()
                callback()

            b.connect("clicked", _run)
            box.append(b)

        pop.set_child(box)
        btn.set_popover(pop)
        super().__init__(btn)

    def cleanup(self) -> None:
        self._destroyed = True
        self._reset_armed(from_timeout=False)
        super().cleanup()


class SpacerModule(BarModule):
    def __init__(self, cfg: dict, orientation: Gtk.Orientation):
        box = Gtk.Box()
        expand = bool(cfg.get("expand", False))
        width = _safe_int(cfg, "width", 12, lo=2, hi=500)
        if expand:
            if orientation == Gtk.Orientation.HORIZONTAL:
                box.set_hexpand(True)
            else:
                box.set_vexpand(True)
        else:
            if orientation == Gtk.Orientation.HORIZONTAL:
                box.set_size_request(width, -1)
            else:
                box.set_size_request(-1, width)
        super().__init__(box)


class CustomWidgetModule(BarModule):
    def __init__(self, widget_def: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._def = widget_def
        self._dynamic_classes: list[str] = []
        self._busy = False

        btn = Gtk.Button()
        btn.add_css_class("bar-btn")
        btn.add_css_class("bar-module")
        wid_slug = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(widget_def.get("id") or "widget"))
        btn.add_css_class(f"widget-id-{wid_slug}")
        for cls in _clean_css_classes(widget_def.get("css_class") or ""):
            btn.add_css_class(cls)

        inner = Gtk.Box(orientation=orientation, spacing=4 if orientation == Gtk.Orientation.VERTICAL else 6)
        icon_name = (widget_def.get("icon") or "").strip()
        if icon_name:
            inner.append(Gtk.Image.new_from_icon_name(icon_name))
        self._lbl = Gtk.Label(label="...")
        self._lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl.set_max_width_chars(32)
        inner.append(self._lbl)
        btn.set_child(inner)

        if widget_def.get("tooltip"):
            btn.set_tooltip_text(str(widget_def["tooltip"]))

        def _run_action(cmd: str) -> None:
            if not cmd:
                return
            _spawn_shell(cmd)
            if not self._destroyed:
                GLib.timeout_add(350, self._poll_once)

        on_click = (widget_def.get("on_click") or "").strip()
        if on_click:
            btn.connect("clicked", lambda _b, c=on_click: _run_action(c))

        on_rclick = (widget_def.get("on_right_click") or "").strip()
        if on_rclick:
            gest = Gtk.GestureClick.new()
            gest.set_button(3)
            gest.connect("pressed", lambda *_a, c=on_rclick: _run_action(c))
            btn.add_controller(gest)

        on_sup = (widget_def.get("on_scroll_up") or "").strip()
        on_sdown = (widget_def.get("on_scroll_down") or "").strip()
        if on_sup or on_sdown:
            sc = Gtk.EventControllerScroll.new(
                Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
            )

            def _on_custom_scroll(_c, _dx: float, dy: float) -> bool:
                if dy > 0 and on_sdown:
                    _run_action(on_sdown)
                elif dy < 0 and on_sup:
                    _run_action(on_sup)
                return True

            sc.connect("scroll", _on_custom_scroll)
            btn.add_controller(sc)

        self._btn = btn
        super().__init__(btn)
        self._poll_async()
        interval = _safe_int(widget_def, "interval", 5, lo=0, hi=3600)
        if interval > 0:
            self.add_timer(interval * 1000, self._on_timer)

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        cmd = (self._def.get("command") or "").strip()
        if not cmd:
            prefix = self._def.get("prefix") or ""
            suffix = self._def.get("suffix") or ""
            text = f"{prefix}{suffix}".strip() or (self._def.get("name") or "")
            if not self._def.get("icon") or text:
                self._lbl.set_text(text)
                self._lbl.set_visible(bool(text))
            else:
                self._lbl.set_visible(False)
            return
        self._busy = True
        threading.Thread(target=self._run_shell, args=(cmd,), daemon=True).start()

    def _run_shell(self, cmd: str) -> None:
        scheduled = False
        try:
            try:
                res = subprocess.run(
                    ["/bin/sh", "-c", cmd],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                    env=_clean_child_env(),
                )
                out = (res.stdout or "").strip()
            except Exception:
                out = ""
            if not self._destroyed:
                GLib.idle_add(self._apply_output, out)
                scheduled = True
        except Exception as e:
            log.debug("CustomWidget fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_output(self, out: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        prefix = self._def.get("prefix") or ""
        suffix = self._def.get("suffix") or ""
        tooltip = self._def.get("tooltip") or ""
        new_cls = ""

        if self._def.get("json_output") and out:
            try:
                data = json.loads(out)
                if isinstance(data, dict):
                    out = str(data.get("text", ""))
                    if data.get("tooltip"):
                        tooltip = str(data["tooltip"])
                    raw_cls = data.get("class")
                    if isinstance(raw_cls, list):
                        new_cls = " ".join(str(x) for x in raw_cls)
                    elif raw_cls:
                        new_cls = str(raw_cls)
            except Exception:
                pass

        cleaned_new = _clean_css_classes(new_cls)
        if self._dynamic_classes != cleaned_new:
            for old in self._dynamic_classes:
                self._btn.remove_css_class(old)
            for cls in cleaned_new:
                self._btn.add_css_class(cls)
            self._dynamic_classes = cleaned_new

        final_txt = f"{prefix}{out}{suffix}"
        self._lbl.set_text(final_txt)
        self._lbl.set_visible(bool(final_txt) or not bool(self._def.get("icon")))
        self._btn.set_tooltip_text(tooltip or None)
        return False


class TrayModule(BarModule):
    """StatusNotifierItem system tray supporting colored and monochrome icons."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._orientation = orientation
        self._mgr = sni_tray.TrayHostManager.get_default()
        self._pending_rebuild = False

        spacing = _safe_int(cfg, "spacing", 6, lo=0, hi=32)
        self._box = Gtk.Box(orientation=orientation, spacing=spacing)
        self._box.add_css_class("bar-module")
        self._box.add_css_class("bar-tray-box")

        super().__init__(self._box)
        self._mgr.add_listener(self._on_tray_changed)
        self._rebuild()

    def _on_tray_changed(self) -> None:
        if not self._destroyed:
            self._rebuild()

    def _on_popover_closed(self) -> None:
        if not self._destroyed and self._pending_rebuild:
            self._pending_rebuild = False
            self._rebuild()

    def _rebuild(self) -> None:
        if self._destroyed:
            return
        if _has_visible_popover(self._box):
            self._pending_rebuild = True
            return
        self._pending_rebuild = False
        while (child := self._box.get_first_child()) is not None:
            _unparent_popovers(child)
            self._box.remove(child)

        items = self._mgr.get_items()
        hide_empty = bool(self._cfg.get("hide_when_empty", True))
        if not items:
            self._box.set_visible(not hide_empty)
            return

        self._box.set_visible(True)
        monochrome = str(self._cfg.get("icon_style", "color")) == "monochrome"
        icon_size = _safe_int(self._cfg, "icon_size", 18, lo=12, hi=32)

        for item in items:
            btn = Gtk.Button()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-tray-btn")
            if monochrome:
                btn.add_css_class("bar-tray-mono")

            icon_widget = item.build_icon_widget(size=icon_size, monochrome=monochrome)
            icon_widget.set_halign(Gtk.Align.CENTER)
            icon_widget.set_valign(Gtk.Align.CENTER)
            btn.set_child(icon_widget)
            btn.set_tooltip_text(item.get_tooltip_text())

            btn.connect("clicked", self._on_left_click, item)

            right_click = Gtk.GestureClick.new()
            right_click.set_button(3)
            right_click.connect("pressed", self._on_right_click, item, btn)
            btn.add_controller(right_click)

            mid_click = Gtk.GestureClick.new()
            mid_click.set_button(2)
            mid_click.connect("pressed", self._on_middle_click, item)
            btn.add_controller(mid_click)

            scroll = Gtk.EventControllerScroll.new(
                Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
            )
            scroll.connect("scroll", self._on_scroll, item)
            btn.add_controller(scroll)

            self._box.append(btn)

    def _on_left_click(self, btn: Gtk.Button, item: sni_tray.TrayItemData) -> None:
        if item.item_is_menu:
            self._mgr.open_context_menu(item, btn, on_closed=self._on_popover_closed)
        else:
            self._mgr.activate(item, anchor_widget=btn, on_closed=self._on_popover_closed)

    def _on_right_click(self, _gesture, _n, _x, _y, item: sni_tray.TrayItemData, btn: Gtk.Button) -> None:
        self._mgr.open_context_menu(item, btn, on_closed=self._on_popover_closed)

    def _on_middle_click(self, _gesture, _n, _x, _y, item: sni_tray.TrayItemData) -> None:
        self._mgr.secondary_activate(item)

    def _on_scroll(self, _ctrl, _dx: float, dy: float, item: sni_tray.TrayItemData) -> bool:
        if dy > 0:
            delta = -1
        elif dy < 0:
            delta = 1
        else:
            return True
        self._mgr.scroll(item, delta, "vertical")
        return True

    def cleanup(self) -> None:
        self._mgr.remove_listener(self._on_tray_changed)
        child = self._box.get_first_child()
        while child is not None:
            _unparent_popovers(child)
            child = child.get_next_sibling()
        super().cleanup()


_APP_ICON_CACHE: dict[str, tuple[str, object]] = {}


def _resolve_app_icon_widget(app_id: str, size: int = 18) -> Gtk.Image:
    """Resolve a desktop app icon by WM class/app_id using cached IconTheme and DesktopAppInfo lookups."""
    clean = str(app_id or "").strip()
    if clean and clean in _APP_ICON_CACHE:
        kind, val = _APP_ICON_CACHE[clean]
        img = Gtk.Image.new_from_gicon(val) if kind == "gicon" else Gtk.Image.new_from_icon_name(str(val))
        img.set_pixel_size(size)
        return img

    display = Gdk.Display.get_default()
    theme = Gtk.IconTheme.get_for_display(display) if display else None

    if clean:
        if len(_APP_ICON_CACHE) > 256:
            _APP_ICON_CACHE.clear()
        candidates = [clean, clean.lower(), clean.split(".")[-1], clean.split(".")[-1].lower()]
        if theme:
            for cand in candidates:
                if cand and theme.has_icon(cand):
                    _APP_ICON_CACHE[clean] = ("name", cand)
                    img = Gtk.Image.new_from_icon_name(cand)
                    img.set_pixel_size(size)
                    return img
        try:
            for desktop_id in (f"{clean}.desktop", f"{clean.lower()}.desktop"):
                app_info = Gio.DesktopAppInfo.new(desktop_id)
                if app_info and app_info.get_icon():
                    gicon = app_info.get_icon()
                    _APP_ICON_CACHE[clean] = ("gicon", gicon)
                    img = Gtk.Image.new_from_gicon(gicon)
                    img.set_pixel_size(size)
                    return img
            matches = Gio.DesktopAppInfo.search(clean)
            if matches and matches[0]:
                app_info = Gio.DesktopAppInfo.new(matches[0][0])
                if app_info and app_info.get_icon():
                    gicon = app_info.get_icon()
                    _APP_ICON_CACHE[clean] = ("gicon", gicon)
                    img = Gtk.Image.new_from_gicon(gicon)
                    img.set_pixel_size(size)
                    return img
        except Exception:
            pass
        _APP_ICON_CACHE[clean] = ("name", "application-x-executable-symbolic")

    img = Gtk.Image.new_from_icon_name("application-x-executable-symbolic")
    img.set_pixel_size(size)
    return img


def _detect_notification_backend() -> str | None:
    """Detect the active notification daemon, preferring whichever daemon is actually running."""
    backends = (
        ("swaync", "swaync-client", "swaync"),
        ("mako", "makoctl", "mako"),
        ("dunst", "dunstctl", "dunst"),
        ("fnott", "fnottctl", "fnott"),
    )
    if shutil.which("pgrep"):
        for proc_name, cli, name in backends:
            if shutil.which(cli) and _run_cmd(["pgrep", "-x", proc_name]):
                return name
    for _proc_name, cli, name in backends:
        if shutil.which(cli):
            return name
    return None


def _parse_mako_list_count(raw: str) -> int:
    """Count active notifications from `makoctl list -j` (JSON) or `makoctl list` (plain text)."""
    txt = (raw or "").strip()
    if not txt:
        return 0
    if txt.startswith("{") or txt.startswith("["):
        try:
            data = json.loads(txt)
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                groups = data["data"]
                if groups and isinstance(groups[0], list):
                    return sum(len(g) for g in groups if isinstance(g, list))
                return len(groups)
            if isinstance(data, list):
                return len(data)
        except Exception:
            pass
    return sum(1 for ln in txt.splitlines() if ln.strip().startswith("Notification "))


def _fetch_notification_state(backend: str | None, fallback_dnd: bool = False) -> tuple[bool, int]:
    """Return (dnd_enabled, unread_count) for swaync, mako, dunst, or fnott."""
    dnd = False
    count = 0
    if backend == "swaync":
        dnd = _run_cmd(["swaync-client", "-D"]).strip().lower() == "true"
        raw_c = _run_cmd(["swaync-client", "-c"]).strip()
        count = int(raw_c) if raw_c.isdigit() else 0
    elif backend == "mako":
        modes = _run_cmd(["makoctl", "mode"]).lower()
        dnd = "do-not-disturb" in modes or "dnd" in modes
        raw_list = _run_cmd(["makoctl", "list", "-j"]) or _run_cmd(["makoctl", "list"])
        count = _parse_mako_list_count(raw_list)
    elif backend == "dunst":
        dnd = _run_cmd(["dunstctl", "is-paused"]).strip().lower() == "true"
        raw_d = _run_cmd(["dunstctl", "count", "displayed"]).strip()
        raw_w = _run_cmd(["dunstctl", "count", "waiting"]).strip()
        count = (int(raw_d) if raw_d.isdigit() else 0) + (int(raw_w) if raw_w.isdigit() else 0)
    elif backend == "fnott":
        st = _run_cmd(["fnottctl", "status"]).strip().lower()
        if st in ("paused", "unpaused"):
            dnd = st == "paused"
        else:
            dnd = fallback_dnd
        raw_list = _run_cmd(["fnottctl", "list"])
        count = sum(1 for ln in raw_list.splitlines() if ln.strip())
    return dnd, count


def _toggle_notification_dnd(backend: str | None, currently_dnd: bool = False) -> bool:
    """Toggle Do Not Disturb on swaync, mako, dunst, or fnott; return new expected DND state."""
    if backend == "swaync":
        _run_cmd(["swaync-client", "-d", "-sw"])
    elif backend == "mako":
        _run_cmd(["makoctl", "mode", "-t", "do-not-disturb"])
    elif backend == "dunst":
        _run_cmd(["dunstctl", "set-paused", "toggle"])
    elif backend == "fnott":
        _run_cmd(["fnottctl", "unpause" if currently_dnd else "pause"])
    return not currently_dnd


class NotificationsModule(BarModule):
    """Notification center button with unread count and Do Not Disturb toggle."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._backend: str | None = None
        self._dnd = False
        self._count = 0

        self._btn = Gtk.Button()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")

        is_vert = orientation == Gtk.Orientation.VERTICAL
        inner = Gtk.Box(orientation=orientation, spacing=2 if is_vert else 5)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name("preferences-system-notifications-symbolic")
        inner.append(self._icon)
        self._lbl = Gtk.Label(label="")
        self._lbl.set_visible(False)
        inner.append(self._lbl)
        self._btn.set_child(inner)

        self._btn.connect("clicked", lambda _b: self._on_left_click())

        rclick = Gtk.GestureClick.new()
        rclick.set_button(3)
        rclick.connect("pressed", lambda *_a: self._toggle_dnd())
        self._btn.add_controller(rclick)

        mclick = Gtk.GestureClick.new()
        mclick.set_button(2)
        mclick.connect("pressed", lambda *_a: self._clear_all())
        self._btn.add_controller(mclick)

        super().__init__(self._btn)
        self._poll_async()
        interval = _safe_int(cfg, "interval", 3, lo=2, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async()
        return False

    def _on_left_click(self) -> None:
        cur_backend = self._backend

        def worker():
            backend = cur_backend or _detect_notification_backend()
            if backend == "swaync":
                _run_cmd(["swaync-client", "-t", "-sw"])
            elif backend == "mako":
                _run_cmd(["makoctl", "restore"])
            elif backend == "dunst":
                _run_cmd(["dunstctl", "history-pop"])
            elif backend == "fnott":
                _run_cmd(["fnottctl", "dismiss"])
            if backend and not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_dnd(self) -> None:
        cur_backend = self._backend
        cur_dnd = self._dnd

        def worker():
            backend = cur_backend or _detect_notification_backend()
            if not backend:
                return
            _toggle_notification_dnd(backend, cur_dnd)
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _clear_all(self) -> None:
        cur_backend = self._backend

        def worker():
            backend = cur_backend or _detect_notification_backend()
            if not backend:
                return
            if backend == "swaync":
                _run_cmd(["swaync-client", "-C"])
            elif backend == "mako":
                _run_cmd(["makoctl", "dismiss", "-a"])
            elif backend == "dunst":
                _run_cmd(["dunstctl", "close-all"])
            elif backend == "fnott":
                _run_cmd(["fnottctl", "dismiss", "all"])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True
        cur_backend = self._backend
        cur_dnd = self._dnd
        threading.Thread(target=self._fetch, args=(cur_backend, cur_dnd), daemon=True).start()

    def _fetch(self, cur_backend: str | None = None, cur_dnd: bool = False) -> None:
        scheduled = False
        try:
            backend = cur_backend or _detect_notification_backend()
            if not backend:
                if not self._destroyed:
                    GLib.idle_add(self._apply_no_backend)
                    scheduled = True
                return
            dnd, count = _fetch_notification_state(backend, fallback_dnd=cur_dnd)
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, dnd, count, backend)
                scheduled = True
        except Exception as e:
            log.debug("Notifications fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_no_backend(self) -> bool:
        self._busy = False
        if not self._destroyed:
            self._btn.set_tooltip_text("Install swaync, mako, dunst, or fnott for live notifications and Do Not Disturb")
        return False

    def _apply_ui(self, dnd: bool, count: int, backend: str | None = None) -> bool:
        self._busy = False
        if backend:
            self._backend = backend
        if self._destroyed:
            return False
        self._dnd = dnd
        self._count = count
        if dnd:
            self._icon.set_from_icon_name("notifications-disabled-symbolic")
            self._btn.add_css_class("bar-dnd-active")
        else:
            self._icon.set_from_icon_name("preferences-system-notifications-symbolic")
            self._btn.remove_css_class("bar-dnd-active")

        show_cnt = bool(self._cfg.get("show_count", True)) and count > 0
        self._lbl.set_text(str(count))
        self._lbl.set_visible(show_cnt)

        state = "Do Not Disturb" if dnd else (f"{count} unread" if count > 0 else "No unread notifications")
        self._btn.set_tooltip_text(f"Notifications: {state}\nLeft click: open · Right click: toggle DND · Middle click: clear")
        return False


class TaskbarModule(BarModule):
    """Clickable open window icons on the current workspace for dock style bars."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation, monitor_name: str | None = None):
        self._cfg = cfg
        self._orientation = orientation
        self._monitor_name = monitor_name
        self._wm = wm.detect_wm()
        self._busy = False
        self._rerun = False
        self._last_sig: tuple | None = None

        self._box = Gtk.Box(orientation=orientation, spacing=4)
        self._box.add_css_class("bar-module")
        self._box.add_css_class("bar-task-box")

        super().__init__(self._box)
        self._poll_async()
        self.add_timer(2500, self._on_timer)

    def refresh_workspaces(self) -> None:
        self._poll_async()

    def refresh_window(self) -> None:
        self._poll_async()

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._destroyed:
            return
        if self._busy:
            self._rerun = True
            return
        self._busy = True
        self._rerun = False
        cur_only = bool(self._cfg.get("current_workspace_only", True))
        threading.Thread(target=self._fetch, args=(cur_only,), daemon=True).start()

    def _fetch(self, cur_only: bool) -> None:
        scheduled = False
        try:
            wins = wm.get_open_windows(self._wm, current_workspace_only=cur_only, monitor_name=self._monitor_name)
            max_w = _safe_int(self._cfg, "max_windows", 10, lo=1, hi=24)
            wins = wins[:max_w]
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, wins)
                scheduled = True
        except Exception as e:
            log.debug("Taskbar fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, wins: list[dict]) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        if _has_visible_popover(self._box):
            return False

        sig = tuple(
            (w["id"], w["title"], w["app_id"], w["focused"], w.get("workspace", ""), bool(w.get("minimized", False)))
            for w in wins
        )
        if sig == self._last_sig:
            if self._rerun:
                self._rerun = False
                self._poll_async()
            return False
        self._last_sig = sig

        while (child := self._box.get_first_child()) is not None:
            _unparent_popovers(child)
            self._box.remove(child)

        if not wins:
            self._box.set_visible(False)
            if self._rerun:
                self._rerun = False
                self._poll_async()
            return False

        self._box.set_visible(True)
        show_titles = bool(self._cfg.get("show_titles", False)) and self._orientation == Gtk.Orientation.HORIZONTAL
        icon_size = _safe_int(self._cfg, "icon_size", 18, lo=14, hi=28)

        for w in wins:
            btn = Gtk.Button()
            btn.add_css_class("bar-btn")
            btn.add_css_class("bar-task-btn")
            if w.get("focused"):
                btn.add_css_class("active")

            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            inner.set_halign(Gtk.Align.CENTER)
            inner.set_valign(Gtk.Align.CENTER)
            ic_widget = _resolve_app_icon_widget(w.get("app_id", ""), size=icon_size)
            ic_widget.set_halign(Gtk.Align.CENTER)
            ic_widget.set_valign(Gtk.Align.CENTER)
            inner.append(ic_widget)
            if show_titles:
                lbl = Gtk.Label(label=w.get("title") or w.get("app_id") or "Window")
                lbl.set_ellipsize(Pango.EllipsizeMode.END)
                lbl.set_max_width_chars(14)
                inner.append(lbl)
            btn.set_child(inner)
            tip = w.get("title") or w.get("app_id") or "Window"
            if w.get("minimized"):
                btn.set_opacity(0.55)
                tip = f"{tip} (Minimized)"
            btn.set_tooltip_text(tip)
            btn.connect(
                "clicked",
                lambda _b, wid=w["id"], aid=w.get("app_id", ""), ttl=w.get("title", ""), grp=w.get("group", ""), ws=w.get("workspace", ""): wm.focus_window(
                    wid, self._wm, app_id=aid, title=ttl, group=grp, workspace=ws
                ),
            )
            mclick = Gtk.GestureClick.new()
            mclick.set_button(2)
            mclick.connect("pressed", self._on_middle_click, dict(w))
            btn.add_controller(mclick)
            if bool(self._cfg.get("right_click_menu", True)):
                rclick = Gtk.GestureClick.new()
                rclick.set_button(3)
                rclick.connect("pressed", self._on_right_click, dict(w), btn)
                btn.add_controller(rclick)
            self._box.append(btn)
        if self._rerun:
            self._rerun = False
            self._poll_async()
        return False

    def _on_middle_click(self, _gesture, _n, _x, _y, win_info: dict) -> None:
        if self._destroyed:
            return
        wm.window_action(
            "close",
            str(win_info.get("id", "")),
            self._wm,
            app_id=str(win_info.get("app_id", "")),
            title=str(win_info.get("title", "")),
            group=str(win_info.get("group", "")),
            pid=int(win_info.get("pid") or 0),
            workspace=str(win_info.get("workspace", "")),
        )
        tid_box: list[int] = [0]

        def _delayed_poll():
            if tid_box[0] in self._timers:
                self._timers.remove(tid_box[0])
            if not self._destroyed:
                self._poll_async()
            return False

        tid = GLib.timeout_add(180, _delayed_poll)
        tid_box[0] = tid
        self._timers.append(tid)

    def _on_right_click(self, _gesture, _n, _x, _y, win_info: dict, anchor_btn: Gtk.Button) -> None:
        if self._destroyed or not anchor_btn.get_mapped() or anchor_btn.get_root() is None:
            return
        _unparent_popovers(anchor_btn)
        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pop.set_parent(anchor_btn)
        pop.connect("closed", lambda p: GLib.idle_add(lambda pop_w=p: (pop_w.unparent(), False)[1] if pop_w.get_parent() is not None else False))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_size_request(205, -1)

        title_lbl = Gtk.Label(label=str(win_info.get("title") or win_info.get("app_id") or "Window"))
        title_lbl.add_css_class("bar-popover-title")
        title_lbl.set_halign(Gtk.Align.START)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        title_lbl.set_max_width_chars(24)
        box.append(title_lbl)

        wid = str(win_info.get("id", ""))
        aid = str(win_info.get("app_id", ""))
        ttl = str(win_info.get("title", ""))
        grp = str(win_info.get("group", ""))
        ws = str(win_info.get("workspace", ""))
        pid = int(win_info.get("pid") or 0)

        def _add_item(label: str, icon_name: str, action: str, destructive: bool = False) -> None:
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            if destructive:
                b.add_css_class("destructive")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.append(Gtk.Image.new_from_icon_name(icon_name))
            lbl = Gtk.Label(label=label)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            row.append(lbl)
            b.set_child(row)

            def _run(_btn):
                pop.popdown()
                wm.window_action(action, wid, self._wm, app_id=aid, title=ttl, group=grp, pid=pid, workspace=ws)
                tid_box: list[int] = [0]

                def _delayed_poll():
                    if tid_box[0] in self._timers:
                        self._timers.remove(tid_box[0])
                    if not self._destroyed:
                        self._poll_async()
                    return False

                tid = GLib.timeout_add(180, _delayed_poll)
                tid_box[0] = tid
                self._timers.append(tid)

            b.connect("clicked", _run)
            box.append(b)

        _add_item("Focus Window", "view-reveal-symbolic", "focus")
        _add_item("Toggle Fullscreen", "view-fullscreen-symbolic", "fullscreen")
        if self._wm in ("hyprland", "sway", "niri", "qtile"):
            _add_item("Toggle Floating", "window-restore-symbolic", "floating")

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        _add_item("Close Window", "window-close-symbolic", "close", destructive=True)
        if pid > 1:
            _add_item("Force Kill App", "process-stop-symbolic", "kill", destructive=True)

        pop.set_child(box)
        pop.popup()

    def cleanup(self) -> None:
        child = self._box.get_first_child()
        while child is not None:
            _unparent_popovers(child)
            child = child.get_next_sibling()
        super().cleanup()


class QuickSettingsModule(BarModule):
    """Minimal control center popover with sliders, 2x2 quick toggles, and power drawer."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._pending_full = False
        self._syncing = False
        self._last_vol_set = 0.0
        self._last_mic_set = 0.0
        self._last_br_set = 0.0
        self._vol = 0
        self._muted = False
        self._vol_debounce_id: int | None = None
        self._pending_vol: int | None = None
        self._mic_vol = 0
        self._mic_muted = False
        self._mic_debounce_id: int | None = None
        self._pending_mic: int | None = None
        self._br_debounce_id: int | None = None
        self._pending_br: int | None = None
        self._wifi_on = False
        self._bt_on = False
        self._dnd_on = False
        self._night_on = False
        self._night_lock = threading.Lock()
        self._inhibit_proc: subprocess.Popen | None = None
        self._backlight_dev = _find_backlight_device()
        self._iwd_dev: str | None = None
        self._dnd_backend: str | None = None
        cur_wm = wm.detect_wm()
        nl_order = ("hyprsunset", "wlsunset", "gammastep") if cur_wm == "hyprland" else ("wlsunset", "gammastep", "hyprsunset")
        self._night_backend = next((t for t in nl_order if shutil.which(t)), None)
        self._has_powerprofiles = bool(shutil.which("powerprofilesctl"))
        self._pp_btns: dict[str, Gtk.ToggleButton] = {}

        self._btn = Gtk.MenuButton()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")
        self._btn.set_tooltip_text("Quick Settings (scroll for volume, middle click to mute)")

        bar_box = Gtk.Box(orientation=orientation, spacing=6)
        bar_box.set_halign(Gtk.Align.CENTER)
        bar_box.set_valign(Gtk.Align.CENTER)
        if cfg.get("show_status_icons", True):
            self._bar_net_ic = Gtk.Image.new_from_icon_name("network-wireless-symbolic")
            self._bar_vol_ic = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
            self._bar_pwr_ic = Gtk.Image.new_from_icon_name("system-shutdown-symbolic")
            bar_box.append(self._bar_net_ic)
            bar_box.append(self._bar_vol_ic)
            bar_box.append(self._bar_pwr_ic)
        else:
            self._bar_net_ic = None
            self._bar_vol_ic = None
            bar_box.append(Gtk.Image.new_from_icon_name("emblem-system-symbolic"))
        self._btn.set_child(bar_box)

        # Popover panel
        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        self._pop = pop
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        pwidth = _safe_int(cfg, "panel_width", 310, lo=260, hi=420)
        pbox.set_size_request(pwidth, -1)

        # 1. Header Row (Title / Battery + Lock / Studio / Power drawer toggle)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._hdr_lbl = Gtk.Label(label="Quick Settings")
        self._hdr_lbl.add_css_class("bar-popover-title")
        self._hdr_lbl.set_halign(Gtk.Align.START)
        self._hdr_lbl.set_hexpand(True)
        hdr.append(self._hdr_lbl)

        self._bat_lbl = Gtk.Label(label="")
        self._bat_lbl.add_css_class("bar-popover-sub")
        self._bat_lbl.set_visible(False)
        hdr.append(self._bat_lbl)

        btn_lock = Gtk.Button(icon_name="system-lock-screen-symbolic")
        btn_lock.add_css_class("flat")
        btn_lock.add_css_class("qs-header-btn")
        btn_lock.set_tooltip_text("Lock Screen")
        btn_lock.connect("clicked", lambda _b: (pop.popdown(), _spawn_shell(wm.detect_default_locker())))
        hdr.append(btn_lock)

        btn_studio = Gtk.Button(icon_name="preferences-system-symbolic")
        btn_studio.add_css_class("flat")
        btn_studio.add_css_class("qs-header-btn")
        btn_studio.set_tooltip_text("Open bar-gtk studio")
        btn_studio.connect("clicked", lambda _b: (pop.popdown(), _launch_studio()))
        hdr.append(btn_studio)

        self._pwr_rev = Gtk.Revealer()
        self._pwr_rev.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._pwr_rev.set_reveal_child(False)
        self._pwr_btn: Gtk.ToggleButton | None = None

        if cfg.get("show_power", True):
            btn_pwr_tog = Gtk.ToggleButton(icon_name="system-shutdown-symbolic")
            btn_pwr_tog.add_css_class("flat")
            btn_pwr_tog.add_css_class("qs-header-btn")
            btn_pwr_tog.set_tooltip_text("Power Options")
            btn_pwr_tog.connect("toggled", lambda b: self._pwr_rev.set_reveal_child(b.get_active()))
            self._pwr_btn = btn_pwr_tog
            hdr.append(btn_pwr_tog)

            pwr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            pwr_box.set_homogeneous(True)
            qs_armed: dict = {"lbl": None, "orig": "", "tid": None}
            self._qs_armed = qs_armed

            def _reset_qs_armed(from_timeout: bool = False) -> bool:
                tid = qs_armed["tid"]
                qs_armed["tid"] = None
                if tid is not None and not from_timeout:
                    try:
                        GLib.source_remove(tid)
                    except Exception:
                        pass
                if qs_armed["lbl"] is not None:
                    if not self._destroyed:
                        qs_armed["lbl"].set_text(qs_armed["orig"])
                    qs_armed["lbl"] = None
                    qs_armed["orig"] = ""
                return False

            self._reset_qs_armed = _reset_qs_armed
            pop.connect("closed", lambda _p: _reset_qs_armed(from_timeout=False))

            for plbl, pic, pdes, pconfirm, pfn in (
                ("Suspend", "media-playback-pause-symbolic", False, False, lambda: _spawn_shell("systemctl suspend")),
                ("Log Out", "system-log-out-symbolic", False, True, lambda: wm.run_logout()),
                ("Restart", "system-reboot-symbolic", True, True, lambda: _spawn_shell("systemctl reboot")),
                ("Power Off", "system-shutdown-symbolic", True, True, lambda: _spawn_shell("systemctl poweroff")),
            ):
                pb = Gtk.Button()
                pb.add_css_class("flat")
                pb.add_css_class("bar-power-action")
                if pdes:
                    pb.add_css_class("destructive")
                pb.set_tooltip_text(plbl)
                pb_in = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                pb_in.set_halign(Gtk.Align.CENTER)
                pb_in.append(Gtk.Image.new_from_icon_name(pic))
                pl = Gtk.Label(label=plbl)
                pl.add_css_class("qs-sub-lbl")
                pb_in.append(pl)
                pb.set_child(pb_in)

                def _on_pwr(_b, fn=pfn, confirm=pconfirm, lwidget=pl, orig_text=plbl):
                    if confirm and qs_armed["lbl"] is not lwidget:
                        _reset_qs_armed(from_timeout=False)
                        qs_armed["lbl"] = lwidget
                        qs_armed["orig"] = orig_text
                        lwidget.set_text("Confirm?")
                        qs_armed["tid"] = GLib.timeout_add(4000, lambda: _reset_qs_armed(from_timeout=True))
                        return
                    _reset_qs_armed(from_timeout=False)
                    pop.popdown()
                    fn()

                pb.connect("clicked", _on_pwr)
                pwr_box.append(pb)
            self._pwr_rev.set_child(pwr_box)

        pbox.append(hdr)
        pbox.append(self._pwr_rev)

        # 2. Volume Slider Row
        vol_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vol_row.add_css_class("qs-slider-row")
        self._vol_mute_btn = Gtk.Button(icon_name="audio-volume-high-symbolic")
        self._vol_mute_btn.add_css_class("flat")
        self._vol_mute_btn.add_css_class("qs-header-btn")
        self._vol_mute_btn.set_tooltip_text("Mute / Unmute")
        self._vol_mute_btn.connect("clicked", lambda _b: self._toggle_mute())
        vol_row.append(self._vol_mute_btn)

        self._vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
        self._vol_scale.set_hexpand(True)
        self._vol_scale.connect("value-changed", self._on_vol_changed)
        vol_row.append(self._vol_scale)

        self._vol_lbl = Gtk.Label(label="0%")
        self._vol_lbl.add_css_class("bar-popover-sub")
        self._vol_lbl.set_width_chars(4)
        vol_row.append(self._vol_lbl)
        has_audio = _audio_backend() is not None
        self._vol_mute_btn.set_sensitive(has_audio)
        self._vol_scale.set_sensitive(has_audio)
        if not has_audio:
            self._vol_lbl.set_text("No audio")
        pbox.append(vol_row)

        # 2b. Microphone Slider Row (auto hides if no default source or disabled)
        self._mic_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._mic_row.add_css_class("qs-slider-row")
        self._mic_mute_btn = Gtk.Button(icon_name="microphone-sensitivity-high-symbolic")
        self._mic_mute_btn.add_css_class("flat")
        self._mic_mute_btn.add_css_class("qs-header-btn")
        self._mic_mute_btn.set_tooltip_text("Mute / Unmute Microphone")
        self._mic_mute_btn.connect("clicked", lambda _b: self._toggle_mic_mute())
        self._mic_row.append(self._mic_mute_btn)

        self._mic_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self._mic_scale.set_hexpand(True)
        self._mic_scale.connect("value-changed", self._on_mic_changed)
        self._mic_row.append(self._mic_scale)

        self._mic_lbl = Gtk.Label(label="0%")
        self._mic_lbl.add_css_class("bar-popover-sub")
        self._mic_lbl.set_width_chars(4)
        self._mic_row.append(self._mic_lbl)
        self._mic_row.set_visible(False)
        pbox.append(self._mic_row)

        # 3. Brightness Slider Row (auto hides on desktops)
        self._br_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._br_row.add_css_class("qs-slider-row")
        br_ic = Gtk.Image.new_from_icon_name("display-brightness-symbolic")
        br_ic.set_margin_start(6)
        br_ic.set_margin_end(6)
        self._br_row.append(br_ic)

        self._br_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 100, 1)
        self._br_scale.set_hexpand(True)
        self._br_scale.connect("value-changed", self._on_br_changed)
        self._br_row.append(self._br_scale)

        self._br_lbl = Gtk.Label(label="100%")
        self._br_lbl.add_css_class("bar-popover-sub")
        self._br_lbl.set_width_chars(4)
        self._br_row.append(self._br_lbl)
        self._br_row.set_visible(bool(cfg.get("show_brightness", True) and self._backlight_dev))
        pbox.append(self._br_row)

        # 4. 2x2 Symmetrical Quick Toggles Grid
        grid = Gtk.Grid()
        grid.set_column_homogeneous(True)
        grid.set_row_homogeneous(True)
        grid.set_column_spacing(8)
        grid.set_row_spacing(8)

        self._t_wifi, self._t_wifi_sub = self._make_qs_tile("WiFi", "Checking...", "network-wireless-symbolic", self._on_wifi_toggled)
        self._t_bt, self._t_bt_sub = self._make_qs_tile("Bluetooth", "Off", "bluetooth-symbolic", self._on_bt_toggled)
        self._t_dnd, self._t_dnd_sub = self._make_qs_tile("Do Not Disturb", "Off", "notifications-disabled-symbolic", self._on_dnd_toggled)
        self._t_awake, self._t_awake_sub = self._make_qs_tile("Keep Awake", "Off", "weather-clear-symbolic", self._on_awake_toggled)

        grid.attach(self._t_wifi, 0, 0, 1, 1)
        grid.attach(self._t_bt, 1, 0, 1, 1)
        grid.attach(self._t_dnd, 0, 1, 1, 1)
        grid.attach(self._t_awake, 1, 1, 1, 1)
        pbox.append(grid)

        # 4b. Night Light Toggle Row (auto hides if no hyprsunset/wlsunset/gammastep)
        self._t_night, self._t_night_sub = self._make_qs_tile(
            "Night Light",
            "Off",
            "night-light-symbolic",
            self._on_night_toggled,
        )
        self._t_night.set_visible(bool(cfg.get("show_night_light", True) and self._night_backend))
        pbox.append(self._t_night)

        # 4c. Power Profiles Row (auto hides if powerprofilesctl is not installed)
        self._pp_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._pp_box.set_homogeneous(True)
        for pkey, plbl, pic in (
            ("power-saver", "Saver", "power-profile-power-saver-symbolic"),
            ("balanced", "Balanced", "power-profile-balanced-symbolic"),
            ("performance", "Perf", "power-profile-performance-symbolic"),
        ):
            pb = Gtk.ToggleButton()
            pb.add_css_class("flat")
            pb.add_css_class("qs-tile-btn")
            pb_in = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            pb_in.set_halign(Gtk.Align.CENTER)
            pb_in.append(Gtk.Image.new_from_icon_name(pic))
            pb_in.append(Gtk.Label(label=plbl))
            pb.set_child(pb_in)
            pb.set_tooltip_text(f"Switch power profile to {pkey}")
            pb.connect("toggled", self._on_pp_toggled, pkey)
            self._pp_btns[pkey] = pb
            self._pp_box.append(pb)
        self._pp_box.set_visible(False)
        pbox.append(self._pp_box)

        # 5. Quick Wallpaper Widgets Toggle
        btn_wp = Gtk.Button()
        btn_wp.add_css_class("flat")
        btn_wp.add_css_class("bar-power-action")
        wp_in = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        wp_in.set_halign(Gtk.Align.CENTER)
        wp_in.append(Gtk.Image.new_from_icon_name("view-grid-symbolic"))
        wp_in.append(Gtk.Label(label="Toggle Wallpaper Widgets"))
        btn_wp.set_child(wp_in)

        def _toggle_wp(_b):
            import ipc
            threading.Thread(target=ipc.toggle_tiles_daemon, daemon=True).start()

        btn_wp.connect("clicked", _toggle_wp)
        pbox.append(btn_wp)

        def _on_pop_closed(_p):
            if self._pwr_btn is not None and self._pwr_btn.get_active():
                self._pwr_btn.set_active(False)
            self._pwr_rev.set_reveal_child(False)

        pop.connect("closed", _on_pop_closed)
        pop.connect("show", lambda _p: self._poll_async(full=True))
        pop.set_child(pbox)
        self._btn.set_popover(pop)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", self._on_bar_scroll)
        self._btn.add_controller(scroll)

        mid_click = Gtk.GestureClick.new()
        mid_click.set_button(2)
        mid_click.connect("pressed", lambda *_a: self._toggle_mute())
        self._btn.add_controller(mid_click)

        super().__init__(self._btn)
        self._poll_async(full=False)
        self.add_timer(5000, self._on_timer)

    def _make_qs_tile(self, title: str, subtitle: str, icon_name: str, callback) -> tuple[Gtk.ToggleButton, Gtk.Label]:
        btn = Gtk.ToggleButton()
        btn.add_css_class("flat")
        btn.add_css_class("qs-tile-btn")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ic = Gtk.Image.new_from_icon_name(icon_name)
        ic.set_valign(Gtk.Align.CENTER)
        row.append(ic)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        col.set_valign(Gtk.Align.CENTER)
        col.set_hexpand(True)
        t_lbl = Gtk.Label(label=title)
        t_lbl.set_halign(Gtk.Align.START)
        t_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        s_lbl = Gtk.Label(label=subtitle)
        s_lbl.add_css_class("qs-sub-lbl")
        s_lbl.set_halign(Gtk.Align.START)
        s_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        col.append(t_lbl)
        col.append(s_lbl)
        row.append(col)
        btn.set_child(row)
        btn.connect("toggled", callback)
        return btn, s_lbl

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async(full=bool(self._pop.get_visible()))
        return True

    def _on_bar_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy == 0 or not _audio_backend():
            return True
        step = _safe_int(self._cfg, "step", 5, lo=1, hi=50)
        new_vol = max(0, min(150, self._vol + (-step if dy > 0 else step)))
        self._last_vol_set = time.monotonic()
        self._vol = new_vol
        self._vol_lbl.set_text("Muted" if self._muted else f"{new_vol}%")
        self._syncing = True
        try:
            self._vol_scale.set_value(new_vol)
        finally:
            self._syncing = False
        vol_ic = "audio-volume-muted-symbolic" if (self._muted or new_vol == 0) else ("audio-volume-low-symbolic" if new_vol < 35 else ("audio-volume-medium-symbolic" if new_vol < 75 else "audio-volume-high-symbolic"))
        self._vol_mute_btn.set_icon_name(vol_ic)
        if self._bar_vol_ic is not None:
            self._bar_vol_ic.set_from_icon_name(vol_ic)
        self._pending_vol = new_vol
        if self._vol_debounce_id is None:
            self._vol_debounce_id = GLib.timeout_add(50, self._flush_vol)
        return True

    def _on_vol_changed(self, sc: Gtk.Scale) -> None:
        if self._syncing or not _audio_backend():
            return
        vol = int(round(sc.get_value()))
        self._last_vol_set = time.monotonic()
        self._vol = vol
        self._vol_lbl.set_text(f"{vol}%")
        self._pending_vol = vol
        if self._vol_debounce_id is None:
            self._vol_debounce_id = GLib.timeout_add(50, self._flush_vol)

    def _flush_vol(self) -> bool:
        self._vol_debounce_id = None
        if self._destroyed or self._pending_vol is None:
            return False
        vol = self._pending_vol
        self._pending_vol = None
        threading.Thread(
            target=lambda v=vol: _set_audio_volume_cmd("sink", v, 150),
            daemon=True,
        ).start()
        return False

    def _toggle_mute(self) -> None:
        if not _audio_backend():
            return
        self._last_vol_set = 0.0

        def worker():
            _toggle_audio_mute_cmd("sink")
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_mic_changed(self, sc: Gtk.Scale) -> None:
        if self._syncing or not _audio_backend():
            return
        vol = int(round(sc.get_value()))
        self._last_mic_set = time.monotonic()
        self._mic_vol = vol
        self._mic_lbl.set_text(f"{vol}%")
        self._pending_mic = vol
        if self._mic_debounce_id is None:
            self._mic_debounce_id = GLib.timeout_add(50, self._flush_mic)

    def _flush_mic(self) -> bool:
        self._mic_debounce_id = None
        if self._destroyed or self._pending_mic is None:
            return False
        vol = self._pending_mic
        self._pending_mic = None
        threading.Thread(
            target=lambda v=vol: _set_audio_volume_cmd("source", v, 100),
            daemon=True,
        ).start()
        return False

    def _toggle_mic_mute(self) -> None:
        if not _audio_backend():
            return
        self._last_mic_set = 0.0

        def worker():
            _toggle_audio_mute_cmd("source")
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_pp_toggled(self, btn: Gtk.ToggleButton, profile: str) -> None:
        if self._syncing or not self._has_powerprofiles:
            return
        if not btn.get_active():
            self._syncing = True
            try:
                btn.set_active(True)
            finally:
                self._syncing = False
            return
        self._syncing = True
        try:
            for k, b in self._pp_btns.items():
                if k != profile:
                    b.set_active(False)
        finally:
            self._syncing = False
        def _set_pp():
            _run_cmd(["powerprofilesctl", "set", profile])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=_set_pp, daemon=True).start()

    def _poll_once(self) -> bool:
        if not self._destroyed:
            self._poll_async(full=bool(self._pop.get_visible()))
        return False

    def _on_night_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing or not self._night_backend:
            return
        enable = btn.get_active()
        self._night_on = enable
        self._t_night_sub.set_text("4000K" if enable else "Off")
        backend = self._night_backend

        def worker():
            with self._night_lock:
                if backend == "hyprsunset" and shutil.which("hyprctl"):
                    running = bool(shutil.which("pgrep") and _run_cmd(["pgrep", "-x", "hyprsunset"]))
                    if enable:
                        if running:
                            _run_cmd(["hyprctl", "hyprsunset", "temperature", "4000"])
                            return
                    else:
                        if running:
                            try:
                                env = _clean_child_env()
                                env["LC_ALL"] = "C"
                                proc = subprocess.run(
                                    ["hyprctl", "hyprsunset", "identity"],
                                    capture_output=True,
                                    text=True,
                                    timeout=1.5,
                                    env=env,
                                )
                                if proc.returncode == 0:
                                    return
                            except Exception:
                                pass
                        if shutil.which("pkill"):
                            _run_cmd(["pkill", "-x", backend])
                        return

                if backend and shutil.which("pkill"):
                    _run_cmd(["pkill", "-x", backend])
                if enable and not self._destroyed:
                    cmd_map = {
                        "hyprsunset": ["hyprsunset", "-t", "4000"],
                        "wlsunset": ["wlsunset", "-T", "4001", "-t", "4000"],
                        "gammastep": ["gammastep", "-O", "4000"],
                    }
                    argv = cmd_map.get(backend)
                    if argv:
                        _spawn_detached_argv(argv)

        threading.Thread(target=worker, daemon=True).start()

    def _on_br_changed(self, sc: Gtk.Scale) -> None:
        if self._syncing or not (shutil.which("brightnessctl") or shutil.which("light")):
            return
        pct = int(round(sc.get_value()))
        self._last_br_set = time.monotonic()
        self._br_lbl.set_text(f"{pct}%")
        self._pending_br = pct
        if self._br_debounce_id is None:
            self._br_debounce_id = GLib.timeout_add(50, self._flush_br)

    def _flush_br(self) -> bool:
        self._br_debounce_id = None
        if self._destroyed or self._pending_br is None:
            return False
        pct = self._pending_br
        self._pending_br = None
        threading.Thread(
            target=lambda p=pct: _set_brightness_abs(p),
            daemon=True,
        ).start()
        return False

    def _on_wifi_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        target = "on" if btn.get_active() else "off"
        iwd_dev = self._iwd_dev

        def worker():
            if iwd_dev and shutil.which("iwctl"):
                _run_cmd(["iwctl", "device", iwd_dev, "set-property", "Powered", target])
            elif shutil.which("nmcli"):
                _run_cmd(["nmcli", "radio", "wifi", target])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_bt_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing or not shutil.which("bluetoothctl"):
            return
        target = "on" if btn.get_active() else "off"

        def worker():
            _run_cmd(["bluetoothctl", "power", target])
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_dnd_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        cur_backend = self._dnd_backend
        cur_dnd = self._dnd_on

        def worker():
            backend = cur_backend or _detect_notification_backend()
            if not backend:
                return
            _toggle_notification_dnd(backend, cur_dnd)
            if not self._destroyed:
                GLib.idle_add(self._poll_once)

        threading.Thread(target=worker, daemon=True).start()

    def _on_awake_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        if btn.get_active():
            self._stop_inhibit()
            if shutil.which("systemd-inhibit"):
                try:
                    self._inhibit_proc = subprocess.Popen(
                        ["systemd-inhibit", "--what=idle", "--who=bar-gtk", "--why=Quick Settings Keep Awake", "sleep", "infinity"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        env=_clean_child_env(),
                        start_new_session=True,
                    )
                except OSError:
                    self._inhibit_proc = None
            if self._inhibit_proc is None:
                self._syncing = True
                try:
                    btn.set_active(False)
                finally:
                    self._syncing = False
                self._t_awake_sub.set_text("Unavailable")
                return
            self._t_awake_sub.set_text("On")
        else:
            self._stop_inhibit()
            self._t_awake_sub.set_text("Off")

    def _stop_inhibit(self) -> None:
        proc = self._inhibit_proc
        self._inhibit_proc = None
        _stop_process_group_async(proc)

    def _poll_async(self, full: bool = True) -> None:
        if self._busy:
            if full:
                self._pending_full = True
            return
        self._busy = True
        self._pending_full = False
        cur_dnd_backend = self._dnd_backend
        cur_dnd_on = self._dnd_on
        cur_night_on = self._night_on
        threading.Thread(
            target=self._fetch,
            args=(cur_dnd_backend, cur_dnd_on, cur_night_on, full),
            daemon=True,
        ).start()

    def _fetch(
        self,
        cur_dnd_backend: str | None = None,
        cur_dnd_on: bool = False,
        cur_night_on: bool = False,
        full: bool = True,
    ) -> None:
        scheduled = False
        try:
            vol, muted = 0, False
            mic_vol, mic_muted = None, False
            has_audio = _audio_backend() is not None
            if has_audio:
                v, m = _get_audio_state("sink")
                vol = 0 if v is None else v
                muted = m
                if full and self._cfg.get("show_mic", True):
                    mv, mm = _get_audio_state("source")
                    if mv is not None:
                        mic_vol = min(100, mv)
                        mic_muted = mm

            wifi_on, net_kind, net_sub = False, "offline", "Offline"
            iwd_dev: str | None = None
            nm_ok = False
            if shutil.which("nmcli"):
                out = _run_cmd(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"])
                if out:
                    nm_ok = True
                    wifi_on = _run_cmd(["nmcli", "radio", "wifi"]).strip().lower() != "disabled"
                    for line in out.splitlines():
                        parts = [p.replace(r"\:", ":") for p in re.split(r"(?<!\\):", line)]
                        if len(parts) >= 3 and parts[1].startswith("connected"):
                            if parts[0] == "wifi":
                                net_kind, net_sub = "wifi", parts[2] or "Connected"
                                break
                            if parts[0] == "ethernet":
                                net_kind, net_sub = "wired", "Wired"
                                break
                    if net_kind == "offline":
                        net_sub = "On" if wifi_on else "Off"
            if not nm_ok:
                iwd_res = _fetch_iwctl_status()
                if iwd_res is not None:
                    iwd_dev, wifi_on, net_kind, net_sub, _det = iwd_res
                    nm_ok = True
                    if net_kind == "offline":
                        net_sub = "On" if wifi_on else "Off"
            if not nm_ok:
                for path in sorted(glob.glob("/sys/class/net/*")):
                    iface = os.path.basename(path)
                    if iface == "lo":
                        continue
                    try:
                        with open(os.path.join(path, "operstate"), "r", encoding="utf-8") as f:
                            if f.read().strip() == "up":
                                is_wifi = os.path.isdir(os.path.join(path, "wireless"))
                                net_kind = "wifi" if is_wifi else "wired"
                                net_sub = "WiFi" if is_wifi else "Wired"
                                wifi_on = is_wifi
                                break
                    except OSError:
                        continue

            if not full:
                if not self._destroyed:
                    GLib.idle_add(self._apply_bar_ui, vol, muted, wifi_on, net_kind, iwd_dev, has_audio)
                    scheduled = True
                return

            br_pct = None
            if self._backlight_dev:
                try:
                    with open(os.path.join(self._backlight_dev, "brightness"), "r", encoding="utf-8") as f:
                        cur = int(f.read().strip())
                    with open(os.path.join(self._backlight_dev, "max_brightness"), "r", encoding="utf-8") as f:
                        mx = int(f.read().strip())
                    if mx > 0:
                        br_pct = max(5, min(100, int(round((cur / mx) * 100))))
                except Exception:
                    pass

            bt_on, bt_sub = False, "Off"
            if shutil.which("bluetoothctl"):
                bt_on = "Powered: yes" in _run_cmd(["bluetoothctl", "show"])
                if bt_on:
                    devs = [
                        parts[2].strip()
                        for ln in _run_cmd(["bluetoothctl", "devices", "Connected"]).splitlines()
                        if len(parts := ln.split(" ", 2)) == 3 and parts[0] == "Device"
                    ]
                    bt_sub = devs[0] if len(devs) == 1 else (f"{len(devs)} connected" if devs else "On")

            dnd_backend = cur_dnd_backend or _detect_notification_backend()
            dnd_on, _dnd_cnt = _fetch_notification_state(dnd_backend, fallback_dnd=cur_dnd_on)

            bat_txt = ""
            for base in sorted(glob.glob("/sys/class/power_supply/BAT*")):
                try:
                    with open(os.path.join(base, "capacity"), "r", encoding="utf-8") as f:
                        bat_txt = f"{int(f.read().strip())}%"
                    break
                except Exception:
                    continue

            cur_pp = ""
            avail_pp: set[str] = set()
            if self._has_powerprofiles and self._cfg.get("show_power_profiles", True):
                cur_pp = _run_cmd(["powerprofilesctl", "get"]).strip()
                plist = _run_cmd(["powerprofilesctl", "list"])
                for pkey in ("power-saver", "balanced", "performance"):
                    if f"{pkey}:" in plist:
                        avail_pp.add(pkey)

            night_active = cur_night_on
            if self._night_backend and self._cfg.get("show_night_light", True) and shutil.which("pgrep"):
                running = bool(_run_cmd(["pgrep", "-x", self._night_backend]))
                if running and self._night_backend == "hyprsunset" and shutil.which("hyprctl"):
                    temp_out = _run_cmd(["hyprctl", "hyprsunset", "temperature"]).strip()
                    if temp_out.isdigit():
                        night_active = int(temp_out) < 6000
                    elif "identity" in temp_out.lower():
                        night_active = False
                    else:
                        night_active = True
                else:
                    night_active = running

            if not self._destroyed:
                GLib.idle_add(
                    self._apply_ui,
                    vol,
                    muted,
                    mic_vol,
                    mic_muted,
                    br_pct,
                    wifi_on,
                    net_kind,
                    net_sub,
                    bt_on,
                    bt_sub,
                    dnd_on,
                    bat_txt,
                    cur_pp,
                    avail_pp,
                    night_active,
                    iwd_dev,
                    dnd_backend,
                    has_audio,
                )
                scheduled = True
        except Exception as e:
            log.debug("QuickSettings fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_bar_ui(
        self,
        vol: int,
        muted: bool,
        wifi_on: bool,
        net_kind: str,
        iwd_dev: str | None = None,
        has_audio: bool = True,
    ) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        self._iwd_dev = iwd_dev
        self._wifi_on = wifi_on
        self._syncing = True
        try:
            self._vol_mute_btn.set_sensitive(has_audio)
            self._vol_scale.set_sensitive(has_audio)
            if not has_audio:
                self._vol, self._muted = 0, False
                self._vol_mute_btn.set_icon_name("audio-volume-muted-symbolic")
                if self._bar_vol_ic is not None:
                    self._bar_vol_ic.set_from_icon_name("audio-volume-muted-symbolic")
                self._btn.remove_css_class("bar-muted")
                self._vol_scale.set_value(0)
                self._vol_lbl.set_text("No audio")
            else:
                self._vol, self._muted = vol, muted
                vol_ic = "audio-volume-muted-symbolic" if (muted or vol == 0) else ("audio-volume-low-symbolic" if vol < 35 else ("audio-volume-medium-symbolic" if vol < 75 else "audio-volume-high-symbolic"))
                self._vol_mute_btn.set_icon_name(vol_ic)
                if self._bar_vol_ic is not None:
                    self._bar_vol_ic.set_from_icon_name(vol_ic)
                if muted:
                    self._btn.add_css_class("bar-muted")
                else:
                    self._btn.remove_css_class("bar-muted")
                if time.monotonic() - self._last_vol_set >= 0.8:
                    self._vol_scale.set_value(vol)
                    self._vol_lbl.set_text("Muted" if muted else f"{vol}%")

            net_ic = "network-wireless-symbolic" if net_kind == "wifi" else ("network-wired-symbolic" if net_kind == "wired" else "network-offline-symbolic")
            if self._bar_net_ic is not None:
                self._bar_net_ic.set_from_icon_name(net_ic)
        finally:
            self._syncing = False
        if self._pending_full:
            self._pending_full = False
            self._poll_async(full=True)
        return False

    def _apply_ui(
        self,
        vol,
        muted,
        mic_vol,
        mic_muted,
        br_pct,
        wifi_on,
        net_kind,
        net_sub,
        bt_on,
        bt_sub,
        dnd_on,
        bat_txt,
        cur_pp,
        avail_pp,
        night_active,
        iwd_dev=None,
        dnd_backend=None,
        has_audio: bool = True,
    ) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        self._iwd_dev = iwd_dev
        if dnd_backend:
            self._dnd_backend = dnd_backend
        self._syncing = True
        try:
            self._vol_mute_btn.set_sensitive(has_audio)
            self._vol_scale.set_sensitive(has_audio)
            if not has_audio:
                self._vol, self._muted = 0, False
                self._vol_mute_btn.set_icon_name("audio-volume-muted-symbolic")
                if self._bar_vol_ic is not None:
                    self._bar_vol_ic.set_from_icon_name("audio-volume-muted-symbolic")
                self._btn.remove_css_class("bar-muted")
                self._vol_scale.set_value(0)
                self._vol_lbl.set_text("No audio")
            else:
                self._vol, self._muted = vol, muted
                vol_ic = "audio-volume-muted-symbolic" if (muted or vol == 0) else ("audio-volume-low-symbolic" if vol < 35 else ("audio-volume-medium-symbolic" if vol < 75 else "audio-volume-high-symbolic"))
                self._vol_mute_btn.set_icon_name(vol_ic)
                if self._bar_vol_ic is not None:
                    self._bar_vol_ic.set_from_icon_name(vol_ic)
                if muted:
                    self._btn.add_css_class("bar-muted")
                else:
                    self._btn.remove_css_class("bar-muted")
                if time.monotonic() - self._last_vol_set >= 0.8:
                    self._vol_scale.set_value(vol)
                    self._vol_lbl.set_text("Muted" if muted else f"{vol}%")

            if mic_vol is not None and self._cfg.get("show_mic", True):
                self._mic_row.set_visible(True)
                self._mic_vol, self._mic_muted = mic_vol, mic_muted
                mic_ic = "microphone-sensitivity-muted-symbolic" if (mic_muted or mic_vol == 0) else "microphone-sensitivity-high-symbolic"
                self._mic_mute_btn.set_icon_name(mic_ic)
                if time.monotonic() - self._last_mic_set >= 0.8:
                    self._mic_scale.set_value(mic_vol)
                    self._mic_lbl.set_text("Muted" if mic_muted else f"{mic_vol}%")
            else:
                self._mic_row.set_visible(False)

            if br_pct is not None and self._cfg.get("show_brightness", True):
                self._br_row.set_visible(True)
                if time.monotonic() - self._last_br_set >= 0.8:
                    self._br_scale.set_value(br_pct)
                    self._br_lbl.set_text(f"{br_pct}%")
            else:
                self._br_row.set_visible(False)

            net_ic = "network-wireless-symbolic" if net_kind == "wifi" else ("network-wired-symbolic" if net_kind == "wired" else "network-offline-symbolic")
            if self._bar_net_ic is not None:
                self._bar_net_ic.set_from_icon_name(net_ic)

            has_wifi_cli = bool(shutil.which("nmcli") or shutil.which("iwctl"))
            self._wifi_on = wifi_on
            self._t_wifi.set_active(wifi_on)
            self._t_wifi_sub.set_text(net_sub if has_wifi_cli else "Unavailable")
            self._t_wifi.set_sensitive(has_wifi_cli)

            has_bt_cli = bool(shutil.which("bluetoothctl"))
            self._bt_on = bt_on
            self._t_bt.set_active(bt_on)
            self._t_bt_sub.set_text(bt_sub if has_bt_cli else "Unavailable")
            self._t_bt.set_sensitive(has_bt_cli)

            self._dnd_on = dnd_on
            self._t_dnd.set_active(dnd_on)
            self._t_dnd_sub.set_text("On" if dnd_on else ("Off" if self._dnd_backend else "No daemon"))
            self._t_dnd.set_sensitive(self._dnd_backend is not None)

            if self._night_backend and self._cfg.get("show_night_light", True):
                self._t_night.set_visible(True)
                self._night_on = night_active
                self._t_night.set_active(night_active)
                self._t_night_sub.set_text("4000K" if night_active else "Off")
            else:
                self._t_night.set_visible(False)

            if avail_pp and self._cfg.get("show_power_profiles", True):
                self._pp_box.set_visible(True)
                for pkey, pb in self._pp_btns.items():
                    pb.set_visible(pkey in avail_pp)
                    pb.set_active(pkey == cur_pp)
            else:
                self._pp_box.set_visible(False)

            if bat_txt:
                self._bat_lbl.set_text(bat_txt)
                self._bat_lbl.set_visible(True)
            else:
                self._bat_lbl.set_visible(False)
        finally:
            self._syncing = False
        if self._pending_full:
            self._pending_full = False
            self._poll_async(full=True)
        return False

    def cleanup(self) -> None:
        self._destroyed = True
        reset_fn = getattr(self, "_reset_qs_armed", None)
        if callable(reset_fn):
            reset_fn(from_timeout=False)
        for attr in ("_vol_debounce_id", "_mic_debounce_id", "_br_debounce_id"):
            tid = getattr(self, attr, None)
            if tid is not None:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._stop_inhibit()
        super().cleanup()


class _SingleMetricBarModule(BarModule):
    """Shared lightweight clickable bar pill for standalone CPU/GPU/RAM telemetry modules."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation, icon_name: str, initial_text: str, default_tooltip: str):
        self._cfg = cfg
        self._vertical = orientation == Gtk.Orientation.VERTICAL
        self._busy = False
        self._btn = Gtk.Button()
        self._btn.add_css_class("bar-btn")
        self._btn.add_css_class("bar-module")
        inner = Gtk.Box(orientation=orientation, spacing=2 if self._vertical else 6)
        inner.set_halign(Gtk.Align.CENTER)
        self._icon = Gtk.Image.new_from_icon_name(icon_name)
        inner.append(self._icon)
        self._lbl = Gtk.Label(label=initial_text)
        self._lbl.set_justify(Gtk.Justification.CENTER if self._vertical else Gtk.Justification.LEFT)
        inner.append(self._lbl)
        self._btn.set_child(inner)
        self._btn.set_tooltip_text(default_tooltip)
        self._btn.connect("clicked", self._on_clicked)
        super().__init__(self._btn)

    def _on_clicked(self, _btn) -> None:
        cmd = (self._cfg.get("on_click") or "").strip() or _detect_default_sysmon()
        if cmd:
            _spawn_shell(cmd)


class CpuUsageModule(_SingleMetricBarModule):
    """Standalone live CPU usage percentage module from /proc/stat."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        self._prev_idle = 0
        self._prev_total = 0
        super().__init__(cfg, orientation, "system-run-symbolic", "CPU 0%", "CPU Usage")
        self._tick()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._tick)

    def _read_cpu(self) -> int:
        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                parts = f.readline().split()
            nums = [int(x) for x in parts[1:9]]
            idle = nums[3] + nums[4]
            total = sum(nums)
            if self._prev_total == 0:
                self._prev_idle = idle
                self._prev_total = total
                return 0
            di = idle - self._prev_idle
            dt = total - self._prev_total
            self._prev_idle = idle
            self._prev_total = total
            return max(0, min(100, int(round((1.0 - di / dt) * 100)))) if dt > 0 else 0
        except Exception:
            return 0

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        cpu = self._read_cpu()
        self._lbl.set_text(f"{cpu}%" if self._vertical else f"CPU {cpu}%")
        self._btn.set_tooltip_text(f"CPU Usage: {cpu}%")
        return True


class CpuSpeedModule(_SingleMetricBarModule):
    """Standalone live CPU clock speed module."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        init_txt = "..." if orientation == Gtk.Orientation.VERTICAL else "CPU ..."
        super().__init__(cfg, orientation, "power-profile-performance-symbolic", init_txt, "CPU Speed")
        self._poll_async()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True

        def worker():
            scheduled = False
            try:
                cur, mx = read_cpu_freq_mhz()
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, cur, mx)
                    scheduled = True
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, cur: float | None, mx: float | None) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        unit = str(self._cfg.get("unit", "GHz"))
        if cur is not None:
            txt = format_freq(cur, unit)
            self._lbl.set_text(txt.replace(" ", "\n") if self._vertical else f"CPU {txt}")
            max_txt = f" / {format_freq(mx, unit)}" if mx else ""
            self._btn.set_tooltip_text(f"CPU Speed: {txt}{max_txt}")
        else:
            self._lbl.set_text("N/A" if self._vertical else "CPU N/A")
            self._btn.set_tooltip_text("CPU frequency unavailable")
        return False


class GpuUsageModule(_SingleMetricBarModule):
    """Standalone live GPU utilization percentage module."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        init_txt = "..." if orientation == Gtk.Orientation.VERTICAL else "GPU ..."
        super().__init__(cfg, orientation, "video-display-symbolic", init_txt, "GPU Usage")
        self._poll_async()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True

        def worker():
            scheduled = False
            try:
                _cur, _mx, util = read_gpu_freq_mhz()
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, util)
                    scheduled = True
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, util: int | None) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        if util is not None:
            self._lbl.set_text(f"{util}%" if self._vertical else f"GPU {util}%")
            self._btn.set_tooltip_text(f"GPU Usage: {util}%")
        else:
            self._lbl.set_text("N/A" if self._vertical else "GPU N/A")
            self._btn.set_tooltip_text("GPU usage unavailable")
        return False


class GpuSpeedModule(_SingleMetricBarModule):
    """Standalone live GPU clock speed module."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        init_txt = "..." if orientation == Gtk.Orientation.VERTICAL else "GPU ..."
        super().__init__(cfg, orientation, "power-profile-performance-symbolic", init_txt, "GPU Speed")
        self._poll_async()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._on_timer)

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        self._busy = True

        def worker():
            scheduled = False
            try:
                cur, mx, _util = read_gpu_freq_mhz()
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, cur, mx)
                    scheduled = True
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, cur: float | None, mx: float | None) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        unit = str(self._cfg.get("unit", "MHz"))
        if cur is not None:
            txt = format_freq(cur, unit)
            self._lbl.set_text(txt.replace(" ", "\n") if self._vertical else f"GPU {txt}")
            max_txt = f" / {format_freq(mx, unit)}" if mx else ""
            self._btn.set_tooltip_text(f"GPU Speed: {txt}{max_txt}")
        else:
            self._lbl.set_text("N/A" if self._vertical else "GPU N/A")
            self._btn.set_tooltip_text("GPU clock speed unavailable")
        return False


class RamUsageModule(_SingleMetricBarModule):
    """Standalone live RAM usage module from /proc/meminfo."""

    def __init__(self, cfg: dict, orientation: Gtk.Orientation = Gtk.Orientation.HORIZONTAL):
        super().__init__(cfg, orientation, "drive-harddisk-symbolic", "RAM 0%", "RAM Usage")
        self._tick()
        interval = _safe_int(cfg, "interval", 2, lo=1, hi=60)
        self.add_timer(interval * 1000, self._tick)

    def _read_ram(self) -> tuple[int, float, float]:
        try:
            info = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.strip().split()[0])
            tot = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            if tot <= 0:
                return 0, 0.0, 0.0
            used = max(0, tot - avail)
            return int(round((used / tot) * 100)), used / (1024 * 1024), tot / (1024 * 1024)
        except Exception:
            return 0, 0.0, 0.0

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        pct, used_g, tot_g = self._read_ram()
        disp = str(self._cfg.get("display", "percent")).lower()
        if disp == "used":
            short = f"{used_g:.1f}G"
            self._lbl.set_text(short if self._vertical else f"RAM {used_g:.1f}/{tot_g:.0f}G")
        else:
            self._lbl.set_text(f"{pct}%" if self._vertical else f"RAM {pct}%")
        self._btn.set_tooltip_text(f"RAM Usage: {used_g:.1f} / {tot_g:.1f} GiB ({pct}%)")
        return True


def build_module(
    entry: dict,
    full_cfg: dict,
    orientation: Gtk.Orientation,
    monitor_name: str | None = None,
) -> BarModule | None:
    mtype = str(entry.get("type", ""))
    mcfg = entry.get("config") or {}

    if mtype == "launcher":
        return LauncherModule(mcfg, orientation)
    if mtype == "workspaces":
        return WorkspacesModule(mcfg, orientation, monitor_name)
    if mtype == "window":
        return ActiveWindowModule(mcfg, orientation)
    if mtype == "clock":
        return ClockModule(mcfg, orientation)
    if mtype == "audio":
        return AudioModule(mcfg, orientation)
    if mtype == "network":
        return NetworkModule(mcfg, orientation)
    if mtype == "battery":
        return BatteryModule(mcfg, orientation)
    if mtype == "telemetry":
        return TelemetryModule(mcfg, orientation)
    if mtype == "cpu_usage":
        return CpuUsageModule(mcfg, orientation)
    if mtype == "cpu_speed":
        return CpuSpeedModule(mcfg, orientation)
    if mtype == "gpu_usage":
        return GpuUsageModule(mcfg, orientation)
    if mtype == "gpu_speed":
        return GpuSpeedModule(mcfg, orientation)
    if mtype == "ram_usage":
        return RamUsageModule(mcfg, orientation)
    if mtype == "temperature":
        return TemperatureModule(mcfg, orientation)
    if mtype == "disk":
        return DiskModule(mcfg, orientation)
    if mtype == "media":
        return MediaModule(mcfg, orientation)
    if mtype == "backlight":
        return BacklightModule(mcfg, orientation)
    if mtype == "bluetooth":
        return BluetoothModule(mcfg, orientation)
    if mtype == "keyboard":
        return KeyboardModule(mcfg, orientation)
    if mtype == "caffeine":
        return CaffeineModule(mcfg, orientation)
    if mtype == "tray":
        return TrayModule(mcfg, orientation)
    if mtype == "notifications":
        return NotificationsModule(mcfg, orientation)
    if mtype == "taskbar":
        return TaskbarModule(mcfg, orientation, monitor_name)
    if mtype == "bar_settings":
        return BarSettingsModule(mcfg)
    if mtype == "tiles_toggle":
        return TilesToggleModule(mcfg)
    if mtype == "quick_settings":
        return QuickSettingsModule(mcfg, orientation)
    if mtype == "separator":
        return SeparatorModule(mcfg, orientation)
    if mtype == "power":
        return PowerModule(mcfg)
    if mtype == "spacer":
        return SpacerModule(mcfg, orientation)
    if mtype.startswith("custom:"):
        wid = mtype.split(":", 1)[1]
        wdef = get_custom_widget_by_id(full_cfg, wid)
        if wdef:
            return CustomWidgetModule(wdef, orientation)
    return None
