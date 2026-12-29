"""Interactive mini virtual screen drag and drop canvas for wallpaper widgets."""
import math

import cairo
from gi.repository import Gdk, Gtk, Pango

from styles import THEME_PALETTES, _contrast_fg

TYPE_BADGES = {
    "clock": "12:00",
    "system": "SYS",
    "cpu_usage": "CPU %",
    "cpu_speed": "CPU CLK",
    "gpu_usage": "GPU %",
    "gpu_speed": "GPU CLK",
    "ram_usage": "RAM %",
    "temps": "°C",
    "clocks": "GHZ",
    "disk": "DISK",
    "media": "PLAY",
    "weather": "WX",
    "shortcut": "APP",
    "note": "NOTE",
    "command": "CMD",
    "module": "MOD",
}

_MISSING = object()
_DRAG_SNAPSHOT_KEYS = ("free_pos", "pos_x", "pos_y", "anchor", "offset_x", "offset_y", "width", "height")


def _hex_to_rgb01(hex_color: str, fallback: tuple[float, float, float] = (0.21, 0.52, 0.89)) -> tuple[float, float, float]:
    h = str(hex_color or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return fallback
    try:
        return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    except ValueError:
        return fallback


def _rounded_rect_path(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _tile_monitor_rect(tile: dict, mon_w: int, mon_h: int) -> tuple[float, float, float, float]:
    """Compute a tile's pixel (x, y, w, h) on the monitor whether freeform or anchored."""
    shape = str(tile.get("shape", "square")).lower()
    w = max(80, int(tile.get("width", 180)))
    h = max(64, int(tile.get("height", 180)))
    if shape == "circle":
        h = w

    if tile.get("free_pos", False):
        fx = max(0.0, min(1.0, float(tile.get("pos_x", 0.04))))
        fy = max(0.0, min(1.0, float(tile.get("pos_y", 0.12))))
        x = fx * max(0, mon_w - w)
        y = fy * max(0, mon_h - h)
        return x, y, float(w), float(h)

    anchor = str(tile.get("anchor", "top-left")).lower()
    ox = max(0, int(tile.get("offset_x", 24)))
    oy = max(0, int(tile.get("offset_y", 64)))

    if anchor.endswith("left"):
        x = float(ox)
    elif anchor.endswith("right"):
        x = float(max(0, mon_w - w - ox))
    else:
        x = float(max(0, (mon_w - w) / 2.0))

    if anchor.startswith("top"):
        y = float(oy)
    elif anchor.startswith("bottom"):
        y = float(max(0, mon_h - h - oy))
    else:
        y = float(max(0, (mon_h - h) / 2.0))

    return x, y, float(w), float(h)


class DesktopCanvas(Gtk.Box):
    """Mini virtual screen where users click, drag, and resize wallpaper widgets."""

    def __init__(self, app, on_select=None, on_moved=None, on_activate=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("tile-canvas-frame")

        self._app = app
        self._on_select = on_select
        self._on_moved = on_moved
        self._on_activate = on_activate

        self.selected_tile_id: str | None = None
        self._active_monitor: str = "primary"
        self._mon_values: list[str] = ["primary"]
        self._mon_syncing = False

        self._hovered_tile_id: str | None = None
        self._hover_resize = False
        self._drag_tile: dict | None = None
        self._drag_mode: str = "move"
        self._drag_origin_tile_xy = (0.0, 0.0)
        self._drag_origin_wh = (180.0, 180.0)
        self._drag_did_move = False
        self._snap_x_guide: float | None = None
        self._snap_y_guide: float | None = None

        # Top header bar inside the canvas frame
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ic = Gtk.Image.new_from_icon_name("video-display-symbolic")
        ic.add_css_class("category-icon")
        hdr.append(ic)

        title = Gtk.Label(label="Virtual Wallpaper Screen")
        title.add_css_class("heading")
        title.set_halign(Gtk.Align.START)
        title.set_hexpand(True)
        hdr.append(title)

        self._mon_dropdown = Gtk.DropDown.new_from_strings(["Primary Monitor"])
        self._mon_dropdown.set_valign(Gtk.Align.CENTER)
        self._mon_dropdown.set_tooltip_text("Preview and position widgets on a specific monitor")
        self._mon_dropdown.connect("notify::selected", self._on_monitor_picked)
        self._mon_dropdown.set_visible(False)
        hdr.append(self._mon_dropdown)

        self._res_chip = Gtk.Label(label="1920 x 1080")
        self._res_chip.add_css_class("info-chip")
        self._res_chip.set_valign(Gtk.Align.CENTER)
        hdr.append(self._res_chip)
        self.append(hdr)

        # Interactive DrawingArea
        self._area = Gtk.DrawingArea()
        self._area.add_css_class("tile-canvas-area")
        self._area.set_content_height(290)
        self._area.set_hexpand(True)
        self._area.set_draw_func(self._draw)

        # Drag controller for moving or corner resizing widgets smoothly
        drag = Gtk.GestureDrag.new()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        drag.connect("cancel", self._on_drag_cancel)
        self._area.add_controller(drag)

        # Double click to open full tile settings
        click = Gtk.GestureClick.new()
        click.set_button(1)
        click.connect("pressed", self._on_click_pressed)
        self._area.add_controller(click)

        # Hover tracking for pointer cursor feedback
        motion = Gtk.EventControllerMotion.new()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self._area.add_controller(motion)

        self.append(self._area)

        # Status readout line below canvas
        self._status_lbl = Gtk.Label(label="Drag any widget to move it, or drag its bottom right dot to resize")
        self._status_lbl.add_css_class("dim-label")
        self._status_lbl.set_halign(Gtk.Align.START)
        self._status_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.append(self._status_lbl)

    def _on_monitor_picked(self, dd: Gtk.DropDown, _pspec) -> None:
        if self._mon_syncing:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._mon_values):
            self._active_monitor = self._mon_values[idx]
            self.refresh()
            if self._on_select:
                self._on_select(self.get_selected_tile())

    def _sync_monitor_dropdown(self) -> None:
        mons = getattr(self._app, "detected_monitors", None) or []
        if len(mons) <= 1:
            self._mon_dropdown.set_visible(False)
            self._active_monitor = mons[0].get("name", "primary") if mons else "primary"
            return

        vals = [m.get("name", "primary") for m in mons if m.get("name")]
        if not vals:
            self._mon_dropdown.set_visible(False)
            return

        self._mon_dropdown.set_visible(True)
        if tuple(vals) != tuple(self._mon_values):
            self._mon_syncing = True
            try:
                self._mon_values = vals
                self._mon_dropdown.set_model(Gtk.StringList.new(vals))
                if self._active_monitor not in vals:
                    self._active_monitor = vals[0]
                self._mon_dropdown.set_selected(vals.index(self._active_monitor))
            finally:
                self._mon_syncing = False

    def _get_monitor_size(self) -> tuple[int, int]:
        gdk_first: tuple[int, int] | None = None
        try:
            display = Gdk.Display.get_default()
            if display is not None:
                gdk_mons = display.get_monitors()
                for i in range(gdk_mons.get_n_items()):
                    gm = gdk_mons.get_item(i)
                    if gm is None:
                        continue
                    geom = gm.get_geometry()
                    w, h = int(geom.width), int(geom.height)
                    if w <= 300 or h <= 200:
                        continue
                    if gdk_first is None:
                        gdk_first = (w, h)
                    conn = gm.get_connector() or ""
                    if conn == self._active_monitor or (self._active_monitor == "primary" and i == 0):
                        return w, h
        except Exception:
            pass

        mons = getattr(self._app, "detected_monitors", None) or []
        for m in mons:
            if m.get("name") == self._active_monitor:
                w = int(m.get("width") or 0)
                h = int(m.get("height") or 0)
                if w > 300 and h > 200:
                    return w, h
        if gdk_first is not None:
            return gdk_first
        for m in mons:
            w = int(m.get("width") or 0)
            h = int(m.get("height") or 0)
            if w > 300 and h > 200:
                return w, h
        return 1920, 1080

    def _get_accent_rgb(self) -> tuple[float, float, float]:
        theme_key = (self._app.cfg.get("ui") or {}).get("theme", "default")
        pal = THEME_PALETTES.get(theme_key, THEME_PALETTES["default"])
        return _hex_to_rgb01(pal.get("accent") or "#3584e4")

    def _tile_matches_monitor(self, tile: dict) -> bool:
        mons = getattr(self._app, "detected_monitors", None) or []
        if len(mons) <= 1:
            return True
        target = str(tile.get("monitor", "primary"))
        if target == "all":
            return True
        primary_name = mons[0].get("name", "") if mons else ""
        if target == "primary":
            return self._active_monitor in ("primary", primary_name)
        return target == self._active_monitor

    def _get_canvas_tiles(self) -> list[dict]:
        """Return all enabled wallpaper widgets matching the previewed monitor."""
        tiles = self._app.cfg.get("desktop_tiles") or []
        return [t for t in tiles if t.get("enabled", True) and self._tile_matches_monitor(t)]

    def _screen_rect(self, area_w: float, area_h: float) -> tuple[float, float, float, float, float]:
        """Compute centered virtual screen (sx, sy, sw, sh, scale) inside the DrawingArea."""
        mon_w, mon_h = self._get_monitor_size()
        pad = 12.0
        avail_w = max(80.0, area_w - pad * 2.0)
        avail_h = max(60.0, area_h - pad * 2.0)
        scale = min(avail_w / float(mon_w), avail_h / float(mon_h))
        sw = mon_w * scale
        sh = mon_h * scale
        sx = (area_w - sw) / 2.0
        sy = (area_h - sh) / 2.0
        return sx, sy, sw, sh, scale

    def _tile_box_in_screen(
        self, tile: dict, sx: float, sy: float, sw: float, sh: float, scale: float, mon_w: int, mon_h: int
    ) -> tuple[float, float, float, float]:
        tx, ty, tw, th = _tile_monitor_rect(tile, mon_w, mon_h)
        is_circle = str(tile.get("shape", "square")).lower() == "circle"
        min_h = 26.0 if is_circle else 22.0
        rw = min(sw, max(26.0, tw * scale))
        rh = min(sh, max(min_h, th * scale))
        if is_circle:
            side = min(rw, rh)
            rw, rh = side, side
        rx = max(sx, min(sx + sw - rw, sx + tx * scale))
        ry = max(sy, min(sy + sh - rh, sy + ty * scale))
        return rx, ry, rw, rh

    def _tile_canvas_box(self, tile: dict) -> tuple[float, float, float, float]:
        area_w = float(self._area.get_width() or 520)
        area_h = float(self._area.get_height() or 290)
        sx, sy, sw, sh, scale = self._screen_rect(area_w, area_h)
        mon_w, mon_h = self._get_monitor_size()
        return self._tile_box_in_screen(tile, sx, sy, sw, sh, scale, mon_w, mon_h)

    def _is_on_resize_handle(self, tile: dict, cx: float, cy: float) -> bool:
        if tile.get("id") != self.selected_tile_id:
            return False
        rx, ry, rw, rh = self._tile_canvas_box(tile)
        hx = rx + rw
        hy = ry + rh
        return (cx - hx) ** 2 + (cy - hy) ** 2 <= 10.0 ** 2

    def _hit_test(self, cx: float, cy: float) -> tuple[dict | None, bool]:
        tiles = self._get_canvas_tiles()
        # Check selected tile's resize handle first
        for t in tiles:
            if t.get("id") == self.selected_tile_id and self._is_on_resize_handle(t, cx, cy):
                return t, True

        ordered = [t for t in tiles if t.get("id") == self.selected_tile_id] + [
            t for t in reversed(tiles) if t.get("id") != self.selected_tile_id
        ]
        for t in ordered:
            rx, ry, rw, rh = self._tile_canvas_box(t)
            shape = str(t.get("shape", "square")).lower()
            if shape == "circle":
                rad = min(rw, rh) / 2.0
                mx = rx + rw / 2.0
                my = ry + rh / 2.0
                if (cx - mx) ** 2 + (cy - my) ** 2 <= (rad + 4.0) ** 2:
                    return t, False
            elif (rx - 3.0) <= cx <= (rx + rw + 3.0) and (ry - 3.0) <= cy <= (ry + rh + 3.0):
                return t, False
        return None, False

    def get_selected_tile(self) -> dict | None:
        tiles = self._get_canvas_tiles()
        if not tiles:
            self.selected_tile_id = None
            return None
        for t in tiles:
            if t.get("id") == self.selected_tile_id:
                return t
        self.selected_tile_id = tiles[0].get("id")
        return tiles[0]

    def select_tile(self, tile_id: str | None, notify: bool = False) -> None:
        if tile_id:
            all_tiles = self._app.cfg.get("desktop_tiles") or []
            target_tile = next((t for t in all_tiles if t.get("id") == tile_id and t.get("enabled", True)), None)
            if target_tile is not None and not self._tile_matches_monitor(target_tile):
                tmon = str(target_tile.get("monitor", "primary"))
                switch_to = None
                if tmon == "primary" and self._mon_values:
                    switch_to = self._mon_values[0]
                elif tmon in self._mon_values:
                    switch_to = tmon
                if switch_to is not None:
                    self._active_monitor = switch_to
                    self._mon_syncing = True
                    try:
                        self._mon_dropdown.set_selected(self._mon_values.index(switch_to))
                    finally:
                        self._mon_syncing = False
        self.selected_tile_id = tile_id
        self._update_status_text()
        self._area.queue_draw()
        if notify and self._on_select:
            self._on_select(self.get_selected_tile())

    def center_selected(self, axis: str) -> bool:
        sel = self.get_selected_tile()
        if not sel:
            return False
        mon_w, mon_h = self._get_monitor_size()
        tx, ty, tw, th = _tile_monitor_rect(sel, mon_w, mon_h)
        max_x = float(max(0, mon_w - tw))
        max_y = float(max(0, mon_h - th))
        if not sel.get("free_pos", False):
            sel["free_pos"] = True
            sel["pos_x"] = round(tx / max_x, 4) if max_x > 0 else 0.0
            sel["pos_y"] = round(ty / max_y, 4) if max_y > 0 else 0.0
        if axis == "x":
            sel["pos_x"] = 0.5
            sel["offset_x"] = int(round(max_x / 2.0))
        elif axis == "y":
            sel["pos_y"] = 0.5
            sel["offset_y"] = int(round(max_y / 2.0))
        sel["anchor"] = "top-left"
        self.refresh()
        if self._on_moved:
            self._on_moved(sel)
        return True

    def auto_arrange(self) -> bool:
        """Neatly pack all enabled wallpaper widgets on this monitor into a tidy grid."""
        tiles = self._get_canvas_tiles()
        if not tiles:
            return False
        mon_w, mon_h = self._get_monitor_size()
        margin_x = 28
        margin_y = 28
        bottom_inset = 32
        for bar in self._app.cfg.get("bars") or []:
            if not bar.get("enabled", True) or not self._tile_matches_monitor(bar):
                continue
            edge = str(bar.get("edge", "top")).lower()
            bh = max(0, int(bar.get("height", 36)))
            if edge == "top":
                mt = max(0, int(bar.get("margin_top", 0)))
                margin_y = max(margin_y, mt + bh + 20)
            elif edge == "bottom":
                mb = max(0, int(bar.get("margin_bottom", 0)))
                bottom_inset = max(bottom_inset, mb + bh + 20)
            elif edge == "left":
                ml = max(0, int(bar.get("margin_left", 0)))
                margin_x = max(margin_x, ml + bh + 20)
        bottom_limit = max(margin_y + 64, mon_h - bottom_inset)
        gap = 20
        cur_x = margin_x
        cur_y = margin_y
        col_w = 0

        for t in tiles:
            shape = str(t.get("shape", "square")).lower()
            tw = max(80, int(t.get("width", 180)))
            th = tw if shape == "circle" else max(64, int(t.get("height", 180)))
            if cur_y != margin_y and (cur_y + th) > bottom_limit:
                cur_x += col_w + gap
                cur_y = margin_y
                col_w = 0
            max_x = float(max(0, mon_w - tw))
            max_y = float(max(0, mon_h - th))
            px = min(float(cur_x), max_x)
            py = min(float(cur_y), max_y)
            t["free_pos"] = True
            t["anchor"] = "top-left"
            t["pos_x"] = round(px / max_x, 4) if max_x > 0 else 0.0
            t["pos_y"] = round(py / max_y, 4) if max_y > 0 else 0.0
            t["offset_x"] = int(round(px))
            t["offset_y"] = int(round(py))
            cur_y += th + gap
            col_w = max(col_w, tw)

        self.refresh()
        if self._on_moved:
            self._on_moved(tiles[0])
        return True

    def refresh(self) -> None:
        self._sync_monitor_dropdown()
        mon_w, mon_h = self._get_monitor_size()
        self._res_chip.set_text(f"{mon_w} x {mon_h}")
        self.get_selected_tile()
        self._update_status_text()
        self._area.queue_draw()

    def _update_status_text(self) -> None:
        sel = self.get_selected_tile()
        if not sel:
            self._status_lbl.set_text("No wallpaper widgets on this screen yet. Click any widget card below to add one.")
            return
        mon_w, mon_h = self._get_monitor_size()
        tx, ty, tw, th = _tile_monitor_rect(sel, mon_w, mon_h)
        max_x = max(1.0, mon_w - tw)
        max_y = max(1.0, mon_h - th)
        px_pct = int(round((tx / max_x) * 100))
        py_pct = int(round((ty / max_y) * 100))
        shape_name = str(sel.get("shape", "square")).capitalize()
        ct_tag = " · Click Through" if sel.get("click_through", False) else ""
        self._status_lbl.set_text(
            f"Selected: {sel.get('title') or 'Widget'}  ·  {px_pct}% X, {py_pct}% Y  ·  {shape_name} ({int(tw)} x {int(th)} px){ct_tag}"
        )

    def _on_motion(self, _ctrl, x: float, y: float) -> None:
        hit, is_resize = self._hit_test(x, y)
        hit_id = hit.get("id") if hit else None
        if hit_id != self._hovered_tile_id or is_resize != self._hover_resize:
            self._hovered_tile_id = hit_id
            self._hover_resize = is_resize
            if is_resize:
                cursor_name = "nwse-resize"
            elif hit_id:
                cursor_name = "grab"
            else:
                cursor_name = "default"
            self._area.set_cursor(Gdk.Cursor.new_from_name(cursor_name, None))
            self._area.queue_draw()

    def _on_leave(self, _ctrl) -> None:
        if self._hovered_tile_id is not None or self._hover_resize:
            self._hovered_tile_id = None
            self._hover_resize = False
            self._area.set_cursor(None)
            self._area.queue_draw()

    def _on_click_pressed(self, _gesture, n_press: int, x: float, y: float) -> None:
        if n_press == 2:
            hit, is_resize = self._hit_test(x, y)
            if hit and not is_resize and self._on_activate:
                self._on_activate(hit)

    def _on_drag_begin(self, _gesture, start_x: float, start_y: float) -> None:
        hit, is_resize = self._hit_test(start_x, start_y)
        self._drag_did_move = False
        self._snap_x_guide = None
        self._snap_y_guide = None
        if not hit:
            self._drag_tile = None
            return
        self._drag_tile = hit
        self._drag_mode = "resize" if is_resize else "move"
        self._drag_snapshot = {k: hit.get(k, _MISSING) for k in _DRAG_SNAPSHOT_KEYS}
        self.selected_tile_id = hit.get("id")
        mon_w, mon_h = self._get_monitor_size()
        tx, ty, tw, th = _tile_monitor_rect(hit, mon_w, mon_h)
        self._drag_origin_tile_xy = (tx, ty)
        self._drag_origin_wh = (tw, th)
        self._area.set_cursor(Gdk.Cursor.new_from_name("nwse-resize" if is_resize else "grabbing", None))
        self._update_status_text()
        self._area.queue_draw()
        if self._on_select:
            self._on_select(hit)

    def _on_drag_update(self, _gesture, offset_x: float, offset_y: float) -> None:
        tile = self._drag_tile
        if not tile:
            return
        if abs(offset_x) > 2.0 or abs(offset_y) > 2.0:
            self._drag_did_move = True

        area_w = float(self._area.get_width() or 520)
        area_h = float(self._area.get_height() or 290)
        sx, sy, _sw, _sh, scale = self._screen_rect(area_w, area_h)
        if scale <= 0.001:
            return

        mon_w, mon_h = self._get_monitor_size()
        shape = str(tile.get("shape", "square")).lower()

        if self._drag_mode == "resize":
            ow, oh = self._drag_origin_wh
            new_w = max(80, min(1000, int(round((ow + offset_x / scale) / 4.0) * 4)))
            if shape == "circle":
                delta = (offset_x + offset_y) / (2.0 * scale)
                side = max(80, min(800, int(round((ow + delta) / 4.0) * 4)))
                new_w, new_h = side, side
            else:
                new_h = max(64, min(800, int(round((oh + offset_y / scale) / 4.0) * 4)))
            tile["width"] = new_w
            tile["height"] = new_h
            ox, oy = self._drag_origin_tile_xy
            max_x = float(max(0, mon_w - new_w))
            max_y = float(max(0, mon_h - new_h))
            clamped_x = max(0.0, min(max_x, ox))
            clamped_y = max(0.0, min(max_y, oy))
            tile["free_pos"] = True
            tile["anchor"] = "top-left"
            tile["pos_x"] = round(clamped_x / max_x, 4) if max_x > 0 else 0.0
            tile["pos_y"] = round(clamped_y / max_y, 4) if max_y > 0 else 0.0
            tile["offset_x"] = int(round(clamped_x))
            tile["offset_y"] = int(round(clamped_y))
            self._update_status_text()
            self._area.queue_draw()
            return

        tw = max(80, int(tile.get("width", 180)))
        th = tw if shape == "circle" else max(64, int(tile.get("height", 180)))

        new_x = self._drag_origin_tile_xy[0] + (offset_x / scale)
        new_y = self._drag_origin_tile_xy[1] + (offset_y / scale)

        max_x = float(max(0, mon_w - tw))
        max_y = float(max(0, mon_h - th))
        new_x = max(0.0, min(max_x, new_x))
        new_y = max(0.0, min(max_y, new_y))

        # Soft snap to monitor center lines
        snap_thresh = 24.0
        center_x = max_x / 2.0
        center_y = max_y / 2.0
        self._snap_x_guide = None
        self._snap_y_guide = None
        if abs(new_x - center_x) <= snap_thresh:
            new_x = center_x
            self._snap_x_guide = sx + (mon_w / 2.0) * scale
        if abs(new_y - center_y) <= snap_thresh:
            new_y = center_y
            self._snap_y_guide = sy + (mon_h / 2.0) * scale

        tile["free_pos"] = True
        tile["pos_x"] = round(new_x / max_x, 4) if max_x > 0 else 0.0
        tile["pos_y"] = round(new_y / max_y, 4) if max_y > 0 else 0.0
        tile["anchor"] = "top-left"
        tile["offset_x"] = int(round(new_x))
        tile["offset_y"] = int(round(new_y))

        self._update_status_text()
        self._area.queue_draw()

    def _restore_hover_cursor(self) -> None:
        if self._hover_resize:
            cursor_name = "nwse-resize"
        elif self._hovered_tile_id:
            cursor_name = "grab"
        else:
            cursor_name = "default"
        self._area.set_cursor(Gdk.Cursor.new_from_name(cursor_name, None))

    def _on_drag_end(self, _gesture, _offset_x: float, _offset_y: float) -> None:
        tile = self._drag_tile
        moved = self._drag_did_move
        self._drag_tile = None
        self._drag_snapshot = None
        self._drag_mode = "move"
        self._drag_did_move = False
        self._snap_x_guide = None
        self._snap_y_guide = None
        self._restore_hover_cursor()
        self._area.queue_draw()
        if tile and moved and self._on_moved:
            self._on_moved(tile)

    def _on_drag_cancel(self, _gesture, _sequence) -> None:
        tile = self._drag_tile
        snap = getattr(self, "_drag_snapshot", None)
        if tile is not None and isinstance(snap, dict):
            for k, v in snap.items():
                if v is _MISSING:
                    tile.pop(k, None)
                else:
                    tile[k] = v
        self._drag_tile = None
        self._drag_snapshot = None
        self._drag_mode = "move"
        self._drag_did_move = False
        self._snap_x_guide = None
        self._snap_y_guide = None
        self._restore_hover_cursor()
        self._update_status_text()
        self._area.queue_draw()

    def _draw(self, _area, cr: cairo.Context, width: int, height: int) -> None:
        w_f, h_f = float(width), float(height)
        sx, sy, sw, sh, scale = self._screen_rect(w_f, h_f)
        mon_w, mon_h = self._get_monitor_size()
        ar, ag, ab = self._get_accent_rgb()

        # Subtle outer canvas fill
        cr.set_source_rgba(0.06, 0.07, 0.10, 0.55)
        cr.rectangle(0, 0, w_f, h_f)
        cr.fill()

        # Virtual monitor wallpaper surface
        _rounded_rect_path(cr, sx, sy, sw, sh, 12.0)
        grad = cairo.LinearGradient(sx, sy, sx + sw, sy + sh)
        grad.add_color_stop_rgba(0.0, 0.09 + ar * 0.08, 0.10 + ag * 0.08, 0.15 + ab * 0.09, 1.0)
        grad.add_color_stop_rgba(0.55, 0.08, 0.09, 0.13, 1.0)
        grad.add_color_stop_rgba(1.0, 0.06 + ar * 0.05, 0.07 + ag * 0.05, 0.11 + ab * 0.08, 1.0)
        cr.set_source(grad)
        cr.fill_preserve()

        cr.save()
        cr.clip()

        # Subtle 4x4 alignment grid
        cr.set_line_width(1.0)
        for i in range(1, 4):
            gx = sx + (sw * i / 4.0)
            gy = sy + (sh * i / 4.0)
            alpha = 0.12 if i == 2 else 0.05
            cr.set_source_rgba(1.0, 1.0, 1.0, alpha)
            cr.move_to(gx, sy)
            cr.line_to(gx, sy + sh)
            cr.stroke()
            cr.move_to(sx, gy)
            cr.line_to(sx + sw, gy)
            cr.stroke()

        # Ghost preview of enabled bars matching the previewed monitor
        for bar in self._app.cfg.get("bars") or []:
            if not bar.get("enabled", True) or not self._tile_matches_monitor(bar):
                continue
            edge = str(bar.get("edge", "top")).lower()
            full_width = bool(bar.get("full_width", True))
            bh = max(6.0, float(bar.get("height", 36)) * scale)
            mt = float(bar.get("margin_top", 0)) * scale
            mb = float(bar.get("margin_bottom", 0)) * scale
            ml = float(bar.get("margin_left", 0)) * scale
            mr = float(bar.get("margin_right", 0)) * scale
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
            if edge in ("top", "bottom"):
                avail_w = max(20.0, sw - ml - mr)
                gw = avail_w if full_width else max(24.0, avail_w * 0.45)
                gx = sx + ml + (avail_w - gw) / 2.0
                gy = sy + mt if edge == "top" else sy + sh - mb - bh
                _rounded_rect_path(cr, gx, gy, gw, bh, 4.0)
            else:
                avail_h = max(20.0, sh - mt - mb)
                gh = avail_h if full_width else max(24.0, avail_h * 0.45)
                gy = sy + mt + (avail_h - gh) / 2.0
                gx = sx + ml if edge == "left" else sx + sw - mr - bh
                _rounded_rect_path(cr, gx, gy, bh, gh, 4.0)
            cr.fill()

        # Snap guides while dragging
        if self._snap_x_guide is not None:
            cr.set_source_rgba(ar, ag, ab, 0.78)
            cr.set_line_width(1.2)
            cr.set_dash([4.0, 3.0])
            cr.move_to(self._snap_x_guide, sy)
            cr.line_to(self._snap_x_guide, sy + sh)
            cr.stroke()
            cr.set_dash([])
        if self._snap_y_guide is not None:
            cr.set_source_rgba(ar, ag, ab, 0.78)
            cr.set_line_width(1.2)
            cr.set_dash([4.0, 3.0])
            cr.move_to(sx, self._snap_y_guide)
            cr.line_to(sx + sw, self._snap_y_guide)
            cr.stroke()
            cr.set_dash([])

        # Draw each wallpaper widget
        selected_handle: tuple[float, float] | None = None
        tiles = self._get_canvas_tiles()
        if not tiles:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.42)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12.0)
            msg = "Add a wallpaper widget below to drag it here"
            ext = cr.text_extents(msg)
            cr.move_to(sx + (sw - ext.width) / 2.0, sy + (sh + ext.height) / 2.0)
            cr.show_text(msg)
        else:
            theme_key = (self._app.cfg.get("ui") or {}).get("theme", "default")
            pal = THEME_PALETTES.get(theme_key, THEME_PALETTES["default"])
            theme_accent_hex = pal.get("accent") or "#3584e4"
            theme_accent_fg_hex = pal.get("accent_fg") or _contrast_fg(theme_accent_hex)
            ordered_tiles = [t for t in tiles if t.get("id") != self.selected_tile_id] + [
                t for t in tiles if t.get("id") == self.selected_tile_id
            ]
            for t in ordered_tiles:
                rx, ry, rw, rh = self._tile_box_in_screen(t, sx, sy, sw, sh, scale, mon_w, mon_h)
                shape = str(t.get("shape", "square")).lower()
                is_sel = t.get("id") == self.selected_tile_id
                is_hov = t.get("id") == self._hovered_tile_id

                if t.get("sync_accent", True):
                    tar, tag, tab = ar, ag, ab
                    t_accent_fg_hex = theme_accent_fg_hex
                else:
                    custom_hex = str(t.get("custom_accent") or "#3584e4")
                    tar, tag, tab = _hex_to_rgb01(custom_hex, (ar, ag, ab))
                    t_accent_fg_hex = _contrast_fg(custom_hex)

                use_accent_bg = bool(t.get("use_accent_bg", False))
                if use_accent_bg:
                    br, bg, bb = tar, tag, tab
                else:
                    br, bg, bb = _hex_to_rgb01(t.get("bg_color", "#1a1b26"), (0.12, 0.13, 0.18))
                raw_op = float(t.get("opacity", 0.86))
                op = 0.16 if raw_op <= 0.04 else max(0.28, raw_op)

                if shape == "circle":
                    rad = min(rw, rh) / 2.0
                    cx = rx + rw / 2.0
                    cy = ry + rh / 2.0
                    cr.new_sub_path()
                    cr.arc(cx, cy, rad, 0.0, 2.0 * math.pi)
                    cr.close_path()
                elif shape == "pill":
                    _rounded_rect_path(cr, rx, ry, rw, rh, min(rw, rh) / 2.0)
                else:
                    r_px = float(t.get("border_radius", 20)) * scale
                    _rounded_rect_path(cr, rx, ry, rw, rh, max(3.0, r_px))

                cr.set_source_rgba(br, bg, bb, op)
                cr.fill_preserve()

                if is_sel:
                    cr.set_source_rgba(ar, ag, ab, 1.0)
                    cr.set_line_width(2.2)
                elif is_hov:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.65)
                    cr.set_line_width(1.5)
                else:
                    if raw_op <= 0.04:
                        cr.set_dash([3.0, 2.0])
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.30)
                    cr.set_line_width(1.0)
                cr.stroke_preserve()
                cr.set_dash([])

                # Clip widget type badge + full title inside the tile's shape path
                cr.save()
                cr.clip()
                if use_accent_bg:
                    fr, fg, fb = _hex_to_rgb01(t_accent_fg_hex, (1.0, 1.0, 1.0))
                else:
                    fr, fg, fb = _hex_to_rgb01(t.get("fg_color", "#eceff4"), (0.93, 0.94, 0.96))
                badge = TYPE_BADGES.get(str(t.get("type", "")), "TILE")
                label = str(t.get("title") or "Widget").strip() or "Widget"
                avail_w = max(16.0, rw * 0.80 - 6.0) if shape == "circle" else max(18.0, rw - 8.0)

                def _fit_lines(text: str, max_fs: float, min_fs: float) -> tuple[str, float]:
                    fs = max_fs
                    while fs > min_fs:
                        cr.set_font_size(fs)
                        if cr.text_extents(text).width <= avail_w:
                            return text, fs
                        fs -= 0.5
                    cr.set_font_size(min_fs)
                    if cr.text_extents(text).width <= avail_w:
                        return text, min_fs
                    ell = "…"
                    trimmed = text
                    while len(trimmed) > 1 and cr.text_extents(trimmed + ell).width > avail_w:
                        trimmed = trimmed[:-1]
                    return (trimmed.rstrip() + ell) if trimmed else ell, min_fs

                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                if rh >= 38.0:
                    cr.set_font_size(max(6.5, min(8.5, rh * 0.16)))
                    cr.set_source_rgba(fr if use_accent_bg else tar, fg if use_accent_bg else tag, fb if use_accent_bg else tab, 0.92)
                    b_ext = cr.text_extents(badge)
                    cr.move_to(rx + (rw - b_ext.width) / 2.0, ry + rh * 0.34)
                    cr.show_text(badge)

                    fitted, fs = _fit_lines(label, max(8.0, min(10.5, rh * 0.21)), 5.8)
                    cr.set_font_size(fs)
                    cr.set_source_rgba(fr, fg, fb, 0.95)
                    ext = cr.text_extents(fitted)
                    cr.move_to(rx + (rw - ext.width) / 2.0, ry + rh * 0.68)
                    cr.show_text(fitted)
                else:
                    fitted, fs = _fit_lines(label, max(7.5, min(10.0, rh * 0.34)), 5.8)
                    cr.set_font_size(fs)
                    cr.set_source_rgba(fr, fg, fb, 0.95)
                    ext = cr.text_extents(fitted)
                    cr.move_to(rx + (rw - ext.width) / 2.0, ry + (rh + ext.height) / 2.0)
                    cr.show_text(fitted)
                cr.restore()

                if is_sel:
                    selected_handle = (rx + rw, ry + rh)

        cr.restore()

        # Monitor outer bezel outline
        _rounded_rect_path(cr, sx, sy, sw, sh, 12.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.20)
        cr.set_line_width(1.4)
        cr.stroke()

        # Draw selected tile resize handle outside the monitor clip so edge handles aren't clipped
        if selected_handle is not None:
            hx, hy = selected_handle
            cr.new_sub_path()
            cr.arc(hx, hy, 5.2, 0.0, 2.0 * math.pi)
            cr.close_path()
            cr.set_source_rgba(ar, ag, ab, 1.0)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.95)
            cr.set_line_width(1.4)
            cr.stroke()
