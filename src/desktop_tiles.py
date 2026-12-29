"""Desktop Live Tile renderers for bar-gtk Wayland layer shell surfaces."""
import glob
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from gi.repository import GLib, Gtk, Pango

import bar_modules
from bar_modules import (
    _clean_child_env,
    _run_cmd,
    _spawn_shell,
    format_bytes_short,
    format_freq,
    format_temp,
    list_mounted_disks,
    read_cpu_freq_mhz,
    read_cpu_temp,
    read_disk_usage,
    read_gpu_freq_mhz,
    read_gpu_temp,
)
from constants import MODULE_CATALOG

log = logging.getLogger(__name__)


def _bar_level_class(frac: float) -> str:
    if frac < 0.5:
        return "low"
    if frac < 0.8:
        return "medium"
    return "high"


class DesktopTile:
    """Base wrapper for a desktop Live Tile with timer cleanup."""

    def __init__(self, tile_cfg: dict, widget: Gtk.Widget):
        self.tile_cfg = tile_cfg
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


def _make_tile_card(tile_cfg: dict, clickable: bool = False) -> Gtk.Box:
    shape = str(tile_cfg.get("shape", "square")).lower()
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6 if shape in ("circle", "pill") else 8)
    card.add_css_class("tile-card")
    card.add_css_class(f"shape-{shape}")
    tile_id = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(tile_cfg.get("id") or "tile"))
    card.add_css_class(f"tile-id-{tile_id}")
    if clickable:
        card.add_css_class("clickable")
    w = max(80, int(tile_cfg.get("width", 180)))
    h = max(64, int(tile_cfg.get("height", 180)))
    if shape == "circle":
        side = max(80, w)
        w, h = side, side
        card.set_valign(Gtk.Align.CENTER)
    card.set_overflow(Gtk.Overflow.HIDDEN)
    card.set_size_request(w, h)
    return card


def _resolve_tile_align(tile_cfg: dict) -> tuple[Gtk.Align, float]:
    """Resolve widget text alignment to (Gtk.Align, xalign)."""
    ta = str(tile_cfg.get("text_align", "auto")).lower()
    if ta == "center":
        return Gtk.Align.CENTER, 0.5
    if ta == "right":
        return Gtk.Align.END, 1.0
    if ta == "left":
        return Gtk.Align.START, 0.0
    is_round = str(tile_cfg.get("shape", "")).lower() in ("circle", "pill")
    return (Gtk.Align.CENTER, 0.5) if is_round else (Gtk.Align.START, 0.0)


def _tile_show_title(tile_cfg: dict) -> bool:
    return bool(tile_cfg.get("show_title", True))


def _make_tile_header(title: str, icon_name: str, align: Gtk.Align = Gtk.Align.START) -> Gtk.Box:
    centered = align == Gtk.Align.CENTER
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6 if centered else 8)
    row.set_valign(Gtk.Align.START)
    if align != Gtk.Align.START:
        row.set_halign(align)
    if icon_name:
        ic = Gtk.Image.new_from_icon_name(icon_name)
        ic.add_css_class("tile-icon")
        ic.set_valign(Gtk.Align.CENTER)
        row.append(ic)
    lbl = Gtk.Label(label=title)
    lbl.add_css_class("tile-header")
    lbl.set_halign(align)
    lbl.set_xalign(0.5 if centered else (1.0 if align == Gtk.Align.END else 0.0))
    lbl.set_single_line_mode(True)
    lbl.set_wrap(False)
    lbl.set_hexpand(align == Gtk.Align.START)
    row.append(lbl)
    return row


class ClockTile(DesktopTile):
    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"
        align, xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)

        self._time_lbl = Gtk.Label()
        self._time_lbl.add_css_class("tile-hero-value")
        self._time_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._date_lbl = Gtk.Label()
        self._date_lbl.add_css_class("tile-subtitle")
        self._date_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._date_lbl.set_visible(bool(self._cfg.get("show_date", True)))

        show_title = _tile_show_title(tile_cfg)
        if is_pill:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.set_vexpand(True)
            row.set_valign(Gtk.Align.CENTER)
            row.set_halign(Gtk.Align.CENTER)

            self._time_lbl.set_halign(Gtk.Align.CENTER)
            self._time_lbl.set_valign(Gtk.Align.CENTER)
            self._time_lbl.set_xalign(0.5)
            row.append(self._time_lbl)

            show_date = bool(self._cfg.get("show_date", True))
            if show_title or show_date:
                info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                info.set_valign(Gtk.Align.CENTER)
                info.set_halign(Gtk.Align.START)
                if show_title:
                    info.append(_make_tile_header(tile_cfg.get("title") or "Clock", "preferences-system-time-symbolic", align=Gtk.Align.START))
                self._date_lbl.set_halign(Gtk.Align.START)
                self._date_lbl.set_xalign(0.0)
                info.append(self._date_lbl)
                row.append(info)
            card.append(row)
        else:
            if show_title:
                card.append(_make_tile_header(tile_cfg.get("title") or "Clock", "preferences-system-time-symbolic", align=align))
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)
            mid.set_halign(align)

            self._time_lbl.set_halign(align)
            self._time_lbl.set_xalign(xalign)
            mid.append(self._time_lbl)

            self._date_lbl.set_halign(align)
            self._date_lbl.set_xalign(xalign)
            mid.append(self._date_lbl)
            card.append(mid)

        self._last_time = ""
        self._last_date = ""
        super().__init__(tile_cfg, card)
        self._tick()
        self.add_timer(1000, self._tick)

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        if self._cfg.get("format_12h", False):
            tfmt = "%I:%M:%S %p" if self._cfg.get("show_seconds") else "%I:%M %p"
        else:
            tfmt = "%H:%M:%S" if self._cfg.get("show_seconds") else "%H:%M"
        t_txt = time.strftime(tfmt)
        if t_txt != self._last_time:
            self._last_time = t_txt
            self._time_lbl.set_text(t_txt)
        d_txt = time.strftime("%A, %B %d")
        if d_txt != self._last_date:
            self._last_date = d_txt
            self._date_lbl.set_text(d_txt)
        return True


