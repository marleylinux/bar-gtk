"""Gtk4LayerShell live Wayland bar daemon with multi monitor and live IPC reload."""
import logging
import logging.handlers
import os
import signal
import sys
import threading
import uuid

import cairo
import init_gi
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import bar_modules
import config as config_mod
import desktop_tiles
import ipc
import sni_tray
import styles
import wm
from constants import APP_NAME, DAEMON_APP_ID

if init_gi.HAS_LAYER_SHELL:
    from gi.repository import Gtk4LayerShell
else:
    Gtk4LayerShell = None

log = logging.getLogger(__name__)


def _parse_workspace_filter(raw: str | None) -> set[str]:
    """Parse comma or space separated workspace pins into a normalized lowercase set."""
    txt = str(raw or "").strip().lower()
    if not txt or txt in ("all", "*"):
        return set()
    return {tok.strip() for tok in txt.replace(",", " ").split() if tok.strip()}


def _matches_workspace(raw_filter: str | None, active_ids: set[str]) -> bool:
    pins = _parse_workspace_filter(raw_filter)
    if not pins:
        return True
    if not active_ids:
        return True
    return bool(pins & active_ids)


def _apply_layer_anchor(win: Gtk.Window, anchor: str, ox: int, oy: int) -> None:
    if anchor.startswith("top"):
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.TOP, oy)
    elif anchor.startswith("bottom"):
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.BOTTOM, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.BOTTOM, oy)

    if anchor.endswith("left"):
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.LEFT, ox)
    elif anchor.endswith("right"):
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.RIGHT, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.RIGHT, ox)


