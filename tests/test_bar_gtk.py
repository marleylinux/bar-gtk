"""Automated test suite for bar-gtk (runs headless with zero extra dependencies)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import init_gi  # noqa: F401,E402
from gi.repository import Gtk  # noqa: E402

import bar_daemon  # noqa: E402
import bar_modules  # noqa: E402
import config  # noqa: E402
import constants  # noqa: E402
import desktop_tiles  # noqa: E402
import ipc  # noqa: E402
import sni_tray  # noqa: E402
import styles  # noqa: E402
import widgets  # noqa: E402
import wm  # noqa: E402


class TestConfigAndPresets(unittest.TestCase):
    def test_default_config_structure(self):
        cfg = constants.make_default_config()
        self.assertEqual(cfg["version"], 1)
        self.assertTrue(len(cfg["bars"]) >= 1)
        self.assertIn("auto_hide", cfg["bars"][0])
        self.assertFalse(cfg["bars"][0]["auto_hide"])
        self.assertTrue(len(cfg["desktop_tiles"]) >= 1)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.json")
            cfg = constants.make_default_config()
            cfg["bars"][0]["name"] = "Top Dock"
            cfg["bars"][0]["auto_hide"] = True
            cfg["bars"][0]["opacity"] = 0.75
            cfg["custom_css"] = ".bar-shell { border-radius: 12px; }"
            config.save_config(cfg, path)

            loaded = config.load_config(path)
            self.assertEqual(loaded["bars"][0]["name"], "Top Dock")
            self.assertTrue(loaded["bars"][0]["auto_hide"])
            self.assertAlmostEqual(loaded["bars"][0]["opacity"], 0.75)
            self.assertEqual(loaded["custom_css"], cfg["custom_css"])

    def test_standalone_custom_css_file_sync(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            css_path = os.path.join(td, "custom.css")
            export_path = os.path.join(td, "backup.json")
            with mock.patch.object(config, "CONFIG_PATH", cfg_path), mock.patch.object(
                config, "CUSTOM_CSS_PATH", css_path
            ):
                cfg = constants.make_default_config()
                cfg["custom_css"] = ".bar-shell { border-radius: 20px; }\n"
                config.save_config(cfg, cfg_path, write_custom_css=True)
                self.assertTrue(os.path.isfile(css_path))
                with open(css_path, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read(), cfg["custom_css"])

                # External edits in vim/editor override stale JSON on load
                vim_css = ".bar-clock-btn { color: #ff5555; }\n"
                with open(css_path, "w", encoding="utf-8") as f:
                    f.write(vim_css)
                vim_inode = os.stat(css_path).st_ino

                # Unrelated Studio save (write_custom_css=False) must NOT clobber or rewrite custom.css
                cfg["bars"][0]["height"] = 42
                config.save_config(cfg, cfg_path, write_custom_css=False)
                self.assertEqual(os.stat(css_path).st_ino, vim_inode)
                with open(css_path, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read(), vim_css)
                loaded = config.load_config(cfg_path)
                self.assertEqual(loaded["custom_css"], vim_css)
                self.assertEqual(loaded["bars"][0]["height"], 42)

                # Deleting custom.css cleanly clears custom CSS instead of resurrecting stale JSON
                os.unlink(css_path)
                cleared = config.load_config(cfg_path)
                self.assertEqual(cleared["custom_css"], "")

                # Exporting to another path strips internal flag and does not touch custom.css
                other = constants.make_default_config()
                other["custom_css"] = ".bar-module { padding: 4px; }\n"
                other["custom_css_file"] = True
                config.save_config(other, export_path)
                self.assertFalse(os.path.exists(css_path))
                with open(export_path, "r", encoding="utf-8") as f:
                    exported = json.load(f)
                self.assertNotIn("custom_css_file", exported)
                self.assertEqual(exported["custom_css"], other["custom_css"])

    def test_merge_clamps_invalid_values(self):
        merged_bar = config._merge_bar({"opacity": 5.0, "module_opacity": -1.0, "border_opacity": 2.5}, 0)
        self.assertEqual(merged_bar["opacity"], 1.0)
        self.assertEqual(merged_bar["module_opacity"], 0.0)
        self.assertEqual(merged_bar["border_opacity"], 1.0)

        merged_tile = config._merge_tile({"type": "clock", "shape": "circle", "width": 200, "height": 90, "pos_x": 2.0}, 0)
        self.assertEqual(merged_tile["width"], 200)
        self.assertEqual(merged_tile["height"], 200)  # circles enforce width == height
        self.assertEqual(merged_tile["pos_x"], 1.0)

    def test_presets_and_color_schemes(self):
        bar = constants.make_default_bar("test", "Test Bar")
        for pkey in constants.STYLE_PRESETS:
            self.assertTrue(config.apply_preset_to_bar(bar, pkey))
        self.assertFalse(config.apply_preset_to_bar(bar, "nonexistent"))

        for skey in constants.BAR_COLOR_SCHEMES:
            self.assertTrue(config.apply_color_scheme_to_bar(bar, skey))
        self.assertFalse(config.apply_color_scheme_to_bar(bar, "nonexistent"))

        tiles = constants.make_default_desktop_tiles()
        for tkey in constants.TILE_STYLE_PRESETS:
            self.assertTrue(config.apply_tile_style_preset(tiles, tkey))

        for bkey in constants.BAR_TEMPLATES:
            tb = constants.make_bar_from_template(bkey, f"id-{bkey}", f"Name {bkey}")
            self.assertEqual(tb["id"], f"id-{bkey}")
            self.assertTrue(tb["modules_left"] or tb["modules_center"] or tb["modules_right"])

    def test_single_bar_export_and_import(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "single-bar.json")
            bar = constants.make_default_bar("main", "Work Bar")
            bar["edge"] = "bottom"
            bar["auto_hide"] = True
            config.export_bar_to_file(bar, p)

            # Collision with existing ID should assign a fresh ID
            imported = config.import_bar_from_file(p, existing_ids={"main"})
            self.assertIsNotNone(imported)
            self.assertNotEqual(imported["id"], "main")
            self.assertEqual(imported["name"], "Work Bar")
            self.assertEqual(imported["edge"], "bottom")
            self.assertTrue(imported["auto_hide"])

            # Invalid JSON returns None cleanly
            bad = os.path.join(td, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{not valid json")
            self.assertIsNone(config.import_bar_from_file(bad))

    def test_import_config_from_file(self):
        with tempfile.TemporaryDirectory() as td:
            # Valid full config
            valid_path = os.path.join(td, "full-config.json")
            cfg = constants.make_default_config()
            cfg["bars"][0]["name"] = "Imported Main"
            cfg["autostart"] = True
            config.save_config(cfg, valid_path)

            imported = config.import_config_from_file(valid_path)
            self.assertIsNotNone(imported)
            self.assertEqual(imported["bars"][0]["name"], "Imported Main")
            self.assertTrue(imported["autostart"])

            # Invalid JSON returns None
            bad_json = os.path.join(td, "bad.json")
            with open(bad_json, "w", encoding="utf-8") as f:
                f.write("{broken")
            self.assertIsNone(config.import_config_from_file(bad_json))

            # Single bar export is rejected
            single_bar = os.path.join(td, "single-bar.json")
            config.export_bar_to_file(constants.make_default_bar("b1", "Only One"), single_bar)
            self.assertIsNone(config.import_config_from_file(single_bar))

            # Missing or empty bars list is rejected
            no_bars = os.path.join(td, "no-bars.json")
            with open(no_bars, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "bars": []}, f)
            self.assertIsNone(config.import_config_from_file(no_bars))

    def test_single_widget_export_and_import(self):
        with tempfile.TemporaryDirectory() as td:
            w = {
                "id": "custom-uptime",
                "name": "Uptime",
                "icon": "preferences-system-time-symbolic",
                "command": "uptime -p",
                "interval": 30,
                "json_output": False,
                "prefix": "",
                "suffix": "",
                "tooltip": "System uptime",
                "on_click": "",
                "on_right_click": "",
                "on_scroll_up": "",
                "on_scroll_down": "",
                "css_class": "my-uptime",
            }
            path = os.path.join(td, "uptime-widget.json")
            config.export_custom_widget_to_file(w, path)
            self.assertIsNone(config.import_config_from_file(path))
            imported = config.import_custom_widget_from_file(path, existing_ids={"custom-uptime"})
            self.assertIsNotNone(imported)
            self.assertNotEqual(imported["id"], "custom-uptime")
            self.assertEqual(imported["name"], "Uptime")
            self.assertEqual(imported["command"], "uptime -p")
            self.assertEqual(imported["css_class"], "my-uptime")

            bad = os.path.join(td, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{broken")
            self.assertIsNone(config.import_custom_widget_from_file(bad))

    def test_sidebar_expanded_empty_list_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.json")
            cfg = constants.make_default_config()
            cfg["ui"]["sidebar_expanded"] = []
            config.save_config(cfg, path)

            loaded = config.load_config(path)
            self.assertEqual(loaded["ui"]["sidebar_expanded"], [])

            raw_exp = (loaded.get("ui") or {}).get("sidebar_expanded")
            saved_expanded = set(raw_exp if isinstance(raw_exp, list) else ["Bars", "Bar Styling", "Widgets"])
            self.assertEqual(saved_expanded, set())


class TestWidgetHelpers(unittest.TestCase):
    def test_parse_ws_tokens(self):
        self.assertEqual(widgets._parse_ws_tokens(""), [])
        self.assertEqual(widgets._parse_ws_tokens(None), [])
        self.assertEqual(widgets._parse_ws_tokens("all"), [])
        self.assertEqual(widgets._parse_ws_tokens("*"), [])
        self.assertEqual(widgets._parse_ws_tokens("1, 2, 3"), ["1", "2", "3"])
        self.assertEqual(widgets._parse_ws_tokens("1 2, 2 web"), ["1", "2", "web"])

    def test_clean_desktop_command(self):
        self.assertEqual(widgets._clean_desktop_command("firefox %u"), "firefox")
        self.assertEqual(widgets._clean_desktop_command("code --new-window %F"), "code --new-window")
        self.assertEqual(widgets._clean_desktop_command("app %f %U %i %c %k"), "app")
        self.assertEqual(widgets._clean_desktop_command("  kitty   --single-instance  "), "kitty --single-instance")
        self.assertEqual(widgets._clean_desktop_command(""), "")


class TestCssValidation(unittest.TestCase):
    def _assert_valid_css(self, label: str, css_text: str):
        errors = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, _s, err: errors.append(err.message))
        prov.load_from_string(css_text)
        self.assertEqual(errors, [], f"GTK4 CSS parsing errors in {label}: {errors}")

    def test_gui_and_theme_css(self):
        self._assert_valid_css("GUI_CSS", styles.GUI_CSS)
        for theme_key in constants.THEME_PALETTES:
            self._assert_valid_css(f"theme:{theme_key}", styles.build_theme_css(theme_key))

    def test_bar_css_all_presets_and_schemes(self):
        bar = constants.make_default_bar("main", "Main Bar")
        for pkey in constants.STYLE_PRESETS:
            config.apply_preset_to_bar(bar, pkey)
            self._assert_valid_css(f"preset:{pkey}", styles.build_bar_css(bar, "default"))
        for skey in constants.BAR_COLOR_SCHEMES:
            config.apply_color_scheme_to_bar(bar, skey)
            self._assert_valid_css(f"scheme:{skey}", styles.build_bar_css(bar, "ryzen"))

    def test_tile_css_all_shapes_and_presets(self):
        for shape in constants.TILE_SHAPES:
            tile = constants.make_default_tile(f"tile-{shape}", "clock")
            tile["shape"] = shape
            self._assert_valid_css(f"tile:{shape}", styles.build_tile_css(tile, "default"))
        tiles = constants.make_default_desktop_tiles()
        for pkey in constants.TILE_STYLE_PRESETS:
            config.apply_tile_style_preset(tiles, pkey)
            self._assert_valid_css(f"tile-preset:{pkey}", styles.build_tile_css(tiles[0], "arch"))


class TestIpc(unittest.TestCase):
    def test_ipc_server_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "test-bar-gtk.sock")

            def handler(cmd: str) -> dict:
                if cmd == "ping":
                    return {"ok": True, "echo": "pong"}
                return {"ok": False, "error": f"Unknown: {cmd}"}

            with mock.patch.object(ipc, "get_socket_path", return_value=sock_path):
                server = ipc.IpcServer(handler)
                server.start()
                try:
                    resp = ipc.send_ipc_command("ping", timeout=1.5)
                    self.assertEqual(resp, {"ok": True, "echo": "pong"})
                    bad = ipc.send_ipc_command("nope", timeout=1.5)
                    self.assertFalse(bad["ok"])
                finally:
                    server.stop()
            self.assertFalse(os.path.exists(sock_path))


class TestSniTray(unittest.TestCase):
    def test_split_service_and_path(self):
        self.assertEqual(sni_tray._split_service_and_path("org.app.Test/org/ayatana/item"), ("org.app.Test", "/org/ayatana/item"))
        self.assertEqual(sni_tray._split_service_and_path("org.app.Test"), ("org.app.Test", "/StatusNotifierItem"))

    def test_scroll_accepts_two_and_three_args(self):
        calls = []

        class DummyConn:
            def call(self, bus, path, iface, method, variant, *_rest):
                calls.append((bus, path, iface, method, variant.unpack()))

        mgr = sni_tray.TrayHostManager()
        mgr._conn = DummyConn()
        item = sni_tray.TrayItemData("k", "org.test.App", "/StatusNotifierItem")

        mgr.scroll(item, 1)
        mgr.scroll(item, -1, "vertical")
        mgr.scroll(item, 2, "horizontal")
        mgr.scroll(item, 3, "invalid-falls-back-vertical")

        self.assertEqual(
            [c[4] for c in calls],
            [(1, "vertical"), (-1, "vertical"), (2, "horizontal"), (3, "vertical")],
        )

    def test_pixmap_to_texture(self):
        # 2x2 ARGB32 red pixels
        raw = bytes([255, 200, 40, 20] * 4)
        tex_color = sni_tray.pixmap_to_texture([(2, 2, raw)], target_size=2, monochrome=False)
        tex_mono = sni_tray.pixmap_to_texture([(2, 2, raw)], target_size=2, monochrome=True)
        self.assertIsNotNone(tex_color)
        self.assertIsNotNone(tex_mono)
        self.assertIsNone(sni_tray.pixmap_to_texture([], target_size=18))

    def test_menu_label_unescaping_and_no_dbusmenu_fallback(self):
        self.assertEqual(sni_tray._unescape_menu_label("_Quit"), "Quit")
        self.assertEqual(sni_tray._unescape_menu_label("my__profile"), "my_profile")
        self.assertEqual(sni_tray._unescape_menu_label("_Open my__file"), "Open my_file")

        calls = []

        class DummyConn:
            def call(self, bus, path, iface, method, variant, *_rest):
                calls.append((iface, method))

        mgr = sni_tray.TrayHostManager()
        mgr._conn = DummyConn()
        item = sni_tray.TrayItemData("k", "org.test.App", "/StatusNotifierItem")
        item.menu_path = "/NO_DBUSMENU"
        mgr.open_context_menu(item, mock.MagicMock())
        self.assertEqual(calls, [(sni_tray.ITEM_IFACE, "ContextMenu")])


class TestWmAndModules(unittest.TestCase):
    def test_workspace_filter_matching(self):
        self.assertTrue(bar_daemon._matches_workspace("", {"1"}))
        self.assertTrue(bar_daemon._matches_workspace("all", {"2"}))
        self.assertTrue(bar_daemon._matches_workspace("1, 3", {"3"}))
        self.assertFalse(bar_daemon._matches_workspace("1, 3", {"2"}))
        self.assertTrue(bar_daemon._matches_workspace("web", {"web"}))

    def test_sway_focused_finder(self):
        tree = {
            "type": "root",
            "nodes": [
                {
                    "type": "con",
                    "focused": False,
                    "nodes": [
                        {"type": "con", "focused": True, "name": "Firefox", "app_id": "firefox"},
                    ],
                }
            ],
        }
        self.assertEqual(wm._find_sway_focused(tree), ("Firefox", "firefox"))

    def test_missing_dep_hints_across_wms(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertIsNotNone(wm.get_missing_module_dep("audio"))
            self.assertIsNotNone(wm.get_missing_module_dep("media"))
            self.assertIsNotNone(wm.get_missing_module_dep("bluetooth"))
            self.assertIsNotNone(wm.get_missing_module_dep("notifications"))
            # Native taskbar WMs do not warn about lswt/wlrctl
            for native_wm in ("hyprland", "sway", "niri", "qtile"):
                self.assertIsNone(wm.get_missing_module_dep("taskbar", wm_id=native_wm))
            # Generic wlroots WMs warn when lswt and wlrctl are both missing
            for wlr_wm in ("river", "labwc", "wayfire", "mangowc", "dwl"):
                self.assertIsNotNone(wm.get_missing_module_dep("taskbar", wm_id=wlr_wm))

    def test_clean_css_classes(self):
        self.assertEqual(bar_modules._clean_css_classes("good-cls 123bad ok_2 !@#"), ["good-cls", "ok_2"])

    def test_mako_list_count_parsing(self):
        # JSON output from makoctl list -j
        sample_json = json.dumps({"data": [[{"id": {"data": 1}}, {"id": {"data": 2}}]]})
        self.assertEqual(bar_modules._parse_mako_list_count(sample_json), 2)
        # Plain text fallback from older makoctl list
        sample_txt = "Notification 1: Hello\n  App name: test\nNotification 2: World\n"
        self.assertEqual(bar_modules._parse_mako_list_count(sample_txt), 2)
        self.assertEqual(bar_modules._parse_mako_list_count(""), 0)

    def test_notification_daemon_prefers_running_process(self):
        def fake_which(cmd):
            return f"/usr/bin/{cmd}" if cmd in ("pgrep", "swaync-client", "makoctl", "dunstctl", "fnottctl") else None

        def fake_run(argv, timeout=1.5):
            if argv == ["pgrep", "-x", "mako"]:
                return "12345"
            return ""

        with mock.patch("shutil.which", side_effect=fake_which), mock.patch.object(bar_modules, "_run_cmd", side_effect=fake_run):
            self.assertEqual(bar_modules._detect_notification_backend(), "mako")

    def test_notification_state_all_backends(self):
        def fake_mako(argv, timeout=1.5):
            if argv == ["makoctl", "mode"]:
                return "default\ndo-not-disturb"
            if argv == ["makoctl", "list", "-j"]:
                return json.dumps({"data": [[{"id": 1}, {"id": 2}, {"id": 3}]]})
            return ""

        with mock.patch.object(bar_modules, "_run_cmd", side_effect=fake_mako):
            self.assertEqual(bar_modules._fetch_notification_state("mako"), (True, 3))

        def fake_dunst(argv, timeout=1.5):
            if argv == ["dunstctl", "is-paused"]:
                return "false"
            if argv == ["dunstctl", "count", "displayed"]:
                return "2"
            if argv == ["dunstctl", "count", "waiting"]:
                return "4"
            return ""

        with mock.patch.object(bar_modules, "_run_cmd", side_effect=fake_dunst):
            self.assertEqual(bar_modules._fetch_notification_state("dunst"), (False, 6))

        def fake_fnott(argv, timeout=1.5):
            if argv == ["fnottctl", "status"]:
                return "paused"
            if argv == ["fnottctl", "list"]:
                return "1: App A\n2: App B\n"
            return ""

        with mock.patch.object(bar_modules, "_run_cmd", side_effect=fake_fnott):
            self.assertEqual(bar_modules._fetch_notification_state("fnott"), (True, 2))

    def test_clean_child_env_strips_layer_shell_preload(self):
        with mock.patch.dict(
            os.environ,
            {"LD_PRELOAD": "/usr/lib/libgtk4-layer-shell.so.0:/usr/lib/libfoo.so", "BAR_GTK_PRELOADED": "1"},
            clear=False,
        ):
            cleaned = bar_modules._clean_child_env()
            self.assertNotIn("BAR_GTK_PRELOADED", cleaned)
            self.assertEqual(cleaned.get("LD_PRELOAD"), "/usr/lib/libfoo.so")

        with mock.patch.dict(
            os.environ,
            {"LD_PRELOAD": "/usr/lib/libgtk4-layer-shell.so.0", "BAR_GTK_PRELOADED": "1"},
            clear=False,
        ):
            cleaned = bar_modules._clean_child_env()
            self.assertNotIn("LD_PRELOAD", cleaned)
            self.assertNotIn("BAR_GTK_PRELOADED", cleaned)

    def test_wpctl_and_iwctl_parsers(self):
        self.assertEqual(bar_modules._parse_wpctl_volume("Volume: 0.65"), (65, False))
        self.assertEqual(bar_modules._parse_wpctl_volume("Volume: 1.25 [MUTED]"), (125, True))
        self.assertEqual(bar_modules._parse_wpctl_volume(""), (None, False))

        sample_dev = "\x1b[1;30mName      Address            Powered  Mode\x1b[0m\nwlan0     aa:bb:cc:dd:ee:ff  on       station\n"
        self.assertEqual(bar_modules._parse_iwctl_devices(sample_dev), ("wlan0", True))

        sample_st = "  State                 connected\n  Connected network     ArchHome5G\n"
        self.assertEqual(bar_modules._parse_iwctl_station(sample_st), (True, "ArchHome5G"))

    def test_focus_window_switches_to_app_workspace(self):
        # Legacy Hyprland (<= 0.55)
        calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_is_hyprland_lua", return_value=False
        ), mock.patch.object(wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.0: calls.append(cmd)):
            wm.focus_window("0xabc", wm_id="hyprland", workspace="2")
            wm.focus_window("0xdef", wm_id="hyprland", workspace="web")
            wm.focus_window("0x999", wm_id="hyprland", workspace="special:minimized")
            wm.focus_window("0x111", wm_id="hyprland")

        self.assertEqual(
            calls[0],
            ["hyprctl", "--batch", "dispatch workspace 2 ; dispatch focuswindow address:0xabc"],
        )
        self.assertEqual(
            calls[1],
            ["hyprctl", "--batch", "dispatch workspace name:web ; dispatch focuswindow address:0xdef"],
        )
        self.assertEqual(
            calls[2],
            ["hyprctl", "--batch", "dispatch movetoworkspace +0,address:0x999 ; dispatch focuswindow address:0x999"],
        )
        self.assertEqual(
            calls[3],
            ["hyprctl", "dispatch", "focuswindow", "address:0x111"],
        )

        # Hyprland 0.56+ Lua mode
        lua_calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_is_hyprland_lua", return_value=True
        ), mock.patch.object(wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.0: lua_calls.append(cmd)):
            wm.focus_window("0xabc", wm_id="hyprland", workspace="2")
            wm.focus_window("0x999", wm_id="hyprland", workspace="special:minimized")
            wm.window_action("fullscreen", "0xabc", wm_id="hyprland", workspace="2")
            wm.window_action("floating", "0xabc", wm_id="hyprland")
            wm.window_action("minimize", "0xabc", wm_id="hyprland")
            wm.window_action("close", "0xabc", wm_id="hyprland")

        self.assertEqual(
            lua_calls[0],
            ["hyprctl", "eval", 'hl.dispatch(hl.dsp.focus({ workspace = 2 })); hl.dispatch(hl.dsp.focus({ window = "address:0xabc" }))'],
        )
        self.assertEqual(
            lua_calls[1],
            ["hyprctl", "eval", 'hl.dispatch(hl.dsp.window.move({ window = "address:0x999", workspace = "+0" })); hl.dispatch(hl.dsp.focus({ window = "address:0x999" }))'],
        )
        self.assertEqual(
            lua_calls[2],
            [
                "hyprctl",
                "eval",
                'hl.dispatch(hl.dsp.focus({ workspace = 2 })); hl.dispatch(hl.dsp.focus({ window = "address:0xabc" })); hl.dispatch(hl.dsp.window.fullscreen({ window = "address:0xabc", action = "toggle" }))',
            ],
        )
        self.assertEqual(
            lua_calls[3],
            ["hyprctl", "eval", 'hl.dispatch(hl.dsp.window.float({ window = "address:0xabc", action = "toggle" }))'],
        )
        self.assertEqual(
            lua_calls[4],
            ["hyprctl", "eval", 'hl.dispatch(hl.dsp.window.move({ window = "address:0xabc", workspace = "special:minimized", follow = false }))'],
        )
        self.assertEqual(
            lua_calls[5],
            ["hyprctl", "eval", 'hl.dispatch(hl.dsp.window.close({ window = "address:0xabc" }))'],
        )

    def test_new_telemetry_helpers_and_catalogs(self):
        # Catalogs include new bar modules and wallpaper widgets
        for mtype in ("temperature", "disk", "cpu_usage", "cpu_speed", "gpu_usage", "gpu_speed", "ram_usage"):
            self.assertIn(mtype, constants.MODULE_CATALOG)
        for ttype in ("temps", "clocks", "disk", "module", "cpu_usage", "cpu_speed", "gpu_usage", "gpu_speed", "ram_usage"):
            self.assertIn(ttype, constants.TILE_CATALOG)
            tile = constants.make_default_tile(f"t-{ttype}", ttype)
            merged = config._merge_tile(tile, 0)
            self.assertEqual(merged["type"], ttype)

        # Formatting and parsing helpers
        self.assertEqual(bar_modules.format_temp(50.0, "C"), "50°C")
        self.assertEqual(bar_modules.format_temp(0.0, "F"), "32°F")
        self.assertEqual(bar_modules.format_freq(4250.0, "GHz"), "4.25 GHz")
        self.assertEqual(bar_modules.format_freq(4250.0, "MHz"), "4250 MHz")
        self.assertEqual(bar_modules.format_freq(850.0, "GHz"), "850 MHz")
        self.assertEqual(bar_modules.format_bytes_short(1024 * 1024 * 1024 * 12), "12.0G")
        self.assertEqual(
            bar_modules._parse_amd_pp_dpm_sclk("0: 500Mhz \n1: 1850Mhz *\n2: 2400Mhz \n"),
            (1850.0, 2400.0),
        )
        root_disk = bar_modules.read_disk_usage("/")
        self.assertIsNotNone(root_disk)
        self.assertGreater(root_disk[3], 0)

    def test_bar_module_tile_bridge(self):
        tile_cfg = constants.make_default_tile("tile-mod-test", "module", "Disk on Wallpaper")
        tile_cfg["config"]["module_type"] = "disk"
        tile_cfg["config"]["module_config"] = {"path": "/", "display": "free", "interval": 30}

        # Verify BarModuleTile wires module defaults, WM event forwarding, and cleanup cleanly
        fake_mod = mock.MagicMock()
        fake_mod.widget = mock.MagicMock()
        fake_card = mock.MagicMock()
        fake_box = mock.MagicMock()

        with mock.patch.object(desktop_tiles, "_make_tile_card", return_value=fake_card), mock.patch.object(
            desktop_tiles, "_make_tile_header", return_value=mock.MagicMock()
        ), mock.patch.object(desktop_tiles.Gtk, "Box", return_value=fake_box), mock.patch.object(
            desktop_tiles.Gtk, "Label", return_value=mock.MagicMock()
        ), mock.patch.object(
            desktop_tiles.bar_modules, "build_module", return_value=fake_mod
        ) as mock_build:
            tile = desktop_tiles.build_desktop_tile(tile_cfg, full_cfg=constants.make_default_config(), monitor_name="DP-1")
            self.assertIsInstance(tile, desktop_tiles.BarModuleTile)
            self.assertEqual(mock_build.call_args[0][0]["type"], "disk")
            self.assertEqual(mock_build.call_args[0][0]["config"]["warn_percent"], 90)
            self.assertEqual(mock_build.call_args[0][3], "DP-1")
            tile.refresh_workspaces()
            tile.refresh_window()
            tile.cleanup()
            fake_mod.refresh_workspaces.assert_called_once()
            fake_mod.refresh_window.assert_called_once()
            fake_mod.cleanup.assert_called_once()

    def test_bar_module_tile_custom_widget_icon(self):
        cfg = constants.make_default_config()
        tile_cfg = constants.make_default_tile("tile-custom-mod", "module")
        tile_cfg["title"] = ""
        tile_cfg["config"]["module_type"] = "custom:custom-kernel"
        fake_mod = mock.MagicMock()
        fake_mod.widget = mock.MagicMock()
        with mock.patch.object(desktop_tiles, "_make_tile_card", return_value=mock.MagicMock()), mock.patch.object(
            desktop_tiles, "_make_tile_header", return_value=mock.MagicMock()
        ) as mock_hdr, mock.patch.object(desktop_tiles.Gtk, "Box", return_value=mock.MagicMock()), mock.patch.object(
            desktop_tiles.Gtk, "Label", return_value=mock.MagicMock()
        ), mock.patch.object(
            desktop_tiles.bar_modules, "build_module", return_value=fake_mod
        ):
            tile = desktop_tiles.build_desktop_tile(tile_cfg, full_cfg=cfg)
            self.assertEqual(mock_hdr.call_args[0][0], "Kernel Version")
            self.assertEqual(mock_hdr.call_args[0][1], "computer-symbolic")
            tile.cleanup()

    def test_all_wms_workspace_and_logout_dispatch(self):
        wms = ("hyprland", "sway", "niri", "qtile", "river", "wayfire", "labwc", "mangowc", "dwl")
        calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/fake"), mock.patch.object(
            wm, "_is_hyprland_lua", return_value=False
        ), mock.patch.object(wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.5: calls.append(cmd)):
            for w in wms:
                wm.switch_workspace(2, "2", wm_id=w)
                wm.cycle_workspace(1, wm_id=w)
                wm.run_logout(wm_id=w)
        self.assertGreaterEqual(len(calls), 18)

    def test_daemon_exec_command_prefers_local_over_installed(self):
        with mock.patch("shutil.which", return_value="/usr/bin/bar-gtk"):
            live_cmd = config.get_exec_command_for_daemon()
            self.assertEqual(live_cmd[0], sys.executable)
            self.assertTrue(live_cmd[1].endswith("app.py"))
            self.assertEqual(live_cmd[2], "--bar")

            auto_cmd = config.get_exec_command_for_daemon(prefer_installed=True)
            self.assertEqual(auto_cmd, ["/usr/bin/bar-gtk", "--bar"])

    def test_is_hyprland_lua_does_not_cache_transient_failure(self):
        old_val = wm._HYPR_LUA_MODE
        try:
            wm._HYPR_LUA_MODE = None
            with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch(
                "subprocess.run", side_effect=OSError("socket not ready")
            ):
                self.assertFalse(wm._is_hyprland_lua())
                self.assertIsNone(wm._HYPR_LUA_MODE)

            # Definitive legacy response caches False
            fake_legacy = mock.Mock(returncode=0, stdout="unknown request", stderr="")
            with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch(
                "subprocess.run", return_value=fake_legacy
            ):
                self.assertFalse(wm._is_hyprland_lua())
                self.assertIs(wm._HYPR_LUA_MODE, False)

            # Definitive Lua response caches True
            wm._HYPR_LUA_MODE = None
            fake_lua = mock.Mock(returncode=0, stdout="ok\n", stderr="")
            with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch(
                "subprocess.run", return_value=fake_lua
            ):
                self.assertTrue(wm._is_hyprland_lua())
                self.assertIs(wm._HYPR_LUA_MODE, True)
        finally:
            wm._HYPR_LUA_MODE = old_val

    def test_modern_wm_edge_cases(self):
        # Hyprland skips disabled monitors
        fake_mons = [
            {"name": "eDP-1", "disabled": True, "width": 1920, "height": 1080, "focused": False},
            {"name": "DP-1", "disabled": False, "width": 2560, "height": 1440, "focused": True},
        ]
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_run_json", return_value=fake_mons
        ):
            mons = wm.list_monitors(wm_id="hyprland")
            self.assertEqual([m["name"] for m in mons], ["DP-1"])

        # Niri switches named workspaces by name and numbered ones by index
        niri_calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/niri"), mock.patch.object(
            wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.5: niri_calls.append(cmd)
        ):
            wm.switch_workspace(2, "web", wm_id="niri")
            wm.switch_workspace(3, "3", wm_id="niri")
        self.assertEqual(niri_calls[0], ["niri", "msg", "action", "focus-workspace", "web"])
        self.assertEqual(niri_calls[1], ["niri", "msg", "action", "focus-workspace", "3"])

        # MangoWC reads active window via mmsg -g -c
        sample_mmsg = "DP-1 title Firefox Nightly\nDP-1 appid firefox\n"
        with mock.patch("shutil.which", return_value="/usr/bin/mmsg"), mock.patch.object(
            wm, "_run_text", return_value=sample_mmsg
        ):
            self.assertEqual(wm.get_active_window(wm_id="mangowc"), ("Firefox Nightly", "firefox"))

        # Hyprlauncher is detected when installed
        with mock.patch("shutil.which", side_effect=lambda b: "/usr/bin/hyprlauncher" if b == "hyprlauncher" else None):
            self.assertEqual(wm.detect_default_launcher(), "hyprlauncher")

        # Niri skips disabled outputs where logical is None
        fake_niri_outs = {
            "eDP-1": {"model": "Built-in", "logical": None},
            "DP-2": {"model": "External", "logical": {"width": 2560, "height": 1440}},
        }
        with mock.patch("shutil.which", return_value="/usr/bin/niri"), mock.patch.object(
            wm, "_run_json", return_value=fake_niri_outs
        ):
            mons = wm.list_monitors(wm_id="niri")
            self.assertEqual([m["name"] for m in mons], ["DP-2"])


class TestConflictLocking(unittest.TestCase):
    def test_empty_and_commented_css_have_no_conflicts(self):
        self.assertEqual(
            styles.analyze_custom_css_conflicts(""),
            {"bar": set(), "tile": set(), "global": set()},
        )
        commented = "/* .bar-shell { background-color: #111; border-radius: 12px; } */"
        self.assertEqual(
            styles.analyze_custom_css_conflicts(commented, bar_id="main", tile_id="tile-1"),
            {"bar": set(), "tile": set(), "global": set()},
        )

    def test_global_bar_and_scoped_bar_css_conflicts(self):
        global_css = """
        .bar-shell {
            background-color: #11121a;
            border-radius: 10px;
            box-shadow: none;
            font-size: 15px;
        }
        """
        res = styles.analyze_custom_css_conflicts(global_css, bar_id="main")
        self.assertTrue({"bg_color", "opacity", "border_radius", "shadow", "font_size", "color_schemes", "bar_presets"}.issubset(res["bar"]))
        self.assertIn("bar_presets", res["global"])

        scoped_css = "window.bar-id-dock .bar-shell { background-color: #222; color: #fff; }"
        res_dock = styles.analyze_custom_css_conflicts(scoped_css, bar_id="dock")
        res_main = styles.analyze_custom_css_conflicts(scoped_css, bar_id="main")
        self.assertIn("bg_color", res_dock["bar"])
        self.assertIn("fg_color", res_dock["bar"])
        self.assertEqual(res_main["bar"], set())
        self.assertEqual(res_dock["global"], set())

    def test_module_and_popover_css_conflicts(self):
        mod_css = """
        .bar-clock-btn { color: #ff0000; }
        .bar-module { background-color: rgba(255, 255, 255, 0.1); border-radius: 8px; }
        popover.bar-popover contents { min-width: 300px; padding: 16px; border-radius: 20px; font-size: 14px; }
        .bar-power-action { padding: 10px; }
        """
        res = styles.analyze_custom_css_conflicts(mod_css, bar_id="main")
        self.assertIn("module_bg_color", res["bar"])
        self.assertIn("module_opacity", res["bar"])
        self.assertIn("module_radius", res["bar"])
        self.assertIn("menu_width", res["bar"])
        self.assertIn("menu_padding", res["bar"])
        self.assertIn("menu_radius", res["bar"])
        self.assertIn("menu_item_padding", res["bar"])
        self.assertIn("menu_font_size", res["bar"])
        self.assertNotIn("color_schemes", res["bar"])
        self.assertNotIn("bar_presets", res["global"])

    def test_tile_css_conflicts(self):
        css = """
        .tile-card { background-color: #101018; border: 2px solid #fff; }
        .tile-card.tile-id-clock-1 { border-radius: 24px; }
        .tile-card .tile-hero-value { color: #00ff00; }
        """
        res_clock = styles.analyze_custom_css_conflicts(css, tile_id="clock-1")
        res_other = styles.analyze_custom_css_conflicts(css, tile_id="weather-1")
        self.assertTrue({"bg_color", "opacity", "use_accent_bg", "border_color", "border_opacity", "border_width", "border_radius"}.issubset(res_clock["tile"]))
        self.assertNotIn("border_radius", res_other["tile"])
        self.assertNotIn("fg_color", res_other["tile"])
        self.assertIn("tile_presets", res_other["global"])

    def test_conflict_widget_helpers(self):
        class DummyRow:
            def __init__(self, title, subtitle=""):
                self.title = title
                self.subtitle = subtitle
                self.sensitive = True
                self.use_markup = False
                self.tooltip = None

            def get_title(self):
                return self.title

            def set_title(self, t):
                self.title = t

            def set_subtitle(self, s):
                self.subtitle = s

            def set_use_markup(self, v):
                self.use_markup = v

            def set_sensitive(self, v):
                self.sensitive = v

            def set_tooltip_text(self, t):
                self.tooltip = t

        row = DummyRow("Colors & Opacity", "Base fill")
        widgets.set_row_conflict(row, "Base fill", "overridden by Custom CSS")
        self.assertFalse(row.sensitive)
        self.assertTrue(row.use_markup)
        self.assertEqual(row.title, "Colors &amp; Opacity")
        self.assertIn("#e01b24", row.subtitle)
        self.assertIn("(Locked: overridden by Custom CSS)", row.subtitle)
        self.assertEqual(row.tooltip, "Locked: overridden by Custom CSS")

        widgets.set_row_conflict(row, "Base fill", None)
        self.assertTrue(row.sensitive)
        self.assertFalse(row.use_markup)
        self.assertEqual(row.title, "Colors & Opacity")
        self.assertEqual(row.subtitle, "Base fill")
        self.assertIsNone(row.tooltip)

        class DummyBtn:
            def __init__(self):
                self.sensitive = True
                self.tooltip = None

            def set_sensitive(self, v):
                self.sensitive = v

            def set_tooltip_text(self, t):
                self.tooltip = t

        class DummyLabel:
            def __init__(self, text):
                self.text = text
                self.use_markup = False

            def set_markup(self, m):
                self.use_markup = True
                self.text = m

            def set_use_markup(self, v):
                self.use_markup = v

            def set_text(self, t):
                self.text = t

        btn = DummyBtn()
        lbl = DummyLabel("Floating style")
        widgets.set_card_conflict(btn, lbl, "Floating style", "overridden by Custom CSS")
        self.assertFalse(btn.sensitive)
        self.assertIn("(Locked: overridden by Custom CSS)", lbl.text)
        widgets.set_card_conflict(btn, lbl, "Floating style", None)
        self.assertTrue(btn.sensitive)
        self.assertFalse(lbl.use_markup)
        self.assertEqual(lbl.text, "Floating style")

    def test_css_conflict_analyzer_pseudo_descendant_and_island_mode(self):
        # Interactive pseudo classes and descendant selectors must NOT lock base controls
        css = """
        .bar-btn:hover { background-color: #333; }
        .tile-card:hover { border-color: #fff; box-shadow: none; }
        window.bar-id-main .bar-shell .bar-clock-btn { color: #ff0000; }
        .tile-card .tile-icon { color: #00ff00; }
        window.tile-id-t1 .bar-ws-btn.active { background-color: #ff00ff; }
        """
        res = styles.analyze_custom_css_conflicts(css, bar_id="main", tile_id="t1")
        self.assertEqual(res["bar"], set())
        self.assertEqual(res["tile"], set())
        self.assertEqual(res["global"], set())

        # Island mode maps .bar-module background/border/shadow overrides to bar bg/border/shadow
        island_css = ".bar-module { background-color: #111; border-width: 2px; box-shadow: none; }"
        res_normal = styles.analyze_custom_css_conflicts(island_css, bar_id="main", island_mode=False)
        res_island = styles.analyze_custom_css_conflicts(island_css, bar_id="main", island_mode=True)
        self.assertIn("module_bg_color", res_normal["bar"])
        self.assertNotIn("bg_color", res_normal["bar"])
        self.assertTrue({"bg_color", "opacity", "border_width", "shadow"}.issubset(res_island["bar"]))

        # Partial tweaks (glow, bottom border, top padding, narrow action font) do not over lock presets or broad sliders
        tweak_css = """
        .bar-shell { box-shadow: 0 0 18px cyan; border-bottom: 2px solid #cba6f7; padding-top: 6px; }
        .bar-power-action { font-size: 15px; }
        .bar-btn { border-radius: 999px; }
        .tile-card { box-shadow: none; }
        """
        res_tweak = styles.analyze_custom_css_conflicts(tweak_css, bar_id="main", tile_id="t1")
        self.assertIn("shadow", res_tweak["bar"])
        self.assertNotIn("bar_presets", res_tweak["global"])
        self.assertNotIn("color_schemes", res_tweak["bar"])
        self.assertNotIn("border_width", res_tweak["bar"])
        self.assertNotIn("padding_x", res_tweak["bar"])
        self.assertNotIn("menu_font_size", res_tweak["bar"])
        self.assertNotIn("module_radius", res_tweak["bar"])
        self.assertIn("shadow", res_tweak["tile"])
        self.assertNotIn("tile_presets", res_tweak["global"])


class TestV1ReleaseHardening(unittest.TestCase):
    def test_bar_merge_validation_and_id_deduplication(self):
        loaded = {
            "bars": [
                {"id": "", "edge": "diagonal", "layer": "mars", "height": 5, "font_size": 99},
                {"id": "dup", "edge": "left", "height": 40},
                {"id": "dup", "edge": "right", "height": 40},
            ],
            "desktop_tiles": [
                {"id": "t1", "type": "clock"},
                {"id": "t1", "type": "weather"},
            ],
        }
        merged = config._merge_config_dict(loaded)
        self.assertEqual(merged["bars"][0]["edge"], "top")
        self.assertEqual(merged["bars"][0]["layer"], "top")
        self.assertEqual(merged["bars"][0]["height"], 22)
        self.assertEqual(merged["bars"][0]["font_size"], 32)
        bar_ids = [b["id"] for b in merged["bars"]]
        self.assertEqual(len(bar_ids), len(set(bar_ids)))
        tile_ids = [t["id"] for t in merged["desktop_tiles"]]
        self.assertEqual(len(tile_ids), len(set(tile_ids)))

    def test_corrupt_config_creates_backup_and_falls_back(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            css_path = os.path.join(td, "custom.css")
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write("{broken json")
            with mock.patch.object(config, "CONFIG_PATH", cfg_path), mock.patch.object(
                config, "CUSTOM_CSS_PATH", css_path
            ):
                loaded = config.load_config(cfg_path)
            self.assertEqual(loaded["version"], 1)
            self.assertTrue(os.path.isfile(f"{cfg_path}.bak"))

    def test_autostart_desktop_write_and_remove(self):
        with tempfile.TemporaryDirectory() as td:
            auto_path = os.path.join(td, "bar-gtk.desktop")
            with mock.patch.object(config, "AUTOSTART_PATH", auto_path), mock.patch.object(
                config, "get_exec_command_for_daemon", return_value=["/opt/my app/bar-gtk", "--bar"]
            ):
                self.assertFalse(config.is_autostart_enabled())
                ok, err = config.set_autostart_enabled(True)
                self.assertTrue(ok, err)
                self.assertTrue(config.is_autostart_enabled())
                with open(auto_path, "r", encoding="utf-8") as f:
                    txt = f.read()
                self.assertIn('Exec="/opt/my app/bar-gtk" --bar', txt)
                ok2, err2 = config.set_autostart_enabled(False)
                self.assertTrue(ok2, err2)
                self.assertFalse(config.is_autostart_enabled())

    def test_app_cli_flags_and_stop_daemon_failure(self):
        import app as app_mod

        with mock.patch.object(sys, "argv", ["bar-gtk", "--version"]):
            self.assertEqual(app_mod.main(), 0)
        with mock.patch.object(sys, "argv", ["bar-gtk", "--help"]):
            self.assertEqual(app_mod.main(), 0)
        with mock.patch.object(sys, "argv", ["bar-gtk", "--reload"]), mock.patch.object(
            ipc, "reload_daemon", return_value=False
        ):
            self.assertEqual(app_mod.main(), 1)
        with mock.patch.object(sys, "argv", ["bar-gtk", "--toggle-tiles"]), mock.patch.object(
            ipc, "toggle_tiles_daemon", return_value=True
        ):
            self.assertEqual(app_mod.main(), 0)
        with mock.patch.object(ipc, "send_ipc_command", return_value={"ok": True}), mock.patch.object(
            ipc, "is_daemon_running", return_value=True
        ), mock.patch("time.sleep", return_value=None):
            self.assertFalse(ipc.stop_daemon())

    def test_vertical_bar_padding_and_accent_tile_hosted_contrast(self):
        vbar = constants.make_default_bar("side", "Side Bar")
        vbar["edge"] = "left"
        vbar["padding_x"] = 14
        vcss = styles.build_bar_css(vbar, "default")
        self.assertIn("padding: 14px 3px;", vcss)
        self.assertIn("var(--accent-fg-color, #ffffff)", vcss)

        tile = constants.make_default_tile("accent-mod", "module")
        tile["use_accent_bg"] = True
        tcss = styles.build_tile_css(tile, "ryzen")
        self.assertIn("color-mix(in srgb,", tcss)
        self.assertNotIn("window.tile-id-accent-mod .bar-ws-btn.active,\nwindow.tile-id-accent-mod .bar-task-btn.active {\n    background-color: #ff3b30;", tcss)

    def test_hyprland_named_workspaces_and_wm_env_precedence(self):
        fake_ws = [
            {"id": 1, "name": "1", "monitor": "DP-1", "windows": 2},
            {"id": -1337, "name": "web", "monitor": "DP-1", "windows": 1},
            {"id": -99, "name": "special:minimized", "monitor": "DP-1", "windows": 1},
        ]
        fake_mons = [{"name": "DP-1", "focused": True, "activeWorkspace": {"id": -1337}}]
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_run_json", side_effect=[fake_ws, fake_mons]
        ):
            ws = wm.get_workspaces(wm_id="hyprland")
        self.assertEqual([w["name"] for w in ws], ["1", "web"])
        self.assertTrue(ws[1]["active"])

        # Legacy switch_workspace prefixes named workspaces with name:
        calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_is_hyprland_lua", return_value=False
        ), mock.patch.object(wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.5: calls.append(cmd)):
            wm.switch_workspace(-1337, "web", wm_id="hyprland")
        self.assertEqual(calls[0], ["hyprctl", "dispatch", "workspace", "name:web"])

        # _ensure_wm_env does not scan for Hyprland when SWAYSOCK is already set
        with mock.patch.dict(os.environ, {"SWAYSOCK": "/run/user/1000/sway-ipc.sock"}, clear=True), mock.patch.object(
            wm, "_is_unix_socket_live", return_value=True
        ):
            self.assertEqual(wm.detect_wm(), "sway")

    def test_wm_quoting_and_batch_sanitization(self):
        # Hyprland legacy --batch strips semicolons so workspace names cannot inject dispatches
        hypr_calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_is_hyprland_lua", return_value=False
        ), mock.patch.object(wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.0: hypr_calls.append(cmd)):
            wm.focus_window("0xabc", wm_id="hyprland", workspace="web; dispatch exec evil")
        self.assertEqual(
            hypr_calls[0],
            ["hyprctl", "--batch", "dispatch workspace name:web dispatch exec evil ; dispatch focuswindow address:0xabc"],
        )

        # Sway switch_workspace puts -- before workspace and quotes separators
        sway_calls = []
        with mock.patch("shutil.which", return_value="/usr/bin/swaymsg"), mock.patch.object(
            wm, "_run_fire_and_reap", side_effect=lambda cmd, timeout=2.5: sway_calls.append(cmd)
        ):
            wm.switch_workspace(1, "2", wm_id="sway")
            wm.switch_workspace(2, "work; exec evil", wm_id="sway")
        self.assertEqual(sway_calls[0], ["swaymsg", "--", "workspace", "2"])
        self.assertEqual(sway_calls[1], ["swaymsg", "--", "workspace", '"work; exec evil"'])

        # Malformed JSON from compositor CLI does not crash get_workspaces
        with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"), mock.patch.object(
            wm, "_run_json", return_value={"error": "not a list"}
        ):
            self.assertEqual(wm.get_workspaces(wm_id="hyprland"), [])

    def test_sni_nested_icon_and_unloaded_ghost_filtering(self):
        with tempfile.TemporaryDirectory() as td:
            nested = os.path.join(td, "hicolor", "scalable", "apps")
            os.makedirs(nested, exist_ok=True)
            svg_path = os.path.join(nested, "discord-unread.svg")
            with open(svg_path, "w", encoding="utf-8") as f:
                f.write("<svg/>")
            self.assertEqual(sni_tray._find_icon_file(td, "discord-unread"), svg_path)

        mgr = sni_tray.TrayHostManager()
        item = sni_tray.TrayItemData("org.test.Ghost/StatusNotifierItem", "org.test.Ghost", "/StatusNotifierItem")
        mgr._items[item.key] = item
        # Unloaded item is hidden from get_items() until GetAll succeeds
        self.assertEqual(mgr.get_items(), [])
        item.loaded = True
        self.assertEqual(mgr.get_items(), [item])

    def test_bar_module_helpers_and_custom_widget_solo_tile(self):
        self.assertEqual(bar_modules._safe_int({"interval": None}, "interval", 5, lo=1), 5)
        self.assertEqual(bar_modules._safe_int({"interval": "bad"}, "interval", 5, lo=1), 5)
        self.assertEqual(bar_modules._safe_int({"interval": True}, "interval", 5, lo=1), 5)
        self.assertEqual(bar_modules._safe_int({"interval": "10"}, "interval", 5, lo=1, hi=8), 8)
        self.assertTrue(bar_modules._spawn_detached_argv(["/bin/true"]))

        with mock.patch("glob.glob", return_value=["/sys/class/backlight/acpi_video0", "/sys/class/backlight/amdgpu_bl1"]):
            self.assertEqual(bar_modules._find_backlight_device(), "/sys/class/backlight/amdgpu_bl1")

        # Linked custom widget wallpaper tile preserves custom:<id> reference
        import types
        import pages

        fake_app = types.SimpleNamespace(cfg=constants.make_default_config())
        wdef = fake_app.cfg["custom_widgets"][0]
        tile = pages._spawn_custom_widget_as_solo_tile(fake_app, wdef)
        self.assertEqual(tile["type"], "module")
        self.assertEqual(tile["config"]["module_type"], f"custom:{wdef['id']}")

    def test_zero_bars_persistence_and_global_style_copy(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            css_path = os.path.join(td, "custom.css")
            with mock.patch.object(config, "CONFIG_PATH", cfg_path), mock.patch.object(
                config, "CUSTOM_CSS_PATH", css_path
            ):
                cfg = constants.make_default_config()
                cfg["bars"] = []
                cfg["ui"]["selected_bar_id"] = ""
                config.save_config(cfg, cfg_path)

                loaded = config.load_config(cfg_path)
                self.assertEqual(loaded["bars"], [])
                self.assertEqual(loaded["ui"]["selected_bar_id"], "")
                self.assertIsNone(config.get_bar_by_id(loaded, ""))

                # Valid 0 bar config with desktop_tiles can be imported
                imported = config.import_config_from_file(cfg_path)
                self.assertIsNotNone(imported)
                self.assertEqual(imported["bars"], [])

        # Global bar style & global tile style copy helpers
        import types
        import pages

        cfg2 = constants.make_default_config()
        b1 = cfg2["bars"][0]
        b2 = constants.make_default_bar("bar-2", "Second Bar")
        b1["bg_color"] = "#123456"
        b1["height"] = 48
        cfg2["bars"].append(b2)
        fake_app = types.SimpleNamespace(cfg=cfg2, _global_bar_style=True)
        self.assertEqual(len(pages._get_style_target_bars(fake_app)), 2)
        copied = pages._copy_bar_style_to_all(fake_app, b1)
        self.assertEqual(copied, 1)
        self.assertEqual(b2["bg_color"], "#123456")
        self.assertEqual(b2["height"], 48)

        t1 = cfg2["desktop_tiles"][0]
        t1["bg_color"] = "#223344"
        t1["opacity"] = 0.5
        t1["border_radius"] = 12
        t1["click_through"] = True
        copied_t = pages._copy_tile_style_to_all(fake_app, t1)
        self.assertGreaterEqual(copied_t, 1)
        for t in cfg2["desktop_tiles"][1:]:
            self.assertEqual(t["bg_color"], "#223344")
            self.assertEqual(t["opacity"], 0.5)
            self.assertFalse(t.get("click_through", False))
            if t["shape"] == "circle":
                self.assertEqual(t["border_radius"], 999)

        # BAR_COLOR_FONT_KEYS copy does not overwrite geometry/margins/island_mode
        b1["height"] = 60
        b1["bg_color"] = "#654321"
        b2["height"] = 36
        pages._copy_bar_style_to_all(fake_app, b1, keys=pages.BAR_COLOR_FONT_KEYS)
        self.assertEqual(b2["bg_color"], "#654321")
        self.assertEqual(b2["height"], 36)

    def test_v1_final_audit_hardening(self):
        import app as app_mod

        # Unknown CLI flag returns exit code 2
        with mock.patch.object(sys, "argv", ["bar-gtk", "--unknown-flag"]):
            self.assertEqual(app_mod.main(), 2)

        # _merge_tile validates layer/anchor/border_width and _merge_config_dict deduplicates custom_widgets
        merged = config._merge_config_dict({
            "desktop_tiles": [{"id": "t1", "type": "clock", "layer": "mars", "anchor": "nowhere", "border_width": 99}],
            "custom_widgets": [
                {"id": "cw-1", "name": "One", "command": "echo 1"},
                {"id": "cw-1", "name": "Two", "command": "echo 2"},
            ],
        })
        self.assertEqual(merged["desktop_tiles"][0]["layer"], "bottom")
        self.assertEqual(merged["desktop_tiles"][0]["anchor"], "top-left")
        self.assertEqual(merged["desktop_tiles"][0]["border_width"], 8)
        cw_ids = [w["id"] for w in merged["custom_widgets"]]
        self.assertEqual(len(cw_ids), len(set(cw_ids)))

        # SNI invalid menu_path (not starting with /) falls back to ContextMenu instead of raising GLib.Error
        calls = []

        class DummyConn:
            def call(self, bus, path, iface, method, variant, *_rest):
                calls.append((iface, method))

        mgr = sni_tray.TrayHostManager()
        mgr._conn = DummyConn()
        item = sni_tray.TrayItemData("k", "org.test.App", "/StatusNotifierItem")
        item.menu_path = "invalid-relative-path"
        mgr.open_context_menu(item, mock.MagicMock())
        self.assertEqual(calls, [(sni_tray.ITEM_IFACE, "ContextMenu")])


if __name__ == "__main__":
    unittest.main()