class SystemTile(DesktopTile):
    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._prev_idle = 0
        self._prev_total = 0
        self._is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"

        align, _xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)
        if _tile_show_title(tile_cfg):
            card.append(_make_tile_header(tile_cfg.get("title") or "System", "utilities-system-monitor-symbolic", align=align))

        metrics = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL if self._is_pill else Gtk.Orientation.VERTICAL,
            spacing=12 if self._is_pill else 10,
        )
        metrics.set_vexpand(True)
        metrics.set_valign(Gtk.Align.CENTER)
        if self._is_pill:
            metrics.set_homogeneous(True)

        self._cpu_lbl, self._cpu_bar, cpu_box = self._make_metric_row("CPU")
        cpu_box.set_visible(bool(self._cfg.get("show_cpu", True)))
        if self._is_pill:
            cpu_box.set_hexpand(True)
            cpu_box.set_valign(Gtk.Align.CENTER)
        metrics.append(cpu_box)

        self._ram_lbl, self._ram_bar, ram_box = self._make_metric_row("RAM" if self._is_pill else "Memory")
        ram_box.set_visible(bool(self._cfg.get("show_ram", True)))
        if self._is_pill:
            ram_box.set_hexpand(True)
            ram_box.set_valign(Gtk.Align.CENTER)
        metrics.append(ram_box)

        self._bat_lbl, self._bat_bar, self._bat_box = self._make_metric_row("BAT" if self._is_pill else "Battery")
        self._bat_box.set_visible(False)
        if self._is_pill:
            self._bat_box.set_hexpand(True)
            self._bat_box.set_valign(Gtk.Align.CENTER)
        metrics.append(self._bat_box)

        card.append(metrics)
        super().__init__(tile_cfg, card)
        self._tick()
        interval = max(1, int(self._cfg.get("interval", 2)))
        self.add_timer(interval * 1000, self._tick)

    def _make_metric_row(self, name: str) -> tuple[Gtk.Label, Gtk.ProgressBar, Gtk.Box]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        n = Gtk.Label(label=name)
        n.add_css_class("tile-metric-lbl")
        n.set_halign(Gtk.Align.START)
        n.set_hexpand(True)
        val = Gtk.Label(label="0%")
        val.add_css_class("tile-metric-lbl")
        val.set_halign(Gtk.Align.END)
        val.set_ellipsize(Pango.EllipsizeMode.END)
        top.append(n)
        top.append(val)
        box.append(top)

        bar = Gtk.ProgressBar()
        bar.add_css_class("tile-bar")
        bar.set_fraction(0.0)
        box.append(bar)
        return val, bar, box

    def _set_bar(self, bar: Gtk.ProgressBar, frac: float) -> None:
        clamped = max(0.0, min(1.0, frac))
        bar.set_fraction(clamped)
        for cls in ("low", "medium", "high"):
            bar.remove_css_class(cls)
        bar.add_css_class(_bar_level_class(clamped))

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

    def _read_battery(self) -> int | None:
        for base in sorted(glob.glob("/sys/class/power_supply/BAT*")):
            try:
                with open(os.path.join(base, "capacity"), "r", encoding="utf-8") as f:
                    return max(0, min(100, int(f.read().strip())))
            except Exception:
                continue
        return None

    def _tick(self) -> bool:
        if self._destroyed:
            return False
        if self._cfg.get("show_cpu", True):
            cpu = self._read_cpu()
            self._cpu_lbl.set_text(f"{cpu}%")
            self._set_bar(self._cpu_bar, cpu / 100.0)
        if self._cfg.get("show_ram", True):
            pct, used, tot = self._read_ram()
            self._ram_lbl.set_text(f"{pct}%" if self._is_pill else f"{used:.1f} / {tot:.0f} GiB ({pct}%)")
            self._set_bar(self._ram_bar, pct / 100.0)
        if self._cfg.get("show_battery", True):
            bat = self._read_battery()
            if bat is not None:
                self._bat_box.set_visible(True)
                self._bat_lbl.set_text(f"{bat}%")
                self._set_bar(self._bat_bar, bat / 100.0)
            else:
                self._bat_box.set_visible(False)
        return True