class BarWindow:
    """One live layer shell window bound to one monitor and one bar config."""

    def __init__(self, app: Adw.Application, bar_cfg: dict, full_cfg: dict, monitor: Gdk.Monitor | None):
        self._app = app
        self.bar_cfg = bar_cfg
        self.monitor = monitor
        self.monitor_name = monitor.get_connector() if monitor else None
        self.modules: list[bar_modules.BarModule] = []
        self._auto_hide = bool(bar_cfg.get("auto_hide", False))
        self._edge = str(bar_cfg.get("edge", "top")).lower()
        self._revealer: Gtk.Revealer | None = None
        self._shell: Gtk.Widget | None = None
        self._hide_timer_id: int | None = None
        self._hovered = False
        self._destroyed = False

        self.win = Gtk.Window(application=app)
        self.win.set_decorated(False)
        bar_id = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(bar_cfg.get("id") or "main"))
        self.win.add_css_class("bar-gtk-surface")
        self.win.add_css_class(f"bar-id-{bar_id}")

        edge = self._edge
        is_vertical = edge in ("left", "right")
        orientation = Gtk.Orientation.VERTICAL if is_vertical else Gtk.Orientation.HORIZONTAL

        height = max(20, int(bar_cfg.get("height", 36)))
        if not self._auto_hide:
            if is_vertical:
                self.win.set_default_size(height, -1)
            else:
                self.win.set_default_size(-1, height)

        self._configure_layer_shell(edge, is_vertical)
        self._build_contents(full_cfg, orientation)
        self.win.present()

    def _configure_layer_shell(self, edge: str, is_vertical: bool) -> None:
        if Gtk4LayerShell is None or not Gtk4LayerShell.is_supported():
            log.warning("Gtk4LayerShell is not supported on this display; showing regular window")
            return

        Gtk4LayerShell.init_for_window(self.win)
        Gtk4LayerShell.set_namespace(self.win, "bar-gtk")

        layer_map = {
            "background": Gtk4LayerShell.Layer.BACKGROUND,
            "bottom": Gtk4LayerShell.Layer.BOTTOM,
            "top": Gtk4LayerShell.Layer.TOP,
            "overlay": Gtk4LayerShell.Layer.OVERLAY,
        }
        layer = layer_map.get(str(self.bar_cfg.get("layer", "top")).lower(), Gtk4LayerShell.Layer.TOP)
        Gtk4LayerShell.set_layer(self.win, layer)

        if self.monitor is not None:
            Gtk4LayerShell.set_monitor(self.win, self.monitor)

        full_width = bool(self.bar_cfg.get("full_width", True))
        if edge == "top":
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.TOP, True)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.LEFT, full_width)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.RIGHT, full_width)
        elif edge == "bottom":
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.BOTTOM, True)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.LEFT, full_width)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.RIGHT, full_width)
        elif edge == "left":
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.LEFT, True)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.TOP, full_width)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.BOTTOM, full_width)
        elif edge == "right":
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.RIGHT, True)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.TOP, full_width)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.BOTTOM, full_width)

        Gtk4LayerShell.set_margin(
            self.win,
            Gtk4LayerShell.Edge.TOP,
            0 if (self._auto_hide and edge == "top") else int(self.bar_cfg.get("margin_top", 0)),
        )
        Gtk4LayerShell.set_margin(
            self.win,
            Gtk4LayerShell.Edge.BOTTOM,
            0 if (self._auto_hide and edge == "bottom") else int(self.bar_cfg.get("margin_bottom", 0)),
        )
        Gtk4LayerShell.set_margin(
            self.win,
            Gtk4LayerShell.Edge.LEFT,
            0 if (self._auto_hide and edge == "left") else int(self.bar_cfg.get("margin_left", 0)),
        )
        Gtk4LayerShell.set_margin(
            self.win,
            Gtk4LayerShell.Edge.RIGHT,
            0 if (self._auto_hide and edge == "right") else int(self.bar_cfg.get("margin_right", 0)),
        )

        if self.bar_cfg.get("exclusive_zone", True) and not self._auto_hide:
            Gtk4LayerShell.auto_exclusive_zone_enable(self.win)
        else:
            Gtk4LayerShell.set_exclusive_zone(self.win, 0)

        Gtk4LayerShell.set_keyboard_mode(self.win, Gtk4LayerShell.KeyboardMode.NONE)

    def _build_contents(self, full_cfg: dict, orientation: Gtk.Orientation) -> None:
        spacing = max(0, int(self.bar_cfg.get("module_spacing", 6)))
        shell = Gtk.CenterBox()
        shell.set_orientation(orientation)
        shell.add_css_class("bar-shell")
        self._shell = shell

        start_box = Gtk.Box(orientation=orientation, spacing=spacing)
        center_box = Gtk.Box(orientation=orientation, spacing=spacing)
        end_box = Gtk.Box(orientation=orientation, spacing=spacing)

        for entry in self.bar_cfg.get("modules_left") or []:
            mod = bar_modules.build_module(entry, full_cfg, orientation, self.monitor_name)
            if mod:
                self.modules.append(mod)
                start_box.append(mod.widget)

        for entry in self.bar_cfg.get("modules_center") or []:
            mod = bar_modules.build_module(entry, full_cfg, orientation, self.monitor_name)
            if mod:
                self.modules.append(mod)
                center_box.append(mod.widget)

        for entry in self.bar_cfg.get("modules_right") or []:
            mod = bar_modules.build_module(entry, full_cfg, orientation, self.monitor_name)
            if mod:
                self.modules.append(mod)
                end_box.append(mod.widget)

        shell.set_start_widget(start_box)
        shell.set_center_widget(center_box)
        shell.set_end_widget(end_box)

        # Right click empty space on the bar for quick Studio / Reload / Widgets menu
        empty_targets = {shell, start_box, center_box, end_box}
        bar_rclick = Gtk.GestureClick.new()
        bar_rclick.set_button(3)
        bar_rclick.connect("pressed", lambda _g, _n, x, y: self._on_bar_right_click(shell, empty_targets, x, y))
        shell.add_controller(bar_rclick)

        if self._auto_hide:
            is_vert = orientation == Gtk.Orientation.VERTICAL
            height = max(20, int(self.bar_cfg.get("height", 36)))
            if is_vert:
                shell.set_size_request(height, -1)
            else:
                shell.set_size_request(-1, height)

            # Apply the anchored edge gap on the shell inside the revealer so the window
            # stays flush with the screen edge and never jumps away from the cursor on hover
            if self._edge == "top":
                shell.set_margin_top(max(0, int(self.bar_cfg.get("margin_top", 0))))
            elif self._edge == "bottom":
                shell.set_margin_bottom(max(0, int(self.bar_cfg.get("margin_bottom", 0))))
            elif self._edge == "left":
                shell.set_margin_left(max(0, int(self.bar_cfg.get("margin_left", 0))))
            elif self._edge == "right":
                shell.set_margin_right(max(0, int(self.bar_cfg.get("margin_right", 0))))

            outer_orient = Gtk.Orientation.HORIZONTAL if is_vert else Gtk.Orientation.VERTICAL
            outer = Gtk.Box(orientation=outer_orient, spacing=0)

            hotspot = Gtk.Box()
            if is_vert:
                hotspot.set_size_request(3, -1)
                hotspot.set_vexpand(True)
            else:
                hotspot.set_size_request(-1, 3)
                hotspot.set_hexpand(True)

            rev = Gtk.Revealer()
            trans_map = {
                "top": Gtk.RevealerTransitionType.SLIDE_DOWN,
                "bottom": Gtk.RevealerTransitionType.SLIDE_UP,
                "left": Gtk.RevealerTransitionType.SLIDE_RIGHT,
                "right": Gtk.RevealerTransitionType.SLIDE_LEFT,
            }
            rev.set_transition_type(trans_map.get(self._edge, Gtk.RevealerTransitionType.SLIDE_DOWN))
            rev.set_transition_duration(180)
            rev.set_child(shell)
            rev.set_reveal_child(True)
            self._revealer = rev

            if self._edge in ("top", "left"):
                outer.append(hotspot)
                outer.append(rev)
            else:
                outer.append(rev)
                outer.append(hotspot)

            motion = Gtk.EventControllerMotion.new()
            motion.connect("enter", self._on_pointer_enter)
            motion.connect("leave", self._on_pointer_leave)
            self.win.add_controller(motion)

            self.win.set_child(outer)
            self._schedule_auto_hide(1200)
        else:
            self.win.set_child(shell)

    def _has_open_popover(self) -> bool:
        def _walk(w: Gtk.Widget | None) -> bool:
            if w is None:
                return False
            if isinstance(w, Gtk.Popover) and w.get_visible():
                return True
            if isinstance(w, Gtk.MenuButton):
                pop = w.get_popover()
                if pop is not None and pop.get_visible():
                    return True
            child = w.get_first_child()
            while child is not None:
                if _walk(child):
                    return True
                child = child.get_next_sibling()
            return False

        return _walk(self.win.get_child())

    def _cancel_hide_timer(self) -> None:
        if self._hide_timer_id is not None:
            try:
                GLib.source_remove(self._hide_timer_id)
            except Exception:
                pass
            self._hide_timer_id = None

    def _schedule_auto_hide(self, delay_ms: int | None = None) -> None:
        self._cancel_hide_timer()
        ms = delay_ms if delay_ms is not None else max(50, min(5000, int(self.bar_cfg.get("auto_hide_delay", 600))))
        self._hide_timer_id = GLib.timeout_add(ms, self._do_auto_hide)

    def _do_auto_hide(self) -> bool:
        self._hide_timer_id = None
        if self._destroyed:
            return False
        if self._hovered or self._has_open_popover():
            if not self._hovered:
                self._schedule_auto_hide(400)
            return False
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        return False

    def _on_pointer_enter(self, *_args) -> None:
        if self._destroyed:
            return
        self._hovered = True
        self._cancel_hide_timer()
        if self._revealer is not None and not self._revealer.get_reveal_child():
            self._revealer.set_reveal_child(True)

    def _on_pointer_leave(self, *_args) -> None:
        if self._destroyed:
            return
        self._hovered = False
        self._schedule_auto_hide()

    def _on_bar_right_click(self, shell: Gtk.Widget, empty_targets: set, x: float, y: float) -> None:
        if self._destroyed or not shell.get_mapped() or shell.get_root() is None:
            return
        picked = shell.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked not in empty_targets:
            return

        bar_modules._unparent_popovers(shell)
        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pop.set_parent(shell)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(lambda pop_w=p: (pop_w.unparent(), False)[1] if pop_w.get_parent() is not None else False))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_size_request(195, -1)

        def _open_studio():
            bar_modules._launch_studio()

        def _add_btn(label: str, icon_name: str, fn):
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.append(Gtk.Image.new_from_icon_name(icon_name))
            lbl = Gtk.Label(label=label)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            row.append(lbl)
            b.set_child(row)
            b.connect("clicked", lambda _b: (pop.popdown(), fn()))
            box.append(b)

        _add_btn("Open bar-gtk Studio", "preferences-system-symbolic", _open_studio)
        _add_btn("Reload Bar", "view-refresh-symbolic", lambda: self._app.schedule_reload())
        _add_btn("Toggle Wallpaper Widgets", "view-grid-symbolic", lambda: self._app._toggle_tiles_visibility())

        pop.set_child(box)
        pop.popup()

    def notify_workspaces(self) -> None:
        for mod in self.modules:
            mod.refresh_workspaces()

    def notify_window(self) -> None:
        for mod in self.modules:
            mod.refresh_window()

    def apply_workspace_visibility(self, active_ids: set[str]) -> None:
        vis = _matches_workspace(self.bar_cfg.get("workspaces"), active_ids)
        if not vis:
            self._hovered = False
            self._cancel_hide_timer()
        if self.win.get_visible() != vis:
            self.win.set_visible(vis)

    def destroy(self) -> None:
        self._destroyed = True
        self._cancel_hide_timer()
        if self._shell is not None:
            bar_modules._unparent_popovers(self._shell)
        for mod in self.modules:
            mod.cleanup()
        self.modules.clear()
        try:
            self.win.close()
        except Exception:
            pass
        self._cancel_hide_timer()


