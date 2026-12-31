"""Main application coordinator and state manager for bar-gtk GUI."""
from contextlib import contextmanager
import copy
import logging
import os
import threading

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import config as config_mod
import ipc
import styles
import ui as ui_module
import wm
from constants import (
    APP_ID,
    APP_NAME,
    APP_VER,
    CONFIG_PATH,
    CUSTOM_CSS_PATH,
    ISSUE_URL,
    REPO_URL,
    STYLE_PRESETS,
    make_default_config,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


class BarGtkApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.win: Adw.ApplicationWindow | None = None
        self.css_provider = Gtk.CssProvider()
        self.theme_css_provider = Gtk.CssProvider()
        self.cfg: dict = config_mod.load_config()
        self.detected_monitors: list[dict] = []
        self.detected_workspaces: list[dict] = []
        self.bar_selectors: list = []
        self._sync_depth = 0
        self._shutting_down = False
        self._status_poll_busy = False
        self._daemon_op_busy = False
        self._applying_initial_theme = False
        self._global_bar_style = False
        self._reload_debounce_id: int | None = None
        self._status_timer_id: int | None = None
        self._current_toast: Adw.Toast | None = None

    @property
    def _syncing_ui(self) -> bool:
        return self._sync_depth > 0

    @contextmanager
    def syncing_ui(self):
        self._sync_depth += 1
        try:
            yield
        finally:
            self._sync_depth = max(0, self._sync_depth - 1)

    def get_selected_bar(self) -> dict | None:
        sel_id = (self.cfg.get("ui") or {}).get("selected_bar_id")
        return config_mod.get_bar_by_id(self.cfg, sel_id)

    def refresh_bar_selectors(self) -> None:
        for sel in self.bar_selectors:
            fn = getattr(sel, "refresh_bar_list", None)
            if callable(fn):
                fn()

    def select_bar(self, bar_id: str | None) -> bool:
        self.cfg.setdefault("ui", {})["selected_bar_id"] = bar_id or ""
        self.save_config_only()
        self._refresh_all_bar_pages()
        return False

    def _refresh_all_bar_pages(self, force_css: bool = False) -> None:
        for fn_name in (
            "refresh_overview_page",
            "refresh_bars_page",
            "refresh_modules_page",
            "refresh_style_geometry_page",
            "refresh_style_colors_page",
            "refresh_custom_css_page",
            "refresh_tiles_manage_page",
            "refresh_studio_page",
        ):
            fn = getattr(self, fn_name, None)
            if callable(fn):
                if fn_name == "refresh_custom_css_page":
                    fn(force=force_css)
                else:
                    fn()
        self._update_overview_counts()

    def save_config_only(self, write_custom_css: bool = False) -> None:
        try:
            config_mod.save_config(self.cfg, write_custom_css=write_custom_css)
        except Exception as e:
            log.error("Failed to save config: %s", e)

    def save_and_reload(
        self,
        toast_msg: str | None = None,
        debounced: bool = False,
        write_custom_css: bool = False,
    ) -> None:
        self.save_config_only(write_custom_css=write_custom_css)
        self._update_overview_counts()
        if toast_msg:
            self._show_toast(toast_msg)

        if debounced:
            if self._reload_debounce_id is not None:
                GLib.source_remove(self._reload_debounce_id)
            self._reload_debounce_id = GLib.timeout_add(90, self._fire_debounced_reload)
        else:
            threading.Thread(target=ipc.reload_daemon, daemon=True).start()

    def _fire_debounced_reload(self) -> bool:
        self._reload_debounce_id = None
        threading.Thread(target=ipc.reload_daemon, daemon=True).start()
        return False

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def do_activate(self) -> None:
        if self.win is not None:
            self.win.present()
            return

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

        display = Gdk.Display.get_default()
        if display:
            self.css_provider.load_from_string(styles.GUI_CSS)
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.theme_css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_USER,
            )
            try:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                curr_dir = os.path.dirname(os.path.abspath(__file__))
                assets_dir = os.path.join(curr_dir, "assets")
                if os.path.isdir(assets_dir):
                    icon_theme.add_search_path(assets_dir)
            except Exception:
                pass

        self._register_actions()

        self.win = ui_module.build_main_window(self)
        self.win.set_icon_name(APP_ID)

        GLib.set_prgname(APP_ID)
        GLib.set_application_name(APP_NAME)
        self.win.present()

        self._refresh_environment_async()
        self._status_timer_id = GLib.timeout_add(3000, self._poll_daemon_status)

    def do_shutdown(self) -> None:
        self._shutting_down = True
        if self._reload_debounce_id is not None:
            GLib.source_remove(self._reload_debounce_id)
            self._reload_debounce_id = None
        if self._status_timer_id is not None:
            GLib.source_remove(self._status_timer_id)
            self._status_timer_id = None
        Adw.Application.do_shutdown(self)

    # ── Environment & Daemon Status ────────────────────────────────────────────

    def _refresh_environment_async(self, reload_daemon: bool = False) -> None:
        def worker():
            mons = wm.list_monitors()
            ws_list = wm.get_configured_workspaces()
            status = ipc.get_daemon_status()
            if status and status.get("ok"):
                if ipc.is_daemon_stale(status):
                    log.info("Detected older running bar daemon; restarting with updated code")
                    ipc.restart_daemon()
                    status = ipc.get_daemon_status()
                elif reload_daemon:
                    ipc.reload_daemon()
                    status = ipc.get_daemon_status()
            GLib.idle_add(self._on_env_loaded, mons, ws_list, status)

        threading.Thread(target=worker, daemon=True).start()

    def _on_env_loaded(self, mons: list[dict], ws_list: list[dict], status: dict | None) -> bool:
        if self._shutting_down:
            return False
        if not mons:
            try:
                display = Gdk.Display.get_default()
                if display:
                    model = display.get_monitors()
                    for i in range(model.get_n_items()):
                        mon = model.get_item(i)
                        if mon is None:
                            continue
                        geom = mon.get_geometry()
                        mons.append({
                            "name": str(mon.get_connector() or f"Output-{i + 1}"),
                            "description": str(mon.get_model() or ""),
                            "width": int(geom.width),
                            "height": int(geom.height),
                            "focused": i == 0,
                        })
            except Exception:
                pass
        self.detected_monitors = mons
        self.detected_workspaces = ws_list
        self._apply_daemon_status(status)
        if hasattr(self, "card_wm") and self.card_wm:
            self.card_wm._val_lbl.set_text(wm.get_wm_display_name())
        if hasattr(self, "card_monitors") and self.card_monitors:
            self.card_monitors._val_lbl.set_text(str(len(mons)))
        if hasattr(self, "refresh_bars_page"):
            self.refresh_bars_page()
        if hasattr(self, "refresh_tiles_manage_page"):
            self.refresh_tiles_manage_page()
        self._update_overview_counts()
        return False

    def _poll_daemon_status(self) -> bool:
        if self._shutting_down:
            return False
        if self._status_poll_busy:
            return True
        self._status_poll_busy = True

        def worker():
            try:
                status = ipc.get_daemon_status()
            finally:
                GLib.idle_add(self._on_status_poll_done, status if "status" in locals() else None)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_status_poll_done(self, status: dict | None) -> bool:
        self._status_poll_busy = False
        if self._shutting_down:
            return False
        return self._apply_daemon_status(status)

    def _apply_daemon_status(self, status: dict | None) -> bool:
        if self._shutting_down:
            return False
        running = bool(status and status.get("ok"))
        pill = getattr(self, "overview_status_pill", None)
        if pill:
            for cls in ("off", "failed", "warn"):
                pill.remove_css_class(cls)
            if running:
                bars_n = status.get("bars_active", 0)
                tiles_n = status.get("tiles_active", 0)
                b_lbl = f"{bars_n} Bar" if bars_n == 1 else f"{bars_n} Bars"
                if tiles_n and bars_n == 0:
                    t_lbl = f"{tiles_n} Widget" if tiles_n == 1 else f"{tiles_n} Widgets"
                    pill.set_text(f"RUNNING ({t_lbl})")
                    pill.set_tooltip_text(f"{t_lbl} currently active")
                elif tiles_n:
                    t_lbl = f"{tiles_n} Widget" if tiles_n == 1 else f"{tiles_n} Widgets"
                    pill.set_text(f"RUNNING ({b_lbl} · {t_lbl})")
                    pill.set_tooltip_text(f"{b_lbl} and {t_lbl} currently active")
                else:
                    pill.set_text(f"RUNNING ({b_lbl})")
                    pill.set_tooltip_text(f"{b_lbl} currently active")
            else:
                pill.set_text("STOPPED")
                pill.set_tooltip_text("Live bar daemon is not running")
                pill.add_css_class("off")
        if running and isinstance(status.get("tiles_visible"), bool):
            daemon_vis = status["tiles_visible"]
            if self.cfg.get("tiles_visible", True) != daemon_vis:
                self.cfg["tiles_visible"] = daemon_vis
            sw_tiles = getattr(self, "sw_all_tiles", None)
            if sw_tiles is not None and sw_tiles.get_active() != daemon_vis:
                with self.syncing_ui():
                    sw_tiles.set_active(daemon_vis)
        if hasattr(self, "btn_start_bar") and self.btn_start_bar:
            self.btn_start_bar.set_sensitive(not running)
        if hasattr(self, "btn_stop_bar") and self.btn_stop_bar:
            self.btn_stop_bar.set_sensitive(running)
        if hasattr(self, "stopped_banner") and self.stopped_banner:
            self.stopped_banner.set_revealed(not running)
        if hasattr(self, "window_title") and self.window_title:
            self.window_title.set_subtitle(wm.get_wm_display_name())
        return False

    def _update_overview_counts(self) -> None:
        if hasattr(self, "card_bars") and self.card_bars:
            enabled = sum(1 for b in self.cfg.get("bars", []) if b.get("enabled", True))
            total = len(self.cfg.get("bars", []))
            self.card_bars._val_lbl.set_text(f"{enabled}/{total}")
        if hasattr(self, "card_tiles") and self.card_tiles:
            tiles = self.cfg.get("desktop_tiles") or []
            t_enabled = sum(1 for t in tiles if t.get("enabled", True))
            self.card_tiles._val_lbl.set_text(f"{t_enabled}/{len(tiles)}")

    # ── Daemon Controls ────────────────────────────────────────────────────────

    def on_start_bar(self) -> None:
        if self._daemon_op_busy:
            return
        self._daemon_op_busy = True
        self.save_config_only()

        def worker():
            try:
                ok, msg = ipc.start_daemon()
                status = ipc.get_daemon_status()
            finally:
                GLib.idle_add(
                    self._after_daemon_op,
                    ok if "ok" in locals() else False,
                    ("Bar started" if ok else f"Start failed: {msg}") if "ok" in locals() else "Start failed",
                    status if "status" in locals() else None,
                )

        threading.Thread(target=worker, daemon=True).start()

    def on_reload_bar(self) -> None:
        if self._daemon_op_busy:
            return
        self._daemon_op_busy = True
        self.save_config_only()

        def worker():
            try:
                ok = ipc.reload_daemon()
                if not ok:
                    ok, msg = ipc.start_daemon()
                    text = "Bar started" if ok else f"Start failed: {msg}"
                else:
                    text = "Live bar reloaded"
                status = ipc.get_daemon_status()
            finally:
                GLib.idle_add(
                    self._after_daemon_op,
                    ok if "ok" in locals() else False,
                    text if "text" in locals() else "Reload failed",
                    status if "status" in locals() else None,
                )

        threading.Thread(target=worker, daemon=True).start()

    def on_stop_bar(self) -> None:
        if self._daemon_op_busy:
            return
        self._daemon_op_busy = True

        def worker():
            try:
                ok = ipc.stop_daemon()
                status = ipc.get_daemon_status()
            finally:
                GLib.idle_add(
                    self._after_daemon_op,
                    ok if "ok" in locals() else False,
                    ("Bar stopped" if ok else "Bar is not running") if "ok" in locals() else "Stop failed",
                    status if "status" in locals() else None,
                )

        threading.Thread(target=worker, daemon=True).start()

    def _after_daemon_op(self, _ok: bool, msg: str, status: dict | None) -> bool:
        self._daemon_op_busy = False
        if self._shutting_down:
            return False
        self._apply_daemon_status(status)
        self._show_toast(msg)
        return False

    def on_apply_preset(self, preset_key: str) -> None:
        bars = self.cfg.get("bars") or []
        if not bars:
            self._show_toast("Create a bar in Bars & Monitors first")
            return
        prev_bars = {b.get("id"): copy.deepcopy(b) for b in bars}
        applied = False
        for bar in bars:
            if config_mod.apply_preset_to_bar(bar, preset_key):
                applied = True
        if applied:
            label = (STYLE_PRESETS.get(preset_key) or {}).get("label", preset_key.replace("_", " "))
            self._refresh_all_bar_pages()
            self.save_and_reload()

            def _undo_preset():
                for b in self.cfg.get("bars") or []:
                    bid = b.get("id")
                    if bid in prev_bars:
                        b.update(prev_bars[bid])
                self._refresh_all_bar_pages()
                self.save_and_reload(f"Undid {label} preset")

            self._show_undo_toast(f"Applied {label} to all bars", _undo_preset)

    # ── Actions & Theme Switching ──────────────────────────────────────────────

    def _register_actions(self) -> None:
        action_reload = Gio.SimpleAction.new("reload", None)
        action_reload.connect("activate", lambda _a, _p: self.on_refresh_clicked(None))
        self.add_action(action_reload)
        self.set_accels_for_action("app.reload", ["F5"])

        action_search = Gio.SimpleAction.new("search", None)
        action_search.connect("activate", self._on_focus_search)
        self.add_action(action_search)
        self.set_accels_for_action("app.search", ["<Control>f", "<Control>k"])

        action_about = Gio.SimpleAction.new("about", None)
        action_about.connect("activate", self.on_about_activated)
        self.add_action(action_about)

        initial_theme = (self.cfg.get("ui") or {}).get("theme", "default")
        action_theme = Gio.SimpleAction.new_stateful(
            "theme-color",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(initial_theme),
        )
        action_theme.connect("change-state", self.on_theme_color_changed)
        self.add_action(action_theme)

        self._applying_initial_theme = True
        try:
            self.on_theme_color_changed(action_theme, GLib.Variant.new_string(initial_theme))
        finally:
            self._applying_initial_theme = False

    def on_theme_color_changed(self, action, state) -> None:
        action.set_state(state)
        color = state.get_string()
        self.cfg.setdefault("ui", {})["theme"] = color
        self.theme_css_provider.load_from_string(styles.build_theme_css(color))
        if hasattr(self, "setting_theme_row") and self.setting_theme_row:
            keys = getattr(self, "setting_theme_keys", [])
            if color in keys:
                idx = keys.index(color)
                with self.syncing_ui():
                    if self.setting_theme_row.get_selected() != idx:
                        self.setting_theme_row.set_selected(idx)
        if not self._applying_initial_theme:
            if hasattr(self, "refresh_tiles_manage_page"):
                self.refresh_tiles_manage_page()
            self.save_and_reload()

    def _on_focus_search(self, _action, _param) -> None:
        if hasattr(self, "btn_sidebar") and self.btn_sidebar and not self.btn_sidebar.get_active():
            self.btn_sidebar.set_active(True)
        if hasattr(self, "sidebar_search") and self.sidebar_search:
            self.sidebar_search.grab_focus()
            self.sidebar_search.select_region(0, -1)

    def on_refresh_clicked(self, _button) -> None:
        self.cfg = config_mod.load_config()
        theme_key = (self.cfg.get("ui") or {}).get("theme", "default")
        action_theme = self.lookup_action("theme-color")
        if action_theme:
            self._applying_initial_theme = True
            try:
                self.on_theme_color_changed(action_theme, GLib.Variant.new_string(theme_key))
            finally:
                self._applying_initial_theme = False
        self._refresh_all_bar_pages(force_css=True)
        self._refresh_environment_async(reload_daemon=True)
        self._show_toast("Refreshed config, status, and monitors")

    def _show_toast(self, message: str) -> bool:
        if self._current_toast is not None:
            try:
                self._current_toast.dismiss()
            except Exception:
                pass
        if hasattr(self, "toast_overlay") and self.toast_overlay:
            toast = Adw.Toast.new(message)
            toast.set_use_markup(False)
            toast.set_timeout(2)
            self._current_toast = toast
            self.toast_overlay.add_toast(toast)
        return False

    def _show_undo_toast(self, message: str, on_undo) -> bool:
        if self._current_toast is not None:
            try:
                self._current_toast.dismiss()
            except Exception:
                pass
        if hasattr(self, "toast_overlay") and self.toast_overlay:
            toast = Adw.Toast.new(message)
            toast.set_use_markup(False)
            toast.set_timeout(5)
            toast.set_button_label("Undo")
            state = {"done": False}

            def _on_btn(_t):
                if state["done"]:
                    return
                state["done"] = True
                on_undo()

            toast.connect("button-clicked", _on_btn)
            self._current_toast = toast
            self.toast_overlay.add_toast(toast)
        return False

    def on_about_activated(self, _action, _param) -> None:
        about = Adw.AboutDialog()
        about.set_application_name(APP_NAME)
        about.set_application_icon(APP_ID)
        about.set_version(APP_VER)
        about.set_developer_name("Marley")
        about.set_website(REPO_URL)
        about.set_issue_url(ISSUE_URL)
        about.set_license_type(Gtk.License.GPL_3_0)
        about.set_comments(
            "A clean native GTK4 and Libadwaita Wayland bar with a visual studio."
        )
        about.set_developers(["Marley <warburtonmarley@proton.me>"])
        about.present(self.win)

    # ── Export / Import / Factory Reset ────────────────────────────────────────

    def on_export_config(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Export bar-gtk Configuration")
        dialog.set_initial_name("bar-gtk-config.json")

        def done(dlg, res):
            try:
                gfile = dlg.save_finish(res)
                if gfile and gfile.get_path():
                    ext_css = config_mod.load_custom_css_file()
                    if ext_css is not None:
                        self.cfg["custom_css"] = ext_css
                    elif self.cfg.get("custom_css_file"):
                        self.cfg["custom_css"] = ""
                    config_mod.save_config(self.cfg, gfile.get_path())
                    self._show_toast(f"Exported to {os.path.basename(gfile.get_path())}")
            except GLib.Error:
                pass
            except OSError as e:
                self._show_toast(f"Export failed: {e}")

        dialog.save(self.win, None, done)

    def on_import_config(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Import bar-gtk Configuration")

        def done(dlg, res):
            try:
                gfile = dlg.open_finish(res)
                if gfile and gfile.get_path():
                    loaded = config_mod.import_config_from_file(gfile.get_path())
                    if loaded is None:
                        self._show_toast("Could not import: file is not a valid bar-gtk configuration")
                        return
                    self.cfg = loaded
                    theme_key = (self.cfg.get("ui") or {}).get("theme", "default")
                    action_theme = self.lookup_action("theme-color")
                    if action_theme:
                        self._applying_initial_theme = True
                        try:
                            self.on_theme_color_changed(action_theme, GLib.Variant.new_string(theme_key))
                        finally:
                            self._applying_initial_theme = False
                    want_autostart = bool(self.cfg.get("autostart", False))
                    ok_auto, _err = config_mod.set_autostart_enabled(want_autostart)
                    if not ok_auto:
                        self.cfg["autostart"] = config_mod.is_autostart_enabled()
                    if hasattr(self, "setting_autostart_switch") and self.setting_autostart_switch:
                        with self.syncing_ui():
                            self.setting_autostart_switch.set_active(config_mod.is_autostart_enabled())
                    self._refresh_all_bar_pages(force_css=True)
                    self.save_and_reload("Imported configuration", write_custom_css=True)
            except GLib.Error:
                pass

        dialog.open(self.win, None, done)

    def on_factory_reset_clicked(self, _btn) -> None:
        dialog = Adw.AlertDialog.new(
            "Factory Reset?",
            "This will reset all bars, module layouts, custom widgets, custom CSS, and accent color back to defaults.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("reset", "Reset Everything")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "reset":
                self._execute_factory_reset()

        dialog.connect("response", on_response)
        dialog.present(self.win)

    def _execute_factory_reset(self) -> None:
        try:
            if os.path.exists(CONFIG_PATH):
                os.remove(CONFIG_PATH)
            if os.path.exists(CUSTOM_CSS_PATH):
                os.remove(CUSTOM_CSS_PATH)
            self.cfg = make_default_config()
            config_mod.set_autostart_enabled(False)
            if hasattr(self, "setting_autostart_switch") and self.setting_autostart_switch:
                with self.syncing_ui():
                    self.setting_autostart_switch.set_active(config_mod.is_autostart_enabled())
            action_theme = self.lookup_action("theme-color")
            if action_theme:
                self._applying_initial_theme = True
                try:
                    self.on_theme_color_changed(action_theme, GLib.Variant.new_string("default"))
                finally:
                    self._applying_initial_theme = False
            self._refresh_all_bar_pages(force_css=True)
            if hasattr(self, "reset_sidebar_expanded"):
                self.reset_sidebar_expanded()
            self.save_and_reload("Settings reset to defaults", write_custom_css=True)
        except Exception as e:
            log.error("Factory reset failed: %s", e)
            self._show_toast(f"Failed to reset: {e}")