class MediaTile(DesktopTile):
    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        self._has_playerctl = bool(shutil.which("playerctl"))
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"

        align, xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)

        self._title_lbl = Gtk.Label(label="Nothing Playing")
        self._title_lbl.add_css_class("tile-big-value")
        self._title_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._artist_lbl = Gtk.Label(label="Start a media player to control it here")
        self._artist_lbl.add_css_class("tile-subtitle")
        self._artist_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        ctrls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4 if is_pill else 8)
        self._play_btn = None
        for ic, arg, tip in (
            ("media-skip-backward-symbolic", "previous", "Previous"),
            ("media-playback-start-symbolic", "play-pause", "Play / Pause"),
            ("media-skip-forward-symbolic", "next", "Next"),
        ):
            b = Gtk.Button(icon_name=ic)
            b.add_css_class("tile-action-btn")
            b.set_tooltip_text(tip)
            b.connect("clicked", lambda _b, a=arg: self._send(a))
            if arg == "play-pause":
                self._play_btn = b
            ctrls.append(b)

        if is_pill:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_vexpand(True)
            row.set_valign(Gtk.Align.CENTER)

            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            mid.set_valign(Gtk.Align.CENTER)
            mid.set_hexpand(True)
            self._title_lbl.set_halign(Gtk.Align.START)
            self._title_lbl.set_xalign(0.0)
            self._artist_lbl.set_halign(Gtk.Align.START)
            self._artist_lbl.set_xalign(0.0)
            mid.append(self._title_lbl)
            mid.append(self._artist_lbl)

            ctrls.set_valign(Gtk.Align.CENTER)
            ctrls.set_halign(Gtk.Align.END)
            row.append(mid)
            row.append(ctrls)
            card.append(row)
        else:
            if _tile_show_title(tile_cfg):
                card.append(_make_tile_header(tile_cfg.get("title") or "Now Playing", "audio-x-generic-symbolic", align=align))
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)
            mid.set_halign(align)

            self._title_lbl.set_halign(align)
            self._title_lbl.set_xalign(xalign)
            mid.append(self._title_lbl)

            self._artist_lbl.set_halign(align)
            self._artist_lbl.set_xalign(xalign)
            mid.append(self._artist_lbl)
            card.append(mid)

            ctrls.set_halign(align)
            card.append(ctrls)

        super().__init__(tile_cfg, card)
        if not self._has_playerctl:
            self._artist_lbl.set_text("Install playerctl for media controls")
            ctrls.set_sensitive(False)
            return
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
        self.add_timer(interval * 1000, self._on_timer)

    def _send(self, action: str) -> None:
        if not self._has_playerctl:
            return

        def worker():
            _run_cmd(["playerctl", action])
            if not self._destroyed:
                GLib.idle_add(lambda: (self._poll_async(), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy or not self._has_playerctl:
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            status = _run_cmd(["playerctl", "status"])
            if status in ("Playing", "Paused"):
                title = _run_cmd(["playerctl", "metadata", "--format", "{{title}}"])
                artist = _run_cmd(["playerctl", "metadata", "--format", "{{artist}}"])
            else:
                title, artist = "", ""
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, status, title, artist)
                scheduled = True
        except Exception as e:
            log.debug("MediaTile fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, status: str, title: str, artist: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        if not title:
            if status in ("Playing", "Paused"):
                self._title_lbl.set_text(status)
                self._artist_lbl.set_text(artist or "Media Player")
                if self._play_btn:
                    self._play_btn.set_icon_name(
                        "media-playback-pause-symbolic" if status == "Playing" else "media-playback-start-symbolic"
                    )
                return False
            self._title_lbl.set_text("Nothing Playing")
            self._artist_lbl.set_text("Idle")
            if self._play_btn:
                self._play_btn.set_icon_name("media-playback-start-symbolic")
            return False
        self._title_lbl.set_text(title)
        self._artist_lbl.set_text(artist or status)
        if self._play_btn:
            self._play_btn.set_icon_name(
                "media-playback-pause-symbolic" if status == "Playing" else "media-playback-start-symbolic"
            )
        return False


class WeatherTile(DesktopTile):
    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        self._retry_timer_id: int | None = None
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"
        align, xalign = _resolve_tile_align(tile_cfg)

        card = _make_tile_card(tile_cfg)

        self._temp_lbl = Gtk.Label(label="...")
        self._temp_lbl.add_css_class("tile-hero-value")
        self._temp_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._cond_lbl = Gtk.Label(label="Loading forecast...")
        self._cond_lbl.add_css_class("tile-subtitle")
        self._cond_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        show_title = _tile_show_title(tile_cfg)
        if is_pill:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.set_vexpand(True)
            row.set_valign(Gtk.Align.CENTER)
            row.set_halign(Gtk.Align.CENTER)

            self._temp_lbl.set_halign(Gtk.Align.CENTER)
            self._temp_lbl.set_valign(Gtk.Align.CENTER)
            self._temp_lbl.set_xalign(0.5)
            row.append(self._temp_lbl)

            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            info.set_valign(Gtk.Align.CENTER)
            info.set_halign(Gtk.Align.START)
            if show_title:
                info.append(_make_tile_header(tile_cfg.get("title") or "Weather", "weather-few-clouds-symbolic", align=Gtk.Align.START))
            self._cond_lbl.set_halign(Gtk.Align.START)
            self._cond_lbl.set_xalign(0.0)
            info.append(self._cond_lbl)
            row.append(info)
            card.append(row)
        else:
            if show_title:
                card.append(_make_tile_header(tile_cfg.get("title") or "Weather", "weather-few-clouds-symbolic", align=align))
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)
            mid.set_halign(align)

            self._temp_lbl.set_halign(align)
            self._temp_lbl.set_xalign(xalign)
            mid.append(self._temp_lbl)

            self._cond_lbl.set_halign(align)
            self._cond_lbl.set_xalign(xalign)
            mid.append(self._cond_lbl)
            card.append(mid)

        super().__init__(tile_cfg, card)
        self._poll_async()
        interval = max(120, int(self._cfg.get("interval", 900)))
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
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self) -> None:
        scheduled = False
        try:
            loc = urllib.parse.quote((self._cfg.get("location") or "").strip())
            unit_flag = "u" if self._cfg.get("units") == "imperial" else "m"
            url = f"https://wttr.in/{loc}?{unit_flag}&format=%t|%C|%l"
            temp, cond = "N/A", "Offline"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    raw = resp.read().decode("utf-8", errors="replace").strip()
                parts = [p.strip() for p in raw.split("|")]
                if len(parts) >= 2 and parts[0] and "<" not in raw and len(parts[0]) <= 14:
                    temp = parts[0].lstrip("+")
                    city = parts[2].split(",")[0].strip() if len(parts) >= 3 and parts[2] else ""
                    cond = f"{parts[1]} · {city}" if city else parts[1]
            except Exception:
                pass
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, temp, cond)
                scheduled = True
        except Exception as e:
            log.debug("WeatherTile fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, temp: str, cond: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        self._temp_lbl.set_text(temp)
        self._cond_lbl.set_text(cond)
        if cond == "Offline":
            if self._retry_timer_id is None:
                self._retry_timer_id = GLib.timeout_add(30000, self._on_retry_timer)
        elif self._retry_timer_id is not None:
            try:
                GLib.source_remove(self._retry_timer_id)
            except Exception:
                pass
            self._retry_timer_id = None
        return False

    def _on_retry_timer(self) -> bool:
        self._retry_timer_id = None
        if self._destroyed:
            return False
        self._poll_async()
        return False

    def cleanup(self) -> None:
        if self._retry_timer_id is not None:
            try:
                GLib.source_remove(self._retry_timer_id)
            except Exception:
                pass
            self._retry_timer_id = None
        super().cleanup()


class ShortcutTile(DesktopTile):
    """Clickable shortcut tile launching any app or command."""

    def __init__(self, tile_cfg: dict):
        cfg = tile_cfg.get("config") or {}
        shape = str(tile_cfg.get("shape", "")).lower()
        is_pill = shape == "pill"
        is_round = shape in ("circle", "pill")
        align, xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg, clickable=True)

        ic = Gtk.Image.new_from_icon_name(cfg.get("icon") or "utilities-terminal-symbolic")
        ic.add_css_class("tile-hero-icon")
        ic.set_pixel_size(34 if is_pill else (40 if is_round else 44))
        ic.set_valign(Gtk.Align.CENTER)

        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        foot.set_valign(Gtk.Align.CENTER)
        title_align = Gtk.Align.START if is_pill else align
        title_xalign = 0.0 if is_pill else xalign
        foot.set_halign(title_align)
        title = Gtk.Label(label=tile_cfg.get("title") or "Shortcut")
        title.add_css_class("heading")
        title.set_halign(title_align)
        title.set_xalign(title_xalign)
        title.set_single_line_mode(True)
        title.set_wrap(False)
        foot.append(title)

        sub_txt = (cfg.get("subtitle") or "").strip()
        if sub_txt:
            sub = Gtk.Label(label=sub_txt)
            sub.add_css_class("tile-subtitle")
            sub.set_halign(title_align)
            sub.set_xalign(title_xalign)
            sub.set_ellipsize(Pango.EllipsizeMode.END)
            foot.append(sub)

        show_title = _tile_show_title(tile_cfg)
        foot.set_visible(show_title)
        if is_pill:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.set_vexpand(True)
            row.set_valign(Gtk.Align.CENTER)
            row.set_halign(Gtk.Align.CENTER)
            row.append(ic)
            if show_title:
                row.append(foot)
            card.append(row)
        elif shape == "circle":
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            col.set_vexpand(True)
            col.set_valign(Gtk.Align.CENTER)
            col.set_halign(Gtk.Align.CENTER)
            ic.set_halign(Gtk.Align.CENTER)
            col.append(ic)
            if show_title:
                col.append(foot)
            card.append(col)
        else:
            ic.set_vexpand(True)
            ic.set_halign(Gtk.Align.CENTER)
            card.append(ic)
            if show_title:
                card.append(foot)

        cmd = (cfg.get("command") or "").strip()
        if cmd:
            click = Gtk.GestureClick.new()
            click.set_button(1)
            click.connect(
                "released",
                lambda _g, _n, x, y, c=card, command=cmd: _spawn_shell(command) if c.contains(x, y) else None,
            )
            card.add_controller(click)
            card.set_tooltip_text(f"Click to run: {cmd}")

        super().__init__(tile_cfg, card)