def _enable_click_through(win: Gtk.Window) -> None:
    """Apply an empty Wayland input region so pointer clicks pass straight through."""
    empty_region = cairo.Region()

    def _apply(_obj=None, *_args):
        surf = win.get_surface()
        if surf is not None:
            try:
                surf.set_input_region(empty_region)
            except Exception:
                pass

    def _on_map(_w):
        _apply()
        surf = win.get_surface()
        if surf is not None and not getattr(surf, "_bar_gtk_ct_hooked", False):
            surf._bar_gtk_ct_hooked = True
            surf.connect("layout", _apply)

    win.connect("map", _on_map)


class DesktopTileWindow:
    """One live Wayland layer shell desktop tile (defaults under open apps)."""

    def __init__(
        self,
        app: Adw.Application,
        tile_cfg: dict,
        monitor: Gdk.Monitor | None,
        full_cfg: dict | None = None,
        visible: bool = True,
    ):
        self._app = app
        self._destroyed = False
        self.tile_cfg = tile_cfg
        self.monitor = monitor
        self.monitor_name = monitor.get_connector() if monitor else None
        self.tile = desktop_tiles.build_desktop_tile(tile_cfg, full_cfg=full_cfg, monitor_name=self.monitor_name)

        self.win = Gtk.Window(application=app)
        self.win.set_decorated(False)
        tile_id = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(tile_cfg.get("id") or "tile"))
        self.win.add_css_class("bar-gtk-tile-surface")
        self.win.add_css_class(f"tile-id-{tile_id}")

        shape = str(tile_cfg.get("shape", "square")).lower()
        w = max(80, int(tile_cfg.get("width", 180)))
        h = max(64, int(tile_cfg.get("height", 180)))
        if shape == "circle":
            h = w
        self._tile_w = w
        self._tile_h = h
        self.win.set_default_size(w, h)

        self._configure_layer_shell()
        self.win.set_child(self.tile.widget)
        if bool(tile_cfg.get("click_through", False)):
            self.tile.widget.set_can_target(False)
            _enable_click_through(self.win)
        else:
            tile_rclick = Gtk.GestureClick.new()
            tile_rclick.set_button(3)
            tile_rclick.connect("pressed", lambda _g, _n, x, y: self._on_tile_right_click(x, y))
            self.tile.widget.add_controller(tile_rclick)
        if visible:
            self.win.present()
        else:
            self.win.set_visible(False)

    def _is_interactive_descendant(self, widget: Gtk.Widget | None) -> bool:
        cur = widget
        while cur is not None and cur is not self.tile.widget:
            if isinstance(cur, (Gtk.Button, Gtk.MenuButton, Gtk.Scale, Gtk.Switch, Gtk.Entry)):
                return True
            cur = cur.get_parent()
        return False

    def _on_tile_right_click(self, x: float, y: float) -> None:
        if self._destroyed or not self.tile.widget.get_mapped() or self.tile.widget.get_root() is None:
            return
        picked = self.tile.widget.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is None or self._is_interactive_descendant(picked):
            return

        bar_modules._unparent_popovers(self.tile.widget)
        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pop.set_parent(self.tile.widget)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect(
            "closed",
            lambda p: GLib.idle_add(
                lambda pop_w=p: (pop_w.unparent(), False)[1] if pop_w.get_parent() is not None else False
            ),
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_size_request(195, -1)

        def _add_btn(label: str, icon_name: str, fn):
            b = Gtk.Button()
            b.add_css_class("flat")
            b.add_css_class("bar-power-action")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.append(Gtk.Image.new_from_icon_name(icon_name))
            lbl = Gtk.Label(label=label)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            row.append(lbl)
            b.set_child(row)
            b.connect("clicked", lambda _b: (pop.popdown(), fn()))
            box.append(b)

        _add_btn("Open bar-gtk Studio", "preferences-system-symbolic", bar_modules._launch_studio)
        _add_btn("Reload Bar", "view-refresh-symbolic", lambda: self._app.schedule_reload())
        _add_btn("Toggle Wallpaper Widgets", "view-grid-symbolic", lambda: self._app._toggle_tiles_visibility())

        pop.set_child(box)
        pop.popup()

    def _configure_layer_shell(self) -> None:
        if Gtk4LayerShell is None or not Gtk4LayerShell.is_supported():
            return

        Gtk4LayerShell.init_for_window(self.win)
        Gtk4LayerShell.set_namespace(self.win, "bar-gtk-tile")

        layer_map = {
            "background": Gtk4LayerShell.Layer.BACKGROUND,
            "bottom": Gtk4LayerShell.Layer.BOTTOM,
            "top": Gtk4LayerShell.Layer.TOP,
            "overlay": Gtk4LayerShell.Layer.OVERLAY,
        }
        layer = layer_map.get(str(self.tile_cfg.get("layer", "bottom")).lower(), Gtk4LayerShell.Layer.BOTTOM)
        Gtk4LayerShell.set_layer(self.win, layer)

        if self.monitor is not None:
            Gtk4LayerShell.set_monitor(self.win, self.monitor)

        if self.tile_cfg.get("free_pos", False):
            mon_w, mon_h = 1920, 1080
            if self.monitor is not None:
                try:
                    geom = self.monitor.get_geometry()
                    if geom.width > 100 and geom.height > 100:
                        mon_w, mon_h = int(geom.width), int(geom.height)
                except Exception:
                    pass
            px_frac = max(0.0, min(1.0, float(self.tile_cfg.get("pos_x", 0.04))))
            py_frac = max(0.0, min(1.0, float(self.tile_cfg.get("pos_y", 0.12))))
            px = int(round(px_frac * max(0, mon_w - self._tile_w)))
            py = int(round(py_frac * max(0, mon_h - self._tile_h)))
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.TOP, True)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.LEFT, True)
            Gtk4LayerShell.set_margin(self.win, Gtk4LayerShell.Edge.LEFT, px)
            Gtk4LayerShell.set_margin(self.win, Gtk4LayerShell.Edge.TOP, py)
        else:
            anchor = str(self.tile_cfg.get("anchor", "top-left")).lower()
            ox = max(0, int(self.tile_cfg.get("offset_x", 24)))
            oy = max(0, int(self.tile_cfg.get("offset_y", 64)))
            _apply_layer_anchor(self.win, anchor, ox, oy)

        # Desktop tiles never reserve exclusive screen space
        Gtk4LayerShell.set_exclusive_zone(self.win, 0)
        Gtk4LayerShell.set_keyboard_mode(self.win, Gtk4LayerShell.KeyboardMode.NONE)

    def apply_workspace_visibility(self, active_ids: set[str], board_visible: bool = True) -> None:
        vis = board_visible and _matches_workspace(self.tile_cfg.get("workspaces"), active_ids)
        if self.win.get_visible() != vis:
            if vis:
                self.win.present()
            else:
                self.win.set_visible(False)

    def notify_workspaces(self) -> None:
        self.tile.refresh_workspaces()

    def notify_window(self) -> None:
        self.tile.refresh_window()

    def destroy(self) -> None:
        self._destroyed = True
        bar_modules._unparent_popovers(self.tile.widget)
        self.tile.cleanup()
        try:
            self.win.close()
        except Exception:
            pass