class NoteTile(DesktopTile):
    def __init__(self, tile_cfg: dict):
        cfg = tile_cfg.get("config") or {}
        align, xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)
        if _tile_show_title(tile_cfg):
            card.append(_make_tile_header(tile_cfg.get("title") or "Note", "document-edit-symbolic", align=align))

        lbl = Gtk.Label(label=str(cfg.get("body") or ""))
        lbl.add_css_class("tile-note-body")
        lbl.set_halign(align)
        lbl.set_valign(Gtk.Align.START)
        lbl.set_xalign(xalign)
        lbl.set_yalign(0.0)
        lbl.set_justify(
            Gtk.Justification.CENTER if align == Gtk.Align.CENTER
            else (Gtk.Justification.RIGHT if align == Gtk.Align.END else Gtk.Justification.LEFT)
        )
        lbl.set_wrap(True)
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lbl.set_hexpand(True)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_vexpand(True)
        card.append(lbl)

        super().__init__(tile_cfg, card)


class CommandTile(DesktopTile):
    """Custom shell or JSON script Live Tile with optional progress bar and click action."""

    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        self._click_timer_id: int | None = None
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"
        align, xalign = _resolve_tile_align(tile_cfg)
        on_click = (self._cfg.get("on_click") or "").strip()

        card = _make_tile_card(tile_cfg, clickable=bool(on_click))
        title_txt = tile_cfg.get("title") or "Custom Tile"
        icon_name = self._cfg.get("icon") or "utilities-terminal-symbolic"

        self._val_lbl = Gtk.Label(label="...")
        self._val_lbl.add_css_class("tile-big-value")
        self._val_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._sub_lbl = Gtk.Label(label="")
        self._sub_lbl.add_css_class("tile-subtitle")
        self._sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._sub_lbl.set_visible(False)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class("tile-bar")
        self._bar.set_visible(False)

        show_title = _tile_show_title(tile_cfg)
        if is_pill:
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)

            top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            top_row.set_valign(Gtk.Align.CENTER)
            if show_title:
                hdr = _make_tile_header(title_txt, icon_name, align=Gtk.Align.START)
                hdr.set_valign(Gtk.Align.CENTER)
                hdr.set_hexpand(True)
                top_row.append(hdr)
            else:
                top_row.set_halign(Gtk.Align.CENTER)

            val_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            val_box.set_valign(Gtk.Align.CENTER)
            val_box.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._sub_lbl.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._sub_lbl.set_xalign(1.0 if show_title else 0.5)
            self._sub_lbl.set_valign(Gtk.Align.CENTER)
            self._val_lbl.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._val_lbl.set_xalign(1.0 if show_title else 0.5)
            self._val_lbl.set_valign(Gtk.Align.CENTER)
            val_box.append(self._sub_lbl)
            val_box.append(self._val_lbl)
            top_row.append(val_box)

            mid.append(top_row)
            mid.append(self._bar)
            card.append(mid)
        else:
            if show_title:
                card.append(_make_tile_header(title_txt, icon_name, align=align))
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)

            self._val_lbl.set_halign(align)
            self._val_lbl.set_xalign(xalign)
            mid.append(self._val_lbl)

            self._sub_lbl.set_halign(align)
            self._sub_lbl.set_xalign(xalign)
            mid.append(self._sub_lbl)

            mid.append(self._bar)
            card.append(mid)

        if on_click:
            click = Gtk.GestureClick.new()
            click.set_button(1)
            click.connect(
                "released",
                lambda _g, _n, x, y, c=card, command=on_click: (
                    self._on_clicked(command) if c.contains(x, y) else None
                ),
            )
            card.add_controller(click)
            card.set_tooltip_text(f"Click to run: {on_click}")

        super().__init__(tile_cfg, card)
        self._poll_async()
        interval = int(self._cfg.get("interval", 30))
        if interval > 0:
            self.add_timer(interval * 1000, self._on_timer)

    def _on_clicked(self, command: str) -> None:
        _spawn_shell(command)
        if self._click_timer_id is not None:
            try:
                GLib.source_remove(self._click_timer_id)
            except Exception:
                pass
            self._click_timer_id = None
        self._click_timer_id = GLib.timeout_add(350, self._on_click_refresh)

    def _on_click_refresh(self) -> bool:
        self._click_timer_id = None
        if self._destroyed:
            return False
        self._poll_async()
        return False

    def cleanup(self) -> None:
        if self._click_timer_id is not None:
            try:
                GLib.source_remove(self._click_timer_id)
            except Exception:
                pass
            self._click_timer_id = None
        super().cleanup()

    def _on_timer(self) -> bool:
        if self._destroyed:
            return False
        self._poll_async()
        return True

    def _poll_async(self) -> None:
        if self._busy:
            return
        cmd = (self._cfg.get("command") or "").strip()
        if not cmd:
            self._val_lbl.set_text("No Command")
            return
        self._busy = True
        threading.Thread(target=self._run_shell, args=(cmd,), daemon=True).start()

    def _run_shell(self, cmd: str) -> None:
        scheduled = False
        try:
            try:
                res = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, timeout=4.0, env=_clean_child_env())
                out = (res.stdout or "").strip()
            except Exception:
                out = ""
            if not self._destroyed:
                GLib.idle_add(self._apply_ui, out)
                scheduled = True
        except Exception as e:
            log.debug("CommandTile fetch error: %s", e)
        finally:
            if not scheduled:
                self._busy = False

    def _apply_ui(self, out: str) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        sub = ""
        pct = None
        if self._cfg.get("json_output") and out:
            try:
                data = json.loads(out)
                if isinstance(data, dict):
                    out = str(data.get("text", ""))
                    sub = str(data.get("subtitle") or data.get("tooltip") or "")
                    if isinstance(data.get("percentage"), (int, float)) and not isinstance(data.get("percentage"), bool):
                        pct = max(0.0, min(100.0, float(data["percentage"])))
            except Exception:
                pass
        lines = out.splitlines() if out else []
        self._val_lbl.set_text(lines[0] if lines else "...")
        if not sub and len(lines) > 1:
            sub = lines[1]
        self._sub_lbl.set_text(sub)
        self._sub_lbl.set_visible(bool(sub))
        if pct is not None:
            self._bar.set_visible(True)
            self._bar.set_fraction(pct / 100.0)
        else:
            self._bar.set_visible(False)
        return False


class TempsTile(DesktopTile):
    """Live CPU and GPU temperatures wallpaper widget with level bars."""

    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"

        align, _xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)
        if _tile_show_title(tile_cfg):
            card.append(_make_tile_header(tile_cfg.get("title") or "CPU & GPU Temps", "weather-clear-symbolic", align=align))

        metrics = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL if is_pill else Gtk.Orientation.VERTICAL,
            spacing=14 if is_pill else 10,
        )
        metrics.set_vexpand(True)
        metrics.set_valign(Gtk.Align.CENTER)
        if is_pill:
            metrics.set_homogeneous(True)

        self._cpu_lbl, self._cpu_bar, self._cpu_box = self._make_row("CPU")
        self._cpu_box.set_visible(bool(self._cfg.get("show_cpu", True)))
        if is_pill:
            self._cpu_box.set_hexpand(True)
            self._cpu_box.set_valign(Gtk.Align.CENTER)
        metrics.append(self._cpu_box)

        self._gpu_lbl, self._gpu_bar, self._gpu_box = self._make_row("GPU")
        self._gpu_box.set_visible(bool(self._cfg.get("show_gpu", True)))
        if is_pill:
            self._gpu_box.set_hexpand(True)
            self._gpu_box.set_valign(Gtk.Align.CENTER)
        metrics.append(self._gpu_box)

        card.append(metrics)
        super().__init__(tile_cfg, card)
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
        self.add_timer(interval * 1000, self._on_timer)

    def _make_row(self, name: str) -> tuple[Gtk.Label, Gtk.ProgressBar, Gtk.Box]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        n = Gtk.Label(label=name)
        n.add_css_class("tile-metric-lbl")
        n.set_halign(Gtk.Align.START)
        n.set_hexpand(True)
        val = Gtk.Label(label="...")
        val.add_css_class("tile-metric-lbl")
        val.set_halign(Gtk.Align.END)
        val.set_ellipsize(Pango.EllipsizeMode.END)
        top.append(n)
        top.append(val)
        box.append(top)

        bar = Gtk.ProgressBar()
        bar.add_css_class("tile-bar")
        bar.set_fraction(0.0)
        box.append(bar)
        return val, bar, box

    def _set_temp_bar(self, bar: Gtk.ProgressBar, temp_c: float, warn_c: float) -> None:
        clamped = max(0.0, min(1.0, temp_c / 100.0))
        bar.set_fraction(clamped)
        for cls in ("low", "medium", "high"):
            bar.remove_css_class(cls)
        if temp_c >= warn_c:
            bar.add_css_class("high")
        elif temp_c >= max(55.0, warn_c - 15.0):
            bar.add_css_class("medium")
        else:
            bar.add_css_class("low")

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
                cpu_t, _ = read_cpu_temp() if self._cfg.get("show_cpu", True) else (None, "")
                gpu_t, _ = read_gpu_temp() if self._cfg.get("show_gpu", True) else (None, "")
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, cpu_t, gpu_t)
                    scheduled = True
            except Exception as e:
                log.debug("TempsTile fetch error: %s", e)
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, cpu_t: float | None, gpu_t: float | None) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        unit = str(self._cfg.get("unit", "C")).upper()
        warn_c = float(self._cfg.get("warn_temp", 80))

        if self._cfg.get("show_cpu", True):
            if cpu_t is not None:
                self._cpu_lbl.set_text(format_temp(cpu_t, unit))
                self._set_temp_bar(self._cpu_bar, cpu_t, warn_c)
            else:
                self._cpu_lbl.set_text("N/A")
                self._cpu_bar.set_fraction(0.0)
                for cls in ("low", "medium", "high"):
                    self._cpu_bar.remove_css_class(cls)

        if self._cfg.get("show_gpu", True):
            if gpu_t is not None:
                self._gpu_lbl.set_text(format_temp(gpu_t, unit))
                self._set_temp_bar(self._gpu_bar, gpu_t, warn_c)
            else:
                self._gpu_lbl.set_text("N/A")
                self._gpu_bar.set_fraction(0.0)
                for cls in ("low", "medium", "high"):
                    self._gpu_bar.remove_css_class(cls)
        return False