class BarDaemonApp(Adw.Application):
    """Background Wayland bar host process managed via local IPC."""

    def __init__(self):
        super().__init__(
            application_id=DAEMON_APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.cfg: dict = {}
        self._instance_id = uuid.uuid4().hex
        self.bar_windows: list[BarWindow] = []
        self.tile_windows: list[DesktopTileWindow] = []
        self._tiles_visible = True
        self._ws_vis_busy = False
        self._ws_vis_pending = False
        self._layer_shell_supported = False
        self.css_provider = Gtk.CssProvider()
        self.custom_css_provider = Gtk.CssProvider()
        self.theme_provider = Gtk.CssProvider()
        self.ipc_server: ipc.IpcServer | None = None
        self.wm_monitor: wm.WmEventMonitor | None = None
        self._monitors_model = None
        self._reload_timer_id: int | None = None
        self._activated = False
        self._want_reexec = False
        self._shutting_down = False
        self._tiles_persist_lock = threading.Lock()
        self.css_provider.connect("parsing-error", self._on_css_error)
        self.custom_css_provider.connect("parsing-error", self._on_custom_css_error)

    def _on_css_error(self, _provider, section, error) -> None:
        loc = section.get_start_location()
        log.warning("Bar CSS error (line %d): %s", loc.lines + 1, error.message)

    def _on_custom_css_error(self, _provider, section, error) -> None:
        loc = section.get_start_location()
        log.warning("Custom CSS error (line %d): %s", loc.lines + 1, error.message)

    def schedule_reload(self, delay_ms: int = 60) -> bool:
        if self._shutting_down:
            return False
        if self._reload_timer_id is not None:
            GLib.source_remove(self._reload_timer_id)
        self._reload_timer_id = GLib.timeout_add(max(10, int(delay_ms)), self._run_scheduled_reload)
        return False

    def _run_scheduled_reload(self) -> bool:
        self._reload_timer_id = None
        if self._shutting_down:
            return False
        self.reload_bars()
        return False

    def do_activate(self) -> None:
        if self._activated:
            self.schedule_reload()
            return
        self._activated = True
        self.hold()
        wm._ensure_wm_env()
        if wm.detect_wm() == "hyprland":
            threading.Thread(target=wm._is_hyprland_lua, daemon=True).start()
        sm = Adw.StyleManager.get_default()
        scheme = wm.detect_color_scheme()
        if scheme == "prefer-light":
            sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        elif scheme == "prefer-dark":
            sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        elif scheme == "default":
            sm.set_color_scheme(Adw.ColorScheme.DEFAULT)
        else:
            sm.set_color_scheme(Adw.ColorScheme.PREFER_DARK)
        self._layer_shell_supported = bool(Gtk4LayerShell and Gtk4LayerShell.is_supported())
        GLib.set_application_name(f"{APP_NAME} daemon")

        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.theme_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 10,
            )
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.custom_css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_USER,
            )
            self._monitors_model = display.get_monitors()
            if self._monitors_model is not None:
                self._monitors_model.connect("items-changed", lambda *_a: self.schedule_reload(delay_ms=250))

        self.ipc_server = ipc.IpcServer(self._handle_ipc)
        self.ipc_server.start()

        self.wm_monitor = wm.WmEventMonitor(
            on_workspace_event=lambda: GLib.idle_add(self._broadcast_workspaces),
            on_window_event=lambda: GLib.idle_add(self._broadcast_window),
        )
        self.wm_monitor.start()

        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_signal)

        self.reload_bars()

    def _on_signal(self) -> bool:
        self.quit()
        return False

    def _handle_ipc(self, cmd: str) -> dict:
        if cmd == "ping":
            return {"ok": True}
        if cmd == "status":
            return {
                "ok": True,
                "instance_id": self._instance_id,
                "bars_active": len(self.bar_windows),
                "tiles_active": len(self.tile_windows),
                "tiles_visible": self._tiles_visible,
                "wm": wm.detect_wm(),
                "layer_shell": self._layer_shell_supported,
                "code_fingerprint": ipc.CODE_FINGERPRINT,
                "src_dir": os.path.dirname(os.path.abspath(__file__)),
            }
        if cmd == "toggle_tiles":
            GLib.idle_add(self._toggle_tiles_visibility)
            return {"ok": True}
        if cmd == "reload":
            GLib.idle_add(self.schedule_reload)
            return {"ok": True}
        if cmd == "reexec":
            self._want_reexec = True
            GLib.timeout_add(30, lambda: (self.quit(), False)[1])
            return {"ok": True}
        if cmd == "stop":
            GLib.timeout_add(30, lambda: (self.quit(), False)[1])
            return {"ok": True}
        return {"ok": False, "error": f"Unknown command: {cmd}"}

    def _toggle_tiles_visibility(self) -> bool:
        if self._shutting_down:
            return False
        self._tiles_visible = not self._tiles_visible
        new_vis = self._tiles_visible
        self.cfg["tiles_visible"] = new_vis

        def _persist():
            with self._tiles_persist_lock:
                try:
                    latest = config_mod.load_config()
                    latest["tiles_visible"] = self._tiles_visible
                    config_mod.save_config(latest)
                except Exception as e:
                    log.debug("Failed to persist tiles_visible: %s", e)

        threading.Thread(target=_persist, daemon=True).start()
        self._sync_workspace_visibility_async()
        return False

    def _broadcast_workspaces(self) -> bool:
        if self._shutting_down:
            return False
        for bw in self.bar_windows:
            bw.notify_workspaces()
        for tw in self.tile_windows:
            tw.notify_workspaces()
        self._sync_workspace_visibility_async()
        return False

    def _sync_workspace_visibility_async(self) -> None:
        if self._shutting_down:
            return
        has_ws_filter = any(
            _parse_workspace_filter(bw.bar_cfg.get("workspaces")) for bw in self.bar_windows
        ) or any(
            _parse_workspace_filter(tw.tile_cfg.get("workspaces")) for tw in self.tile_windows
        )
        if not has_ws_filter:
            for bw in self.bar_windows:
                bw.apply_workspace_visibility(set())
            for tw in self.tile_windows:
                tw.apply_workspace_visibility(set(), self._tiles_visible)
            return
        if self._ws_vis_busy:
            self._ws_vis_pending = True
            return
        self._ws_vis_busy = True
        self._ws_vis_pending = False

        def worker():
            try:
                ws_list = wm.get_workspaces()
                per_mon: dict[str, set[str]] = {}
                all_active: set[str] = set()
                for ws in ws_list:
                    if ws.get("active"):
                        tokens = {str(ws.get("id", "")).lower(), str(ws.get("name", "")).lower()}
                        tokens.discard("")
                        all_active |= tokens
                        mon = str(ws.get("monitor") or "")
                        if mon:
                            per_mon.setdefault(mon, set()).update(tokens)
            except Exception:
                per_mon, all_active = {}, set()
            if not self._shutting_down:
                GLib.idle_add(self._apply_workspace_visibility, per_mon, all_active)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_workspace_visibility(self, per_mon: dict[str, set[str]], all_active: set[str]) -> bool:
        self._ws_vis_busy = False
        if self._shutting_down:
            return False
        for bw in self.bar_windows:
            active_set = per_mon.get(bw.monitor_name or "", all_active)
            bw.apply_workspace_visibility(active_set)
        for tw in self.tile_windows:
            mon_name = tw.monitor.get_connector() if tw.monitor else ""
            active_set = per_mon.get(mon_name or "", all_active)
            tw.apply_workspace_visibility(active_set, self._tiles_visible)
        if self._ws_vis_pending:
            self._ws_vis_pending = False
            self._sync_workspace_visibility_async()
        return False

    def _broadcast_window(self) -> bool:
        if self._shutting_down:
            return False
        for bw in self.bar_windows:
            bw.notify_window()
        for tw in self.tile_windows:
            tw.notify_window()
        return False

    def _get_gdk_monitors(self) -> list[Gdk.Monitor]:
        display = Gdk.Display.get_default()
        if not display:
            return []
        model = display.get_monitors()
        return [model.get_item(i) for i in range(model.get_n_items()) if model.get_item(i) is not None]

    def reload_bars(self) -> bool:
        for bw in self.bar_windows:
            bw.destroy()
        self.bar_windows.clear()
        for tw in self.tile_windows:
            tw.destroy()
        self.tile_windows.clear()

        self.cfg = config_mod.load_config()
        theme_key = (self.cfg.get("ui") or {}).get("theme", "default")
        self.theme_provider.load_from_string(styles.build_theme_css(theme_key))

        all_css = []
        custom_css = self.cfg.get("custom_css", "")
        gdk_monitors = self._get_gdk_monitors()

        enabled_bars = [b for b in (self.cfg.get("bars") or []) if b.get("enabled", True)]
        enabled_tiles = [t for t in (self.cfg.get("desktop_tiles") or []) if t.get("enabled", True)]
        self._tiles_visible = bool(self.cfg.get("tiles_visible", True))

        for bar_cfg in enabled_bars:
            all_css.append(styles.build_bar_css(bar_cfg, theme_key))
        for tile_cfg in enabled_tiles:
            all_css.append(styles.build_tile_css(tile_cfg, theme_key))
        self.css_provider.load_from_string("\n".join(all_css))
        self.custom_css_provider.load_from_string(custom_css if custom_css and custom_css.strip() else "")

        for bar_cfg in enabled_bars:
            target = str(bar_cfg.get("monitor", "all"))

            if not gdk_monitors:
                self.bar_windows.append(BarWindow(self, bar_cfg, self.cfg, None))
                continue

            if target == "all":
                for mon in gdk_monitors:
                    self.bar_windows.append(BarWindow(self, bar_cfg, self.cfg, mon))
            elif target == "primary":
                self.bar_windows.append(BarWindow(self, bar_cfg, self.cfg, gdk_monitors[0]))
            else:
                matched = [m for m in gdk_monitors if m.get_connector() == target]
                for mon in matched:
                    self.bar_windows.append(BarWindow(self, bar_cfg, self.cfg, mon))

        for tile_cfg in enabled_tiles:
            target = str(tile_cfg.get("monitor", "primary"))
            if not gdk_monitors:
                self.tile_windows.append(
                    DesktopTileWindow(self, tile_cfg, None, full_cfg=self.cfg, visible=self._tiles_visible)
                )
                continue
            if target == "all":
                for mon in gdk_monitors:
                    self.tile_windows.append(
                        DesktopTileWindow(self, tile_cfg, mon, full_cfg=self.cfg, visible=self._tiles_visible)
                    )
            elif target == "primary":
                self.tile_windows.append(
                    DesktopTileWindow(self, tile_cfg, gdk_monitors[0], full_cfg=self.cfg, visible=self._tiles_visible)
                )
            else:
                matched = [m for m in gdk_monitors if m.get_connector() == target]
                for mon in matched:
                    self.tile_windows.append(
                        DesktopTileWindow(self, tile_cfg, mon, full_cfg=self.cfg, visible=self._tiles_visible)
                    )

        # Release StatusNotifierWatcher if no active tray modules remain after reload
        tray_mgr = sni_tray.TrayHostManager._instance
        if tray_mgr is not None and not tray_mgr._listeners:
            tray_mgr.stop()

        self._sync_workspace_visibility_async()
        return False

    def do_shutdown(self) -> None:
        self._shutting_down = True
        if self._reload_timer_id is not None:
            GLib.source_remove(self._reload_timer_id)
            self._reload_timer_id = None
        for bw in self.bar_windows:
            bw.destroy()
        self.bar_windows.clear()
        for tw in self.tile_windows:
            tw.destroy()
        self.tile_windows.clear()
        tray_mgr = sni_tray.TrayHostManager._instance
        if tray_mgr is not None:
            tray_mgr.stop()
        if self.wm_monitor is not None:
            self.wm_monitor.stop()
            self.wm_monitor = None
        if self.ipc_server is not None:
            self.ipc_server.stop()
            self.ipc_server = None
        Adw.Application.do_shutdown(self)


def run_daemon(argv: list[str] | None = None) -> int:
    log_path = ipc.get_daemon_log_path()
    handlers: list[logging.Handler] = []
    stderr_is_log = False
    try:
        stderr_is_log = os.path.samefile(sys.stderr.fileno(), log_path)
    except (OSError, ValueError, AttributeError):
        pass
    if not stderr_is_log:
        handlers.append(logging.StreamHandler())
    try:
        handlers.append(
            logging.handlers.RotatingFileHandler(
                log_path,
                maxBytes=1_000_000,
                backupCount=2,
                encoding="utf-8",
            )
        )
    except OSError:
        if not handlers:
            handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    app = BarDaemonApp()
    rc = app.run(argv if argv is not None else [sys.argv[0]])
    if app._want_reexec:
        app_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
        os.execv(sys.executable, [sys.executable, app_py, "--bar"])
    return rc