class ClocksTile(DesktopTile):
    """Live CPU and GPU clock speed wallpaper widget."""

    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"

        align, _xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)
        if _tile_show_title(tile_cfg):
            card.append(_make_tile_header(tile_cfg.get("title") or "CPU & GPU Speed", "power-profile-performance-symbolic", align=align))

        metrics = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL if is_pill else Gtk.Orientation.VERTICAL,
            spacing=14 if is_pill else 10,
        )
        metrics.set_vexpand(True)
        metrics.set_valign(Gtk.Align.CENTER)
        if is_pill:
            metrics.set_homogeneous(True)

        self._cpu_lbl, self._cpu_bar, self._cpu_box = self._make_row("CPU" if is_pill else "CPU Clock")
        self._cpu_box.set_visible(bool(self._cfg.get("show_cpu", True)))
        if is_pill:
            self._cpu_box.set_hexpand(True)
            self._cpu_box.set_valign(Gtk.Align.CENTER)
        metrics.append(self._cpu_box)

        self._gpu_lbl, self._gpu_bar, self._gpu_box = self._make_row("GPU" if is_pill else "GPU Clock")
        self._gpu_box.set_visible(bool(self._cfg.get("show_gpu", True)))
        if is_pill:
            self._gpu_box.set_hexpand(True)
            self._gpu_box.set_valign(Gtk.Align.CENTER)
        metrics.append(self._gpu_box)

        card.append(metrics)
        super().__init__(tile_cfg, card)
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
        self.add_timer(interval * 1000, self._on_timer)

    def _make_row(self, name: str) -> tuple[Gtk.Label, Gtk.ProgressBar, Gtk.Box]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        n = Gtk.Label(label=name)
        n.add_css_class("tile-metric-lbl")
        n.set_halign(Gtk.Align.START)
        n.set_hexpand(True)
        val = Gtk.Label(label="...")
        val.add_css_class("tile-metric-lbl")
        val.set_halign(Gtk.Align.END)
        val.set_ellipsize(Pango.EllipsizeMode.END)
        top.append(n)
        top.append(val)
        box.append(top)

        bar = Gtk.ProgressBar()
        bar.add_css_class("tile-bar")
        bar.set_fraction(0.0)
        box.append(bar)
        return val, bar, box

    def _set_bar(self, bar: Gtk.ProgressBar, frac: float) -> None:
        clamped = max(0.0, min(1.0, frac))
        bar.set_fraction(clamped)
        for cls in ("low", "medium", "high"):
            bar.remove_css_class(cls)
        bar.add_css_class(_bar_level_class(clamped))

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
                cpu_cur, cpu_max = read_cpu_freq_mhz() if self._cfg.get("show_cpu", True) else (None, None)
                gpu_cur, gpu_max, gpu_util = read_gpu_freq_mhz() if self._cfg.get("show_gpu", True) else (None, None, None)
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, cpu_cur, cpu_max, gpu_cur, gpu_max, gpu_util)
                    scheduled = True
            except Exception as e:
                log.debug("ClocksTile fetch error: %s", e)
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(
        self,
        cpu_cur: float | None,
        cpu_max: float | None,
        gpu_cur: float | None,
        gpu_max: float | None,
        gpu_util: int | None,
    ) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        unit = str(self._cfg.get("unit", "GHz"))

        if self._cfg.get("show_cpu", True):
            if cpu_cur is not None:
                self._cpu_lbl.set_text(format_freq(cpu_cur, unit))
                denom = cpu_max if (cpu_max and cpu_max > 0) else 5000.0
                self._set_bar(self._cpu_bar, cpu_cur / denom)
            else:
                self._cpu_lbl.set_text("N/A")
                self._cpu_bar.set_fraction(0.0)
                for cls in ("low", "medium", "high"):
                    self._cpu_bar.remove_css_class(cls)

        if self._cfg.get("show_gpu", True):
            if gpu_cur is not None:
                txt = format_freq(gpu_cur, unit)
                if gpu_util is not None:
                    txt = f"{txt} · {gpu_util}%"
                self._gpu_lbl.set_text(txt)
                if gpu_max and gpu_max > 0:
                    self._set_bar(self._gpu_bar, gpu_cur / gpu_max)
                elif gpu_util is not None:
                    self._set_bar(self._gpu_bar, gpu_util / 100.0)
                else:
                    self._set_bar(self._gpu_bar, min(1.0, gpu_cur / 2500.0))
            elif gpu_util is not None:
                self._gpu_lbl.set_text(f"{gpu_util}% load")
                self._set_bar(self._gpu_bar, gpu_util / 100.0)
            else:
                self._gpu_lbl.set_text("N/A")
                self._gpu_bar.set_fraction(0.0)
                for cls in ("low", "medium", "high"):
                    self._gpu_bar.remove_css_class(cls)
        return False


class DiskTile(DesktopTile):
    """Live disk storage usage wallpaper widget."""

    def __init__(self, tile_cfg: dict):
        self._cfg = tile_cfg.get("config") or {}
        align, _xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)
        if _tile_show_title(tile_cfg):
            card.append(_make_tile_header(tile_cfg.get("title") or "Disk Usage", "drive-harddisk-symbolic", align=align))

        self._rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._rows_box.set_vexpand(True)
        self._rows_box.set_valign(Gtk.Align.CENTER)
        card.append(self._rows_box)

        self._busy = False
        super().__init__(tile_cfg, card)
        self._poll_async()
        interval = max(5, int(self._cfg.get("interval", 30)))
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
        show_all = bool(self._cfg.get("show_all_mounts", False))
        path = str(self._cfg.get("path") or "/").strip() or "/"

        def worker():
            scheduled = False
            try:
                if show_all:
                    disks = list_mounted_disks()[:4]
                else:
                    usage = read_disk_usage(path)
                    disks = (
                        [{"mount": path, "pct": usage[0], "used": usage[1], "free": usage[2], "total": usage[3]}]
                        if usage is not None
                        else []
                    )
                if not self._destroyed:
                    GLib.idle_add(self._apply_ui, disks)
                    scheduled = True
            finally:
                if not scheduled:
                    self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ui(self, disks: list[dict]) -> bool:
        self._busy = False
        if self._destroyed:
            return False
        while child := self._rows_box.get_first_child():
            self._rows_box.remove(child)

        if not disks:
            lbl = Gtk.Label(label="Disk unavailable")
            lbl.add_css_class("tile-subtitle")
            self._rows_box.append(lbl)
            return False

        for d in disks:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            n = Gtk.Label(label=d["mount"])
            n.add_css_class("tile-metric-lbl")
            n.set_halign(Gtk.Align.START)
            n.set_hexpand(True)
            n.set_ellipsize(Pango.EllipsizeMode.END)
            val = Gtk.Label(label=f"{format_bytes_short(d['free'])} free ({d['pct']}%)")
            val.add_css_class("tile-metric-lbl")
            val.set_halign(Gtk.Align.END)
            val.set_ellipsize(Pango.EllipsizeMode.END)
            top.append(n)
            top.append(val)
            box.append(top)

            bar = Gtk.ProgressBar()
            bar.add_css_class("tile-bar")
            frac = max(0.0, min(1.0, d["pct"] / 100.0))
            bar.set_fraction(frac)
            bar.add_css_class(_bar_level_class(frac))
            box.append(bar)
            self._rows_box.append(box)
        return False


_HOSTED_EMPTY_LABELS = {
    "tray": "No tray icons",
    "media": "Nothing playing",
    "taskbar": "No open windows",
    "battery": "No battery detected",
    "backlight": "No backlight detected",
    "bluetooth": "Bluetooth unavailable",
}


class BarModuleTile(DesktopTile):
    """Wraps any built in or custom bar module so it can live directly on the wallpaper."""

    def __init__(self, tile_cfg: dict, full_cfg: dict | None = None, monitor_name: str | None = None):
        cfg = tile_cfg.get("config") or {}
        mtype = str(cfg.get("module_type") or "workspaces")
        mcfg = dict(cfg.get("module_config") or {})
        if mtype in MODULE_CATALOG:
            for dk, dv in MODULE_CATALOG[mtype]["defaults"].items():
                mcfg.setdefault(dk, dv)
        orient_str = str(cfg.get("orientation") or "horizontal").lower()
        orientation = Gtk.Orientation.VERTICAL if orient_str == "vertical" else Gtk.Orientation.HORIZONTAL

        is_interactive = mtype not in ("separator", "spacer") and (
            mtype not in ("battery", "backlight", "window") or bool((mcfg.get("on_click") or "").strip())
        )
        align, _xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg, clickable=is_interactive)
        card.add_css_class("tile-module-host")

        meta = MODULE_CATALOG.get(mtype) or {}
        if not meta and mtype.startswith("custom:"):
            from config import get_custom_widget_by_id
            wdef = get_custom_widget_by_id(full_cfg or {}, mtype.split(":", 1)[1]) or {}
            meta = {"name": wdef.get("name") or mtype, "icon": wdef.get("icon") or "utilities-terminal-symbolic"}
        if _tile_show_title(tile_cfg):
            hdr_title = tile_cfg.get("title") or meta.get("name") or mtype
            hdr_icon = meta.get("icon") or "view-grid-symbolic"
            card.append(_make_tile_header(hdr_title, hdr_icon, align=align))

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        body.set_vexpand(True)
        body.set_valign(Gtk.Align.CENTER)
        raw_ta = str(tile_cfg.get("text_align", "auto")).lower()
        body.set_halign(Gtk.Align.CENTER if raw_ta == "auto" else align)

        entry = {"id": f"tile-mod-{tile_cfg.get('id', 'x')}", "type": mtype, "config": mcfg}
        self._inner_mod = bar_modules.build_module(entry, full_cfg or {}, orientation, monitor_name)
        if self._inner_mod is not None:
            inner_w = self._inner_mod.widget
            body.append(inner_w)
            # Show a subtle placeholder whenever a hosted bar module hides itself (e.g. empty tray/taskbar/media)
            placeholder = Gtk.Label(label=_HOSTED_EMPTY_LABELS.get(mtype, "Idle"))
            placeholder.add_css_class("tile-subtitle")
            placeholder.set_halign(Gtk.Align.CENTER)
            placeholder.set_ellipsize(Pango.EllipsizeMode.END)
            placeholder.set_visible(not inner_w.get_visible())
            body.append(placeholder)
            inner_w.connect("notify::visible", lambda w, _p, ph=placeholder: ph.set_visible(not w.get_visible()))
        else:
            fallback = Gtk.Label(label=f"Module '{mtype}' unavailable")
            fallback.add_css_class("tile-subtitle")
            body.append(fallback)
        card.append(body)

        super().__init__(tile_cfg, card)

    def refresh_workspaces(self) -> None:
        if self._inner_mod is not None:
            self._inner_mod.refresh_workspaces()

    def refresh_window(self) -> None:
        if self._inner_mod is not None:
            self._inner_mod.refresh_window()

    def cleanup(self) -> None:
        if self._inner_mod is not None:
            self._inner_mod.cleanup()
            self._inner_mod = None
        super().cleanup()


class _SingleMetricTile(DesktopTile):
    """Shared standalone wallpaper widget layout for CPU/GPU/RAM metrics."""

    def __init__(self, tile_cfg: dict, default_title: str, icon_name: str, initial_val: str = "...", show_sub: bool = False):
        self._cfg = tile_cfg.get("config") or {}
        self._busy = False
        is_pill = str(tile_cfg.get("shape", "")).lower() == "pill"
        align, xalign = _resolve_tile_align(tile_cfg)
        card = _make_tile_card(tile_cfg)

        self._val_lbl = Gtk.Label(label=initial_val)
        self._val_lbl.add_css_class("tile-big-value")
        self._val_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._sub_lbl = Gtk.Label(label="")
        self._sub_lbl.add_css_class("tile-subtitle")
        self._sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._sub_lbl.set_visible(show_sub)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class("tile-bar")
        self._bar.set_fraction(0.0)

        show_title = _tile_show_title(tile_cfg)
        if is_pill:
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)

            top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            top_row.set_valign(Gtk.Align.CENTER)
            if show_title:
                hdr = _make_tile_header(tile_cfg.get("title") or default_title, icon_name, align=Gtk.Align.START)
                hdr.set_valign(Gtk.Align.CENTER)
                hdr.set_hexpand(True)
                top_row.append(hdr)
            else:
                top_row.set_halign(Gtk.Align.CENTER)

            val_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            val_box.set_valign(Gtk.Align.CENTER)
            val_box.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._sub_lbl.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._sub_lbl.set_xalign(1.0 if show_title else 0.5)
            self._sub_lbl.set_valign(Gtk.Align.CENTER)
            self._val_lbl.set_halign(Gtk.Align.END if show_title else Gtk.Align.CENTER)
            self._val_lbl.set_xalign(1.0 if show_title else 0.5)
            self._val_lbl.set_valign(Gtk.Align.CENTER)
            val_box.append(self._sub_lbl)
            val_box.append(self._val_lbl)
            top_row.append(val_box)

            mid.append(top_row)
            mid.append(self._bar)
            card.append(mid)
        else:
            if show_title:
                card.append(_make_tile_header(tile_cfg.get("title") or default_title, icon_name, align=align))
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            mid.set_vexpand(True)
            mid.set_valign(Gtk.Align.CENTER)

            self._val_lbl.set_halign(align)
            self._val_lbl.set_xalign(xalign)
            mid.append(self._val_lbl)

            self._sub_lbl.set_halign(align)
            self._sub_lbl.set_xalign(xalign)
            mid.append(self._sub_lbl)

            mid.append(self._bar)
            card.append(mid)

        super().__init__(tile_cfg, card)

    def _set_bar(self, frac: float | None) -> None:
        for cls in ("low", "medium", "high"):
            self._bar.remove_css_class(cls)
        if frac is None:
            self._bar.set_fraction(0.0)
            return
        clamped = max(0.0, min(1.0, frac))
        self._bar.set_fraction(clamped)
        self._bar.add_css_class(_bar_level_class(clamped))


class CpuUsageTile(_SingleMetricTile):
    def __init__(self, tile_cfg: dict):
        self._prev_idle = 0
        self._prev_total = 0
        super().__init__(tile_cfg, "CPU Usage", "utilities-system-monitor-symbolic", "0%")
        self._tick()
        interval = max(1, int(self._cfg.get("interval", 2)))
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
        self._val_lbl.set_text(f"{cpu}%")
        self._set_bar(cpu / 100.0)
        return True


class CpuSpeedTile(_SingleMetricTile):
    def __init__(self, tile_cfg: dict):
        super().__init__(tile_cfg, "CPU Speed", "power-profile-performance-symbolic", "...", show_sub=True)
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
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
            self._val_lbl.set_text(format_freq(cur, unit))
            if mx and mx > 0:
                self._sub_lbl.set_text(f"Max {format_freq(mx, unit)}")
                self._sub_lbl.set_visible(True)
                self._set_bar(cur / mx)
            else:
                self._sub_lbl.set_visible(False)
                self._set_bar(cur / 5000.0)
        else:
            self._val_lbl.set_text("N/A")
            self._sub_lbl.set_visible(False)
            self._set_bar(None)
        return False


class GpuUsageTile(_SingleMetricTile):
    def __init__(self, tile_cfg: dict):
        super().__init__(tile_cfg, "GPU Usage", "video-display-symbolic", "...")
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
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
            self._val_lbl.set_text(f"{util}%")
            self._set_bar(util / 100.0)
        else:
            self._val_lbl.set_text("N/A")
            self._set_bar(None)
        return False


class GpuSpeedTile(_SingleMetricTile):
    def __init__(self, tile_cfg: dict):
        super().__init__(tile_cfg, "GPU Speed", "power-profile-performance-symbolic", "...", show_sub=True)
        self._poll_async()
        interval = max(1, int(self._cfg.get("interval", 2)))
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
            self._val_lbl.set_text(format_freq(cur, unit))
            if mx and mx > 0:
                self._sub_lbl.set_text(f"Max {format_freq(mx, unit)}")
                self._sub_lbl.set_visible(True)
                self._set_bar(cur / mx)
            else:
                self._sub_lbl.set_visible(False)
                self._set_bar(cur / 2500.0)
        else:
            self._val_lbl.set_text("N/A")
            self._sub_lbl.set_visible(False)
            self._set_bar(None)
        return False


class RamUsageTile(_SingleMetricTile):
    def __init__(self, tile_cfg: dict):
        super().__init__(tile_cfg, "RAM Usage", "drive-harddisk-symbolic", "0%", show_sub=True)
        self._tick()
        interval = max(1, int(self._cfg.get("interval", 2)))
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
        pct, used, tot = self._read_ram()
        self._val_lbl.set_text(f"{pct}%")
        self._sub_lbl.set_text(f"{used:.1f} / {tot:.0f} GiB")
        self._sub_lbl.set_visible(tot > 0)
        self._set_bar(pct / 100.0)
        return True


def build_desktop_tile(
    tile_cfg: dict,
    full_cfg: dict | None = None,
    monitor_name: str | None = None,
) -> DesktopTile:
    ttype = str(tile_cfg.get("type", "clock"))
    if ttype == "clock":
        return ClockTile(tile_cfg)
    if ttype == "system":
        return SystemTile(tile_cfg)
    if ttype == "cpu_usage":
        return CpuUsageTile(tile_cfg)
    if ttype == "cpu_speed":
        return CpuSpeedTile(tile_cfg)
    if ttype == "gpu_usage":
        return GpuUsageTile(tile_cfg)
    if ttype == "gpu_speed":
        return GpuSpeedTile(tile_cfg)
    if ttype == "ram_usage":
        return RamUsageTile(tile_cfg)
    if ttype == "temps":
        return TempsTile(tile_cfg)
    if ttype == "clocks":
        return ClocksTile(tile_cfg)
    if ttype == "disk":
        return DiskTile(tile_cfg)
    if ttype == "media":
        return MediaTile(tile_cfg)
    if ttype == "weather":
        return WeatherTile(tile_cfg)
    if ttype == "shortcut":
        return ShortcutTile(tile_cfg)
    if ttype == "note":
        return NoteTile(tile_cfg)
    if ttype == "module":
        return BarModuleTile(tile_cfg, full_cfg=full_cfg, monitor_name=monitor_name)
    return CommandTile(tile_cfg)
