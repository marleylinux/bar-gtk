"""UI page builders for bar-gtk."""
import copy
import math
import shutil
import uuid

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import config as config_mod
import wm
from constants import (
    APP_ID,
    APP_NAME,
    APP_VER,
    BAR_COLOR_SCHEMES,
    BAR_TEMPLATES,
    MODULE_CATALOG,
    REPO_URL,
    STYLE_PRESETS,
    TILE_CATALOG,
    TILE_SHAPES,
    TILE_STYLE_PRESETS,
    make_bar_from_template,
    make_default_bar,
    make_default_tile,
)
from styles import analyze_custom_css_conflicts
from tile_canvas import DesktopCanvas
from widgets import (
    _build_monitor_card,
    _build_section_header,
    build_icon_picker_row,
    build_workspace_picker_row,
    open_app_picker_dialog,
    prevent_scroll_hijack,
    set_card_conflict,
    set_row_conflict,
    set_row_icon,
)


def _make_page_scaffold(name: str) -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_vexpand(True)
    scrolled.set_name(name)

    clamp = Adw.Clamp()
    clamp.set_maximum_size(1000)
    clamp.set_margin_top(24)
    clamp.set_margin_bottom(32)
    clamp.set_margin_start(16)
    clamp.set_margin_end(16)
    scrolled.set_child(clamp)

    main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    clamp.set_child(main_box)
    return scrolled, main_box


def _make_card_grid(cards: list[Gtk.Widget]) -> Gtk.Grid:
    grid = Gtk.Grid()
    grid.set_column_homogeneous(True)
    grid.set_row_homogeneous(False)
    grid.set_column_spacing(16)
    grid.set_row_spacing(16)
    grid.set_hexpand(True)

    count = len(cards)
    for i, card in enumerate(cards):
        if count == 1:
            grid.attach(card, 0, 0, 2, 1)
        elif count % 2 == 1 and i == count - 1:
            grid.attach(card, 0, i // 2, 2, 1)
        else:
            grid.attach(card, i % 2, i // 2, 1, 1)
    return grid


def _hex_to_rgba_obj(hex_str: str) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    if not rgba.parse(hex_str or "#1a1b26"):
        rgba.parse("#1a1b26")
    return rgba


def _rgba_obj_to_hex(rgba: Gdk.RGBA) -> str:
    r = max(0, min(255, int(round(rgba.red * 255))))
    g = max(0, min(255, int(round(rgba.green * 255))))
    b = max(0, min(255, int(round(rgba.blue * 255))))
    return f"#{r:02x}{g:02x}{b:02x}"


def _build_bar_selector_row(app) -> Adw.ComboRow:
    row = Adw.ComboRow()
    row.set_title("Selected Bar")
    row.set_subtitle("Choose which bar you are editing")
    set_row_icon(row, "video-display-symbolic")
    row._bar_ids = []
    row._bar_model_key = None

    def refresh():
        bars = app.cfg.get("bars") or []
        if not bars:
            model_key = (("No Bars Configured",), ())
            with app.syncing_ui():
                row._bar_ids = []
                if row._bar_model_key != model_key:
                    row._bar_model_key = model_key
                    row.set_model(Gtk.StringList.new(["No Bars Configured"]))
                row.set_selected(0)
                row.set_sensitive(False)
            return
        names = [b.get("name", b.get("id", "Bar")) for b in bars]
        ids = [b.get("id", "") for b in bars]
        model_key = (tuple(names), tuple(ids))
        sel_id = app.cfg.get("ui", {}).get("selected_bar_id")
        idx = ids.index(sel_id) if sel_id in ids else 0

        with app.syncing_ui():
            row.set_sensitive(True)
            row._bar_ids = ids
            if row._bar_model_key != model_key:
                row._bar_model_key = model_key
                row.set_model(Gtk.StringList.new(names))
            if row.get_selected() != idx and 0 <= idx < len(ids):
                row.set_selected(idx)

    def on_changed(combo, _spec):
        if app._syncing_ui:
            return
        ids = getattr(combo, "_bar_ids", [])
        idx = combo.get_selected()
        if 0 <= idx < len(ids):
            target_id = ids[idx]
            if target_id == (app.cfg.get("ui") or {}).get("selected_bar_id"):
                return
            # Defer switching to idle so the ComboRow dropdown finishes closing cleanly
            GLib.idle_add(app.select_bar, target_id)

    row.connect("notify::selected", on_changed)
    row.refresh_bar_list = refresh
    app.bar_selectors.append(row)
    refresh()
    return row


BAR_COLOR_FONT_KEYS = (
    "opacity", "bg_color", "fg_color", "module_bg_color", "module_opacity",
    "border_color", "border_width", "border_opacity", "sync_accent",
    "custom_accent", "font_family", "font_size", "font_weight", "icon_size",
)

BAR_STYLE_KEYS = (
    "height", "margin_top", "margin_bottom", "margin_left", "margin_right",
    "border_radius", "module_radius", "island_mode", "opacity", "bg_color",
    "fg_color", "module_bg_color", "module_opacity", "border_color",
    "border_width", "border_opacity", "shadow", "sync_accent",
    "custom_accent", "font_family", "font_size", "font_weight",
    "icon_size", "module_spacing", "padding_x",
    "menu_width", "menu_padding", "menu_radius", "menu_font_size", "menu_item_padding",
)

TILE_STYLE_KEYS = (
    "bg_color", "fg_color", "opacity", "border_radius", "border_width",
    "border_color", "border_opacity", "text_align", "show_title", "shadow",
    "sync_accent", "custom_accent", "use_accent_bg", "layer",
)


def _get_style_target_bars(app) -> list[dict]:
    """Return all bars when Global Bar Styling is active, otherwise just the selected bar."""
    if getattr(app, "_global_bar_style", False):
        return list(app.cfg.get("bars") or [])
    bar = app.get_selected_bar()
    return [bar] if bar is not None else []


def _copy_bar_style_to_all(app, source_bar: dict, keys: tuple[str, ...] = BAR_STYLE_KEYS) -> int:
    """Copy visual style keys from source_bar to every bar in config."""
    bars = app.cfg.get("bars") or []
    count = 0
    for b in bars:
        if b is source_bar:
            continue
        for k in keys:
            if k in source_bar:
                b[k] = copy.deepcopy(source_bar[k])
        count += 1
    return count


def _copy_tile_style_to_all(app, source_tile: dict) -> int:
    """Copy visual style keys from source_tile to every wallpaper widget."""
    tiles = app.cfg.get("desktop_tiles") or []
    count = 0
    for t in tiles:
        if t is source_tile:
            continue
        for k in TILE_STYLE_KEYS:
            if k not in source_tile:
                continue
            if k == "border_radius" and str(t.get("shape", "")).lower() in ("circle", "pill"):
                continue
            t[k] = copy.deepcopy(source_tile[k])
        count += 1
    return count


# ── Overview Page ──────────────────────────────────────────────────────────────


def _build_overview_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("overview")

    # Hero Banner
    hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    hero.add_css_class("hero-box")

    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
    hero_ic = Gtk.Image.new_from_icon_name(APP_ID)
    hero_ic.set_pixel_size(48)
    hero_ic.add_css_class("hero-icon")
    top.append(hero_ic)

    title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    title_col.set_hexpand(True)

    title_lbl = Gtk.Label(label=APP_NAME)
    title_lbl.add_css_class("hero-title")
    title_lbl.set_halign(Gtk.Align.START)
    title_col.append(title_lbl)

    sub_lbl = Gtk.Label(label="Native GTK4 Wayland bar and visual studio")
    sub_lbl.add_css_class("hero-subtitle")
    sub_lbl.set_halign(Gtk.Align.START)
    title_col.append(sub_lbl)
    top.append(title_col)

    status_pill = Gtk.Label(label="STOPPED")
    status_pill.add_css_class("live-status-pill")
    status_pill.add_css_class("off")
    status_pill.set_valign(Gtk.Align.CENTER)
    app.overview_status_pill = status_pill
    top.append(status_pill)

    hero.append(top)

    # Bar Daemon Control Buttons
    btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    btn_row.set_margin_top(4)

    btn_start = Gtk.Button(label="Start Bar")
    btn_start.add_css_class("preset-btn")
    btn_start.add_css_class("btn-power-saving")
    btn_start.connect("clicked", lambda _b: app.on_start_bar())
    app.btn_start_bar = btn_start
    btn_row.append(btn_start)

    btn_restart = Gtk.Button(label="Reload Live")
    btn_restart.add_css_class("preset-btn")
    btn_restart.add_css_class("btn-balance")
    btn_restart.connect("clicked", lambda _b: app.on_reload_bar())
    app.btn_reload_bar = btn_restart
    btn_row.append(btn_restart)

    btn_stop = Gtk.Button(label="Stop Bar")
    btn_stop.add_css_class("preset-btn")
    btn_stop.add_css_class("btn-max-performance")
    btn_stop.connect("clicked", lambda _b: app.on_stop_bar())
    app.btn_stop_bar = btn_stop
    btn_row.append(btn_stop)

    hero.append(btn_row)
    main_box.append(hero)

    # Live Environment Cards
    main_box.append(_build_section_header("Session Status", "computer-symbolic"))

    card_wm = _build_monitor_card("Wayland WM", "", "preferences-desktop-display-symbolic", wm.get_wm_display_name(), "WM", "system")
    card_mon = _build_monitor_card("Monitors", "active", "video-display-symbolic", "0", "DISPLAY", "perf")
    card_bars = _build_monitor_card("Configured Bars", "enabled", "view-paged-symbolic", "1", "LIVE", "live")
    card_tiles = _build_monitor_card("Wallpaper Widgets", "enabled", "starred-symbolic", "0/0", "LIVE", "live")
    app.card_wm = card_wm
    app.card_monitors = card_mon
    app.card_bars = card_bars
    app.card_tiles = card_tiles

    main_box.append(_make_card_grid([card_wm, card_mon, card_bars, card_tiles]))

    # Quick Presets (global across all bars)
    main_box.append(_build_section_header("Quick Style Presets (All Bars)", "preferences-desktop-appearance-symbolic"))

    preset_cards: list[Gtk.Widget] = []
    preset_card_meta: list[tuple[Gtk.Button, Gtk.Label, str]] = []
    for pkey, pinfo in STYLE_PRESETS.items():
        btn = Gtk.Button()
        btn.add_css_class("preset-card-btn")
        btn.set_hexpand(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ic = Gtk.Image.new_from_icon_name(pinfo["icon"])
        ic.add_css_class("category-icon")
        hdr.append(ic)
        lbl = Gtk.Label(label=pinfo["label"])
        lbl.add_css_class("heading")
        lbl.set_halign(Gtk.Align.START)
        hdr.append(lbl)
        box.append(hdr)

        desc = Gtk.Label(label=pinfo["description"])
        desc.add_css_class("dim-label")
        desc.set_halign(Gtk.Align.START)
        desc.set_xalign(0.0)
        desc.set_wrap(True)
        box.append(desc)

        btn.set_child(box)
        btn.connect("clicked", lambda _b, k=pkey: app.on_apply_preset(k))
        preset_cards.append(btn)
        preset_card_meta.append((btn, desc, pinfo["description"]))

    main_box.append(_make_card_grid(preset_cards))

    def refresh_overview_page():
        has_bars = bool(app.cfg.get("bars"))
        css_global = analyze_custom_css_conflicts(app.cfg.get("custom_css", ""))["global"]
        preset_lock = (
            "create a bar in Bars & Monitors first"
            if not has_bars
            else ("overridden by Custom CSS" if "bar_presets" in css_global else None)
        )
        for pbtn, pdesc, base_desc in preset_card_meta:
            set_card_conflict(pbtn, pdesc, base_desc, preset_lock)

    app.refresh_overview_page = refresh_overview_page
    refresh_overview_page()
    return scrolled


# ── Bars & Monitors Page ───────────────────────────────────────────────────────


def _build_bars_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("bars")

    main_box.append(_build_section_header("Manage Bars", "video-display-symbolic"))

    grp_manage = Adw.PreferencesGroup()
    selector = _build_bar_selector_row(app)
    grp_manage.add(selector)

    row_actions = Adw.ActionRow()
    row_actions.set_title("Bar Actions")
    row_actions.set_subtitle("Add a second bar, duplicate the current bar, or remove it")
    set_row_icon(row_actions, "list-add-symbolic")

    act_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    act_box.set_valign(Gtk.Align.CENTER)

    btn_new = Gtk.Button(label="New Bar")
    btn_new.add_css_class("filter-pill")
    btn_dup = Gtk.Button(label="Duplicate")
    btn_dup.add_css_class("filter-pill")
    btn_exp_bar = Gtk.Button(label="Export")
    btn_exp_bar.add_css_class("filter-pill")
    btn_exp_bar.set_tooltip_text("Export only this bar as a shareable JSON file")
    btn_imp_bar = Gtk.Button(label="Import")
    btn_imp_bar.add_css_class("filter-pill")
    btn_imp_bar.set_tooltip_text("Import a single bar JSON and add it to your bars")
    btn_del = Gtk.Button(label="Delete")
    btn_del.add_css_class("filter-pill")
    btn_del.add_css_class("destructive-action")

    def on_export_bar(_b):
        cur = app.get_selected_bar()
        if cur is None:
            return
        dlg = Gtk.FileDialog()
        dlg.set_title(f"Export {cur.get('name', 'Bar')}")
        slug = _slug_css_id(cur.get("name", "bar"), "bar").lower()
        dlg.set_initial_name(f"bar-gtk-{slug}.json")

        def _done(d, res):
            try:
                gf = d.save_finish(res)
                if gf and gf.get_path():
                    config_mod.export_bar_to_file(cur, gf.get_path())
                    app._show_toast(f"Exported {cur.get('name', 'bar')}")
            except GLib.Error:
                pass
            except OSError as e:
                app._show_toast(f"Export failed: {e}")

        dlg.save(app.win, None, _done)

    def on_import_bar(_b):
        dlg = Gtk.FileDialog()
        dlg.set_title("Import Bar Configuration")

        def _done(d, res):
            try:
                gf = d.open_finish(res)
                if gf and gf.get_path():
                    used_ids = {b.get("id", "") for b in (app.cfg.get("bars") or [])}
                    imported = config_mod.import_bar_from_file(gf.get_path(), existing_ids=used_ids)
                    if not imported:
                        app._show_toast("Could not read a valid bar from that file")
                        return
                    app.cfg.setdefault("bars", []).append(imported)
                    app.select_bar(imported["id"])
                    app.save_and_reload(f"Imported {imported.get('name', 'bar')}")
            except GLib.Error:
                pass

        dlg.open(app.win, None, _done)

    def on_new(_b):
        dlg = Adw.Dialog()
        dlg.set_title("Choose a New Bar Template")
        dlg.set_content_width(460)

        tb = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_margin_top(12)
        outer.set_margin_bottom(18)
        outer.set_margin_start(16)
        outer.set_margin_end(16)

        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")

        def _create_from(tkey: str, tlabel: str):
            n = len(app.cfg["bars"]) + 1
            new_id = f"bar-{uuid.uuid4().hex[:8]}"
            nb = make_bar_from_template(tkey, new_id, f"{tlabel} {n}" if n > 1 else tlabel)
            app.cfg["bars"].append(nb)
            app.select_bar(new_id)
            app.save_and_reload(f"Created {tlabel}")
            dlg.close()

        for tkey, tmeta in BAR_TEMPLATES.items():
            r = Adw.ActionRow()
            r.set_use_markup(False)
            r.set_title(tmeta["label"])
            r.set_subtitle(tmeta["description"])
            r.set_activatable(True)
            set_row_icon(r, tmeta["icon"])
            r.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            r.connect("activated", lambda _r, k=tkey, lbl=tmeta["label"]: _create_from(k, lbl))
            lb.append(r)

        outer.append(lb)
        tb.set_content(outer)
        dlg.set_child(tb)
        dlg.present(app.win)

    def on_dup(_b):
        cur = app.get_selected_bar()
        if cur is None:
            return
        dup = copy.deepcopy(cur)
        dup["id"] = f"bar-{uuid.uuid4().hex[:8]}"
        dup["name"] = f"{cur.get('name', 'Bar')} Copy"
        app.cfg["bars"].append(dup)
        app.select_bar(dup["id"])
        app.save_and_reload("Duplicated bar")

    def on_del(_b):
        cur = app.get_selected_bar()
        if cur is None:
            return
        bar_name = cur.get("name", "this bar")
        is_last = len(app.cfg.get("bars") or []) <= 1
        desc = (
            "This is your last bar. Deleting it will run bar-gtk with no bars (you can still use Wallpaper Widgets or add a new bar anytime)."
            if is_last
            else "This bar and its module layout will be removed."
        )
        dlg = Adw.AlertDialog.new(
            f"Delete {bar_name}?",
            desc,
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete Bar")
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def _on_resp(_d, resp):
            if resp == "delete":
                app.cfg["bars"] = [b for b in app.cfg["bars"] if b["id"] != cur["id"]]
                next_id = app.cfg["bars"][0]["id"] if app.cfg["bars"] else ""
                app.select_bar(next_id)
                app.save_and_reload(f"Deleted {bar_name}")

        dlg.connect("response", _on_resp)
        dlg.present(app.win)

    btn_new.connect("clicked", on_new)
    btn_dup.connect("clicked", on_dup)
    btn_exp_bar.connect("clicked", on_export_bar)
    btn_imp_bar.connect("clicked", on_import_bar)
    btn_del.connect("clicked", on_del)

    act_box.append(btn_new)
    act_box.append(btn_dup)
    act_box.append(btn_exp_bar)
    act_box.append(btn_imp_bar)
    act_box.append(btn_del)
    row_actions.add_suffix(act_box)
    grp_manage.add(row_actions)
    main_box.append(grp_manage)

    # Bar Placement & Behavior
    main_box.append(_build_section_header("Placement & Monitor", "preferences-desktop-display-symbolic"))

    grp_place = Adw.PreferencesGroup()

    sw_enabled = Adw.SwitchRow()
    sw_enabled.set_title("Enable Bar")
    sw_enabled.set_subtitle("Show this bar when the daemon is running")
    set_row_icon(sw_enabled, "object-select-symbolic")
    grp_place.add(sw_enabled)

    entry_name = Adw.EntryRow()
    entry_name.set_title("Bar Name")
    grp_place.add(entry_name)

    edge_values = ["top", "bottom", "left", "right"]
    edge_labels = ["Top", "Bottom", "Left", "Right"]
    combo_edge = Adw.ComboRow()
    combo_edge.set_title("Screen Edge")
    combo_edge.set_subtitle("Side of the monitor where the bar anchors")
    set_row_icon(combo_edge, "view-fullscreen-symbolic")
    combo_edge.set_model(Gtk.StringList.new(edge_labels))
    grp_place.add(combo_edge)

    combo_mon = Adw.ComboRow()
    combo_mon.set_title("Target Monitor")
    combo_mon.set_subtitle("Display on all monitors, primary only, or one specific output")
    set_row_icon(combo_mon, "video-display-symbolic")
    grp_place.add(combo_mon)

    def _on_bar_ws_picked(ws_str: str):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["workspaces"] = ws_str
        app.save_and_reload()

    init_bar = app.get_selected_bar()
    ws_bar_picker = build_workspace_picker_row(
        app,
        title="Pin to Workspaces",
        initial_ws=str(init_bar.get("workspaces", "")) if init_bar else "",
        on_changed=_on_bar_ws_picked,
    )
    grp_place.add(ws_bar_picker)

    layer_values = ["top", "bottom", "overlay", "background"]
    layer_labels = [
        "Above Open Apps (Default)",
        "Under Open Apps",
        "Overlay (Above Fullscreen)",
        "Wallpaper Layer (Lowest)",
    ]
    combo_layer = Adw.ComboRow()
    combo_layer.set_title("Wayland Layer")
    combo_layer.set_subtitle("Above Open Apps keeps your bar visible; Under Open Apps lets windows cover it")
    set_row_icon(combo_layer, "view-dual-symbolic")
    combo_layer.set_model(Gtk.StringList.new(layer_labels))
    grp_place.add(combo_layer)

    sw_excl = Adw.SwitchRow()
    sw_excl.set_title("Reserve Screen Space")
    sw_excl.set_subtitle("Prevent tiled windows from overlapping the bar (exclusive zone)")
    set_row_icon(sw_excl, "window-maximize-symbolic")
    grp_place.add(sw_excl)

    sw_full = Adw.SwitchRow()
    sw_full.set_title("Full Width Span")
    sw_full.set_subtitle("Stretch across the entire edge or shrink to fit modules like a dock")
    set_row_icon(sw_full, "object-flip-horizontal-symbolic")
    grp_place.add(sw_full)

    sw_autohide = Adw.SwitchRow()
    sw_autohide.set_title("Auto Hide (Reveal on Hover)")
    sw_autohide.set_subtitle("Hide into the screen edge and slide open when your mouse touches the edge")
    set_row_icon(sw_autohide, "view-conceal-symbolic")
    grp_place.add(sw_autohide)

    main_box.append(grp_place)

    def _sync_bars_conflicts(bar: dict):
        excl_lock = "disabled while Auto Hide is active" if bar.get("auto_hide", False) else None
        set_row_conflict(
            sw_excl,
            "Prevent tiled windows from overlapping the bar (exclusive zone)",
            excl_lock,
        )

    def refresh_bars_page():
        selector.refresh_bar_list()
        bar = app.get_selected_bar()
        has_bar = bar is not None
        btn_dup.set_sensitive(has_bar)
        btn_exp_bar.set_sensitive(has_bar)
        btn_del.set_sensitive(has_bar)
        grp_place.set_sensitive(has_bar)
        if not has_bar:
            btn_new.add_css_class("suggested-action")
            row_actions.set_subtitle("No bars configured. Click New Bar or Import, or run Wallpaper Widgets solo.")
            with app.syncing_ui():
                entry_name.set_text("")
            return
        btn_new.remove_css_class("suggested-action")
        row_actions.set_subtitle("Create, duplicate, share, or remove bars")
        with app.syncing_ui():
            sw_enabled.set_active(bool(bar.get("enabled", True)))
            new_name = str(bar.get("name", "Main Bar"))
            if entry_name.get_text() != new_name:
                entry_name.set_text(new_name)
            e_idx = edge_values.index(bar.get("edge", "top")) if bar.get("edge", "top") in edge_values else 0
            if combo_edge.get_selected() != e_idx:
                combo_edge.set_selected(e_idx)

            l_idx = layer_values.index(bar.get("layer", "top")) if bar.get("layer", "top") in layer_values else 0
            if combo_layer.get_selected() != l_idx:
                combo_layer.set_selected(l_idx)

            sw_excl.set_active(bool(bar.get("exclusive_zone", True)))
            sw_full.set_active(bool(bar.get("full_width", True)))
            sw_autohide.set_active(bool(bar.get("auto_hide", False)))

            mon_values = ["all", "primary"]
            mon_labels = ["All Monitors", "Primary Monitor"]
            for m in app.detected_monitors:
                mon_values.append(m["name"])
                res_txt = f" ({m['width']}x{m['height']})" if m.get("width") else ""
                mon_labels.append(f"{m['name']}{res_txt}")
            cur_mon = str(bar.get("monitor", "all"))
            if cur_mon not in mon_values:
                mon_values.append(cur_mon)
                mon_labels.append(cur_mon)
            mon_key = (tuple(mon_values), tuple(mon_labels))
            combo_mon._mon_values = mon_values
            if getattr(combo_mon, "_mon_model_key", None) != mon_key:
                combo_mon._mon_model_key = mon_key
                combo_mon.set_model(Gtk.StringList.new(mon_labels))
            m_idx = mon_values.index(cur_mon)
            if combo_mon.get_selected() != m_idx:
                combo_mon.set_selected(m_idx)
            ws_val = str(bar.get("workspaces", ""))
            ws_bar_picker.set_workspaces_string(ws_val)
        _sync_bars_conflicts(bar)

    def _on_enabled(sr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["enabled"] = sr.get_active()
        if hasattr(app, "refresh_tiles_manage_page"):
            app.refresh_tiles_manage_page()
        app.save_and_reload()

    def _on_name(er, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["name"] = er.get_text().strip() or "Bar"
        app.refresh_bar_selectors()
        app.save_and_reload(debounced=True)

    def _on_edge(cr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        idx = cr.get_selected()
        if 0 <= idx < len(edge_values):
            bar["edge"] = edge_values[idx]
            if hasattr(app, "refresh_style_geometry_page"):
                app.refresh_style_geometry_page()
            if hasattr(app, "refresh_tiles_manage_page"):
                app.refresh_tiles_manage_page()
            app.save_and_reload()

    def _on_mon(cr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        vals = getattr(cr, "_mon_values", ["all", "primary"])
        idx = cr.get_selected()
        if 0 <= idx < len(vals):
            bar["monitor"] = vals[idx]
            if hasattr(app, "refresh_tiles_manage_page"):
                app.refresh_tiles_manage_page()
            app.save_and_reload()

    def _on_layer(cr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        idx = cr.get_selected()
        if 0 <= idx < len(layer_values):
            bar["layer"] = layer_values[idx]
            app.save_and_reload()

    def _on_excl(sr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["exclusive_zone"] = sr.get_active()
        app.save_and_reload()

    def _on_full(sr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["full_width"] = sr.get_active()
        if hasattr(app, "refresh_tiles_manage_page"):
            app.refresh_tiles_manage_page()
        app.save_and_reload()

    def _on_autohide(sr, _s):
        if app._syncing_ui:
            return
        bar = app.get_selected_bar()
        if bar is None:
            return
        bar["auto_hide"] = sr.get_active()
        _sync_bars_conflicts(bar)
        app.save_and_reload()

    sw_enabled.connect("notify::active", _on_enabled)
    entry_name.connect("notify::text", _on_name)
    combo_edge.connect("notify::selected", _on_edge)
    combo_mon.connect("notify::selected", _on_mon)
    combo_layer.connect("notify::selected", _on_layer)
    sw_excl.connect("notify::active", _on_excl)
    sw_full.connect("notify::active", _on_full)
    sw_autohide.connect("notify::active", _on_autohide)

    app.refresh_bars_page = refresh_bars_page
    refresh_bars_page()
    return scrolled


# ── Modules & Layout Page ──────────────────────────────────────────────────────


def _open_module_config_dialog(app, entry: dict, on_saved=None) -> None:
    mtype = entry.get("type", "")
    if mtype.startswith("custom:"):
        wid = mtype.split(":", 1)[1]
        wdef = config_mod.get_custom_widget_by_id(app.cfg, wid)
        if wdef is not None:
            def _after_custom_edit():
                if callable(on_saved):
                    on_saved()
                for attr in ("refresh_modules_page", "refresh_studio_page", "refresh_tiles_manage_page"):
                    fn = getattr(app, attr, None)
                    if callable(fn):
                        fn()

            _open_custom_widget_dialog(app, wdef, _after_custom_edit)
            return
    mcfg = entry.setdefault("config", {})
    meta = MODULE_CATALOG.get(mtype, {"name": mtype})

    dlg = Adw.Dialog()
    dlg.set_title(f"Configure {meta.get('name', mtype)}")
    dlg.set_content_width(480)

    toolbar = Adw.ToolbarView()
    hdr = Adw.HeaderBar()
    toolbar.add_top_bar(hdr)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_margin_top(16)
    box.set_margin_bottom(20)
    box.set_margin_start(16)
    box.set_margin_end(16)

    missing_dep = wm.get_missing_module_dep(mtype)
    if missing_dep:
        warn_lbl = Gtk.Label(label=f"Optional dependency missing: {missing_dep}")
        warn_lbl.add_css_class("dep-warn-chip")
        warn_lbl.set_halign(Gtk.Align.START)
        box.append(warn_lbl)

    grp = Adw.PreferencesGroup()

    if mtype == "launcher":
        launcher_candidates = [
            ("Auto Detect Installed Launcher", ""),
            ("launcher-gtk", "launcher-gtk --toggle"),
            ("Hyprlauncher", "hyprlauncher"),
            ("Fuzzel", "fuzzel"),
            ("Rofi (drun)", "rofi -show drun"),
            ("Wofi (drun)", "wofi --show drun"),
            ("Walker", "walker"),
            ("Tofi", "tofi-drun --drun-launch=true"),
            ("Anyrun", "anyrun"),
            ("NWG Drawer", "nwg-drawer"),
            ("Vicinae", "vicinae toggle"),
            ("Sherlock", "sherlock"),
            ("Ulauncher", "ulauncher-toggle"),
            ("Bemenu", "bemenu-run"),
        ]
        cur_cmd = str(mcfg.get("command", "")).strip()
        l_labels: list[str] = ["Auto Detect Installed Launcher"]
        l_cmds: list[str] = [""]
        for lname, lcmd in launcher_candidates[1:]:
            bin_name = lcmd.split()[0]
            if shutil.which(bin_name) or cur_cmd == lcmd:
                lbl = lname if lname.lower() == bin_name.lower() else f"{lname} ({bin_name})"
                l_labels.append(lbl)
                l_cmds.append(lcmd)
        l_labels.append("Custom Command")
        l_cmds.append("__custom__")

        combo_launch = Adw.ComboRow(title="Launcher App")
        combo_launch.set_subtitle("Auto detects installed Wayland launchers on your system")
        combo_launch.set_model(Gtk.StringList.new(l_labels))
        if cur_cmd in l_cmds:
            combo_launch.set_selected(l_cmds.index(cur_cmd))
        else:
            combo_launch.set_selected(len(l_cmds) - 1)

        e_cmd = Adw.EntryRow(title="Custom Launcher Command")
        e_cmd.set_text(cur_cmd)
        e_cmd.set_visible(l_cmds[combo_launch.get_selected()] == "__custom__")
        combo_launch.connect("notify::selected", lambda cr, _s: e_cmd.set_visible(l_cmds[cr.get_selected()] == "__custom__"))

        icon_picker = build_icon_picker_row("Button Icon", str(mcfg.get("icon", "view-app-grid-symbolic")), WIDGET_ICON_CHOICES)
        e_lbl = Adw.EntryRow(title="Optional Label Text")
        e_lbl.set_text(str(mcfg.get("label", "")))
        e_tip = Adw.EntryRow(title="Hover Tooltip")
        e_tip.set_text(str(mcfg.get("tooltip", "App Launcher")))
        grp.add(combo_launch)
        grp.add(e_cmd)
        grp.add(icon_picker)
        grp.add(e_lbl)
        grp.add(e_tip)

        def save():
            chosen = l_cmds[combo_launch.get_selected()]
            mcfg["command"] = e_cmd.get_text().strip() if chosen == "__custom__" else chosen
            mcfg["icon"] = icon_picker.get_icon_name_value() or "view-app-grid-symbolic"
            mcfg["label"] = e_lbl.get_text().strip()
            mcfg["tooltip"] = e_tip.get_text().strip() or "App Launcher"
            app.save_and_reload("Updated App Launcher")
            dlg.close()

    elif mtype == "workspaces":
        sw_empty = Adw.SwitchRow(title="Show Empty Workspaces")
        sw_empty.set_active(bool(mcfg.get("show_empty", False)))
        spin_max = Adw.SpinRow.new_with_range(1, 20, 1)
        spin_max.set_title("Max Workspaces")
        spin_max.set_value(int(mcfg.get("max_workspaces", 10)))
        sw_scroll = Adw.SwitchRow(title="Scroll Wheel Switches Workspace")
        sw_scroll.set_active(bool(mcfg.get("scroll_switch", True)))
        combo_style = Adw.ComboRow(title="Indicator Style")
        combo_style.set_model(Gtk.StringList.new(["Numbers", "Dots"]))
        combo_style.set_selected(1 if mcfg.get("label_style") == "dots" else 0)
        grp.add(sw_empty)
        grp.add(spin_max)
        grp.add(sw_scroll)
        grp.add(combo_style)

        def save():
            mcfg["show_empty"] = sw_empty.get_active()
            mcfg["max_workspaces"] = int(spin_max.get_value())
            mcfg["scroll_switch"] = sw_scroll.get_active()
            mcfg["label_style"] = "dots" if combo_style.get_selected() == 1 else "number"
            app.save_and_reload("Updated Workspaces")
            dlg.close()

    elif mtype == "window":
        spin_chars = Adw.SpinRow.new_with_range(12, 120, 4)
        spin_chars.set_title("Max Title Characters")
        spin_chars.set_value(int(mcfg.get("max_chars", 48)))
        e_empty = Adw.EntryRow(title="Empty Desktop Text")
        e_empty.set_text(str(mcfg.get("empty_text", "Desktop")))
        sw_cls = Adw.SwitchRow(title="Prefix With App Class")
        sw_cls.set_active(bool(mcfg.get("show_app_class", False)))
        e_click = Adw.EntryRow(title="On Click Command (optional)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        grp.add(spin_chars)
        grp.add(e_empty)
        grp.add(sw_cls)
        grp.add(e_click)

        def save():
            mcfg["max_chars"] = int(spin_chars.get_value())
            mcfg["empty_text"] = e_empty.get_text().strip() or "Desktop"
            mcfg["show_app_class"] = sw_cls.get_active()
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated Active Window")
            dlg.close()

    elif mtype == "clock":
        clock_styles = [
            ("short_date", "Short Date & Time (e.g. Sun Dec 27  22:15)"),
            ("time_only", "Time Only (e.g. 22:15)"),
            ("full_day", "Weekday & Time (e.g. Sunday, 22:15)"),
            ("iso_date", "Numeric Date & Time (e.g. 2026-12-27  22:15)"),
            ("custom", "Custom strftime Format"),
        ]
        cur_fmt = str(mcfg.get("format", "%a %b %d  %H:%M")).strip()

        def _build_clock_fmt(style_key: str, use_12h: bool, show_sec: bool) -> str:
            if use_12h:
                tpart = "%I:%M:%S %p" if show_sec else "%I:%M %p"
            else:
                tpart = "%H:%M:%S" if show_sec else "%H:%M"
            if style_key == "time_only":
                return tpart
            if style_key == "full_day":
                return f"%A, {tpart}"
            if style_key == "iso_date":
                return f"%Y-%m-%d  {tpart}"
            return f"%a %b %d  {tpart}"

        def _detect_clock_style(fmt_str: str) -> str:
            if not fmt_str:
                return "short_date"
            for skey in ("short_date", "time_only", "full_day", "iso_date"):
                for use_12h in (False, True):
                    for show_sec in (False, True):
                        if fmt_str == _build_clock_fmt(skey, use_12h, show_sec):
                            return skey
            return "custom"

        detected_style = _detect_clock_style(cur_fmt)
        style_keys = [x[0] for x in clock_styles]
        combo_cstyle = Adw.ComboRow(title="Clock Display Style")
        combo_cstyle.set_use_markup(False)
        combo_cstyle.set_model(Gtk.StringList.new([x[1] for x in clock_styles]))
        combo_cstyle.set_selected(style_keys.index(detected_style))

        e_fmt = Adw.EntryRow(title="Custom strftime Format")
        e_fmt.set_text(cur_fmt or "%a %b %d  %H:%M")
        e_fmt.set_visible(detected_style == "custom")

        sw_12h = Adw.SwitchRow(title="12 Hour Clock (AM / PM)")
        sw_12h.set_active(bool(mcfg.get("format_12h", False)) or ("%I" in cur_fmt))
        sw_sec = Adw.SwitchRow(title="Show Seconds")
        sw_sec.set_active(bool(mcfg.get("show_seconds", False)) or ("%S" in cur_fmt))
        sw_cal = Adw.SwitchRow(title="Calendar Popover on Click")
        sw_cal.set_active(bool(mcfg.get("show_calendar", True)))

        def _on_cstyle_changed(cr, _s):
            is_cust = style_keys[cr.get_selected()] == "custom"
            e_fmt.set_visible(is_cust)
            sw_12h.set_visible(not is_cust)
            sw_sec.set_visible(not is_cust)

        combo_cstyle.connect("notify::selected", _on_cstyle_changed)
        _on_cstyle_changed(combo_cstyle, None)

        grp.add(combo_cstyle)
        grp.add(e_fmt)
        grp.add(sw_12h)
        grp.add(sw_sec)
        grp.add(sw_cal)

        def save():
            skey = style_keys[combo_cstyle.get_selected()]
            use_12h = sw_12h.get_active()
            show_sec = sw_sec.get_active()
            mcfg["format_12h"] = use_12h
            mcfg["show_seconds"] = show_sec
            mcfg["format"] = (e_fmt.get_text().strip() or "%a %b %d  %H:%M") if skey == "custom" else _build_clock_fmt(skey, use_12h, show_sec)
            mcfg["show_calendar"] = sw_cal.get_active()
            app.save_and_reload("Updated Clock")
            dlg.close()

    elif mtype == "audio":
        sp_step = Adw.SpinRow.new_with_range(1, 20, 1)
        sp_step.set_title("Scroll Step (%)")
        sp_step.set_value(int(mcfg.get("step", 5)))
        sp_max = Adw.SpinRow.new_with_range(100, 200, 10)
        sp_max.set_title("Maximum Volume (%)")
        sp_max.set_value(int(mcfg.get("max_volume", 150)))
        sw_pct = Adw.SwitchRow(title="Show Percentage Label")
        sw_pct.set_active(bool(mcfg.get("show_percent", True)))
        grp.add(sp_step)
        grp.add(sp_max)
        grp.add(sw_pct)
        grp.set_description("Scroll wheel adjusts volume, middle click toggles mute, and click opens the output device switcher.")

        def save():
            mcfg["step"] = int(sp_step.get_value())
            mcfg["max_volume"] = int(sp_max.get_value())
            mcfg["show_percent"] = sw_pct.get_active()
            app.save_and_reload("Updated Sound & Volume")
            dlg.close()

    elif mtype == "network":
        sw_lbl = Adw.SwitchRow(title="Show Network Name")
        sw_lbl.set_active(bool(mcfg.get("show_label", True)))
        sp_int = Adw.SpinRow.new_with_range(2, 60, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 5)))
        grp.add(sw_lbl)
        grp.add(sp_int)

        def save():
            mcfg["show_label"] = sw_lbl.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            app.save_and_reload("Updated Network")
            dlg.close()

    elif mtype == "battery":
        sw_pct = Adw.SwitchRow(title="Show Percentage Label")
        sw_pct.set_active(bool(mcfg.get("show_percent", True)))
        sp_low = Adw.SpinRow.new_with_range(5, 50, 5)
        sp_low.set_title("Low Battery Threshold (%)")
        sp_low.set_value(int(mcfg.get("low_threshold", 20)))
        sw_hide = Adw.SwitchRow(title="Auto Hide When No Battery Found")
        sw_hide.set_active(bool(mcfg.get("hide_when_missing", True)))
        e_click = Adw.EntryRow(title="On Click Command (optional)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        grp.add(sw_pct)
        grp.add(sp_low)
        grp.add(sw_hide)
        grp.add(e_click)

        def save():
            mcfg["show_percent"] = sw_pct.get_active()
            mcfg["low_threshold"] = int(sp_low.get_value())
            mcfg["hide_when_missing"] = sw_hide.get_active()
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated Battery")
            dlg.close()

    elif mtype == "telemetry":
        sw_cpu = Adw.SwitchRow(title="Show CPU Usage")
        sw_cpu.set_active(bool(mcfg.get("show_cpu", True)))
        sw_ram = Adw.SwitchRow(title="Show RAM Usage")
        sw_ram.set_active(bool(mcfg.get("show_ram", True)))
        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 2)))
        e_click = Adw.EntryRow(title="On Click Command (blank = auto system monitor)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        grp.add(sw_cpu)
        grp.add(sw_ram)
        grp.add(sp_int)
        grp.add(e_click)

        def save():
            mcfg["show_cpu"] = sw_cpu.get_active()
            mcfg["show_ram"] = sw_ram.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated CPU & RAM")
            dlg.close()

    elif mtype in ("cpu_usage", "gpu_usage"):
        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 2)))
        e_click = Adw.EntryRow(title="On Click Command (blank = auto system monitor)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        grp.add(sp_int)
        grp.add(e_click)

        def save():
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload(f"Updated {meta['name']}")
            dlg.close()

    elif mtype in ("cpu_speed", "gpu_speed"):
        default_unit = "GHz" if mtype == "cpu_speed" else "MHz"
        c_unit = Adw.ComboRow(title="Frequency Unit")
        c_unit.set_model(Gtk.StringList.new(["GHz (e.g. 4.25 GHz)", "MHz (e.g. 4250 MHz)"]))
        c_unit.set_selected(1 if str(mcfg.get("unit", default_unit)).lower() == "mhz" else 0)
        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 2)))
        e_click = Adw.EntryRow(title="On Click Command (blank = auto system monitor)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        for r in (c_unit, sp_int, e_click):
            grp.add(r)

        def save():
            mcfg["unit"] = "MHz" if c_unit.get_selected() == 1 else "GHz"
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload(f"Updated {meta['name']}")
            dlg.close()

    elif mtype == "ram_usage":
        disp_vals = ["percent", "used"]
        c_disp = Adw.ComboRow(title="Display Style")
        c_disp.set_model(Gtk.StringList.new(["Percentage (e.g. RAM 44%)", "Used / Total (e.g. RAM 14.2/32G)"]))
        cur_d = str(mcfg.get("display", "percent")).lower()
        c_disp.set_selected(disp_vals.index(cur_d) if cur_d in disp_vals else 0)
        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 2)))
        e_click = Adw.EntryRow(title="On Click Command (blank = auto system monitor)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        for r in (c_disp, sp_int, e_click):
            grp.add(r)

        def save():
            mcfg["display"] = disp_vals[c_disp.get_selected()]
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated RAM Usage")
            dlg.close()

    elif mtype == "temperature":
        src_vals = ["both", "cpu", "gpu"]
        src_lbls = ["CPU & GPU", "CPU Only", "GPU Only"]
        c_src = Adw.ComboRow(title="Sensors to Display")
        c_src.set_model(Gtk.StringList.new(src_lbls))
        cur_src = str(mcfg.get("source", "both")).lower()
        c_src.set_selected(src_vals.index(cur_src) if cur_src in src_vals else 0)

        c_unit = Adw.ComboRow(title="Temperature Unit")
        c_unit.set_model(Gtk.StringList.new(["Celsius (°C)", "Fahrenheit (°F)"]))
        c_unit.set_selected(1 if str(mcfg.get("unit", "C")).upper() == "F" else 0)

        sp_warn = Adw.SpinRow.new_with_range(40, 115, 5)
        sp_warn.set_title("Warning Threshold (°C)")
        sp_warn.set_value(int(mcfg.get("warn_temp", 80)))

        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 3)))

        e_click = Adw.EntryRow(title="On Click Command (blank = sensor popover)")
        e_click.set_text(str(mcfg.get("on_click", "")))

        for r in (c_src, c_unit, sp_warn, sp_int, e_click):
            grp.add(r)

        def save():
            mcfg["source"] = src_vals[c_src.get_selected()]
            mcfg["unit"] = "F" if c_unit.get_selected() == 1 else "C"
            mcfg["warn_temp"] = int(sp_warn.get_value())
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated Temperature")
            dlg.close()

    elif mtype == "disk":
        e_path = Adw.EntryRow(title="Mount Path")
        e_path.set_text(str(mcfg.get("path", "/")))

        disp_vals = ["free", "used", "percent"]
        disp_lbls = ["Free Space (e.g. 142G free)", "Used / Total (e.g. 88G/250G)", "Used Percent (e.g. 35%)"]
        c_disp = Adw.ComboRow(title="Bar Label Style")
        c_disp.set_model(Gtk.StringList.new(disp_lbls))
        cur_disp = str(mcfg.get("display", "free")).lower()
        c_disp.set_selected(disp_vals.index(cur_disp) if cur_disp in disp_vals else 0)

        sp_warn = Adw.SpinRow.new_with_range(50, 99, 5)
        sp_warn.set_title("High Usage Warning (%)")
        sp_warn.set_value(int(mcfg.get("warn_percent", 90)))

        sp_int = Adw.SpinRow.new_with_range(5, 300, 5)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 30)))

        e_click = Adw.EntryRow(title="On Click Command (blank = drives popover)")
        e_click.set_text(str(mcfg.get("on_click", "")))

        for r in (e_path, c_disp, sp_warn, sp_int, e_click):
            grp.add(r)

        def save():
            mcfg["path"] = e_path.get_text().strip() or "/"
            mcfg["display"] = disp_vals[c_disp.get_selected()]
            mcfg["warn_percent"] = int(sp_warn.get_value())
            mcfg["interval"] = int(sp_int.get_value())
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated Disk Usage")
            dlg.close()

    elif mtype == "media":
        sp_chars = Adw.SpinRow.new_with_range(12, 80, 4)
        sp_chars.set_title("Max Title Characters")
        sp_chars.set_value(int(mcfg.get("max_chars", 28)))
        sw_hide = Adw.SwitchRow(title="Auto Hide When Nothing Playing")
        sw_hide.set_active(bool(mcfg.get("hide_when_stopped", True)))
        sp_int = Adw.SpinRow.new_with_range(1, 15, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 2)))
        grp.add(sp_chars)
        grp.add(sw_hide)
        grp.add(sp_int)

        def save():
            mcfg["max_chars"] = int(sp_chars.get_value())
            mcfg["hide_when_stopped"] = sw_hide.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            app.save_and_reload("Updated Media Player")
            dlg.close()

    elif mtype == "backlight":
        sp_step = Adw.SpinRow.new_with_range(1, 25, 1)
        sp_step.set_title("Scroll Step (%)")
        sp_step.set_value(int(mcfg.get("step", 5)))
        sw_pct = Adw.SwitchRow(title="Show Percentage Label")
        sw_pct.set_active(bool(mcfg.get("show_percent", True)))
        sw_hide = Adw.SwitchRow(title="Auto Hide When No Backlight Found")
        sw_hide.set_active(bool(mcfg.get("hide_when_missing", True)))
        e_click = Adw.EntryRow(title="On Click Command (optional)")
        e_click.set_text(str(mcfg.get("on_click", "")))
        grp.add(sp_step)
        grp.add(sw_pct)
        grp.add(sw_hide)
        grp.add(e_click)

        def save():
            mcfg["step"] = int(sp_step.get_value())
            mcfg["show_percent"] = sw_pct.get_active()
            mcfg["hide_when_missing"] = sw_hide.get_active()
            mcfg["on_click"] = e_click.get_text().strip()
            app.save_and_reload("Updated Brightness")
            dlg.close()

    elif mtype == "bluetooth":
        sw_lbl = Adw.SwitchRow(title="Show Device or Power Label")
        sw_lbl.set_active(bool(mcfg.get("show_label", True)))
        sp_int = Adw.SpinRow.new_with_range(3, 60, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 6)))
        grp.add(sw_lbl)
        grp.add(sp_int)

        def save():
            mcfg["show_label"] = sw_lbl.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            app.save_and_reload("Updated Bluetooth")
            dlg.close()

    elif mtype == "keyboard":
        sw_short = Adw.SwitchRow(title="Use Short 2 Letter Code")
        sw_short.set_active(bool(mcfg.get("short_name", True)))
        sp_int = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 3)))
        grp.add(sw_short)
        grp.add(sp_int)

        def save():
            mcfg["short_name"] = sw_short.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            app.save_and_reload("Updated Keyboard Layout")
            dlg.close()

    elif mtype == "caffeine":
        sw_lbl = Adw.SwitchRow(title="Show Awake / Sleep Text Label")
        sw_lbl.set_active(bool(mcfg.get("show_label", False)))
        grp.add(sw_lbl)

        def save():
            mcfg["show_label"] = sw_lbl.get_active()
            app.save_and_reload("Updated Keep Awake")
            dlg.close()

    elif mtype == "tray":
        combo_style = Adw.ComboRow(title="Icon Style")
        combo_style.set_subtitle("Switch between full color app icons and monochrome icons")
        combo_style.set_model(Gtk.StringList.new(["Colored", "Monochrome"]))
        combo_style.set_selected(1 if mcfg.get("icon_style") == "monochrome" else 0)
        sp_size = Adw.SpinRow.new_with_range(12, 28, 1)
        sp_size.set_title("Icon Size (px)")
        sp_size.set_value(int(mcfg.get("icon_size", 18)))
        sp_gap = Adw.SpinRow.new_with_range(0, 20, 1)
        sp_gap.set_title("Icon Spacing (px)")
        sp_gap.set_value(int(mcfg.get("spacing", 6)))
        sw_hide = Adw.SwitchRow(title="Hide When Empty")
        sw_hide.set_active(bool(mcfg.get("hide_when_empty", True)))
        grp.add(combo_style)
        grp.add(sp_size)
        grp.add(sp_gap)
        grp.add(sw_hide)
        grp.set_description("Left click activates the app, right click opens the app menu, middle click runs secondary action, and scroll adjusts supported tray apps.")

        def save():
            mcfg["icon_style"] = "monochrome" if combo_style.get_selected() == 1 else "color"
            mcfg["icon_size"] = int(sp_size.get_value())
            mcfg["spacing"] = int(sp_gap.get_value())
            mcfg["hide_when_empty"] = sw_hide.get_active()
            app.save_and_reload("Updated System Tray")
            dlg.close()

    elif mtype == "notifications":
        sw_cnt = Adw.SwitchRow(title="Show Unread Count Badge")
        sw_cnt.set_active(bool(mcfg.get("show_count", True)))
        sp_int = Adw.SpinRow.new_with_range(2, 30, 1)
        sp_int.set_title("Refresh Interval (seconds)")
        sp_int.set_value(int(mcfg.get("interval", 3)))
        grp.add(sw_cnt)
        grp.add(sp_int)
        grp.set_description("Left click opens/restores notifications, right click toggles Do Not Disturb, middle click clears all. Works with swaync, mako, dunst, and fnott.")

        def save():
            mcfg["show_count"] = sw_cnt.get_active()
            mcfg["interval"] = int(sp_int.get_value())
            app.save_and_reload("Updated Notifications & DND")
            dlg.close()

    elif mtype == "taskbar":
        sw_ws = Adw.SwitchRow(title="Current Workspace Only")
        sw_ws.set_subtitle("Turn off to show open windows from all workspaces and jump to their workspace on click")
        sw_ws.set_active(bool(mcfg.get("current_workspace_only", True)))
        sw_titles = Adw.SwitchRow(title="Show Window Titles Next to Icons")
        sw_titles.set_active(bool(mcfg.get("show_titles", False)))
        sw_rcmenu = Adw.SwitchRow(title="Right Click Window Menu")
        sw_rcmenu.set_subtitle("Right click any icon to focus, fullscreen, float, close, or force kill")
        sw_rcmenu.set_active(bool(mcfg.get("right_click_menu", True)))
        sp_max = Adw.SpinRow.new_with_range(2, 24, 1)
        sp_max.set_title("Max Windows Shown")
        sp_max.set_value(int(mcfg.get("max_windows", 10)))
        sp_isz = Adw.SpinRow.new_with_range(14, 28, 1)
        sp_isz.set_title("Icon Size (px)")
        sp_isz.set_value(int(mcfg.get("icon_size", 18)))
        grp.add(sw_ws)
        grp.add(sw_titles)
        grp.add(sw_rcmenu)
        grp.add(sp_max)
        grp.add(sp_isz)
        grp.set_description("Works natively on Hyprland, Sway, Niri, and Qtile. On wlroots compositors (River, Labwc, Wayfire, MangoWC, dwl), install lswt and wlrctl.")

        def save():
            mcfg["current_workspace_only"] = sw_ws.get_active()
            mcfg["show_titles"] = sw_titles.get_active()
            mcfg["right_click_menu"] = sw_rcmenu.get_active()
            mcfg["max_windows"] = int(sp_max.get_value())
            mcfg["icon_size"] = int(sp_isz.get_value())
            app.save_and_reload("Updated Window Taskbar")
            dlg.close()

    elif mtype == "bar_settings":
        icon_picker = build_icon_picker_row("Button Icon", str(mcfg.get("icon", "preferences-system-symbolic")), WIDGET_ICON_CHOICES)
        grp.add(icon_picker)

        def save():
            mcfg["icon"] = icon_picker.get_icon_name_value() or "preferences-system-symbolic"
            app.save_and_reload("Updated Bar Settings Button")
            dlg.close()

    elif mtype == "tiles_toggle":
        icon_picker = build_icon_picker_row("Button Icon", str(mcfg.get("icon", "view-grid-symbolic")), WIDGET_ICON_CHOICES)
        grp.add(icon_picker)

        def save():
            mcfg["icon"] = icon_picker.get_icon_name_value() or "view-grid-symbolic"
            app.save_and_reload("Updated Wallpaper Widgets Toggle")
            dlg.close()

    elif mtype == "quick_settings":
        sw_icons = Adw.SwitchRow(title="Show Live Status Icons on Bar")
        sw_icons.set_subtitle("Show compact network, volume, and power icons on the bar button instead of a single gear icon")
        sw_icons.set_active(bool(mcfg.get("show_status_icons", True)))
        sp_pw = Adw.SpinRow.new_with_range(260, 420, 10)
        sp_pw.set_title("Panel Width (px)")
        sp_pw.set_value(int(mcfg.get("panel_width", 320)))
        sp_step = Adw.SpinRow.new_with_range(1, 20, 1)
        sp_step.set_title("Volume Scroll Step (%)")
        sp_step.set_value(int(mcfg.get("step", 5)))
        sw_mic = Adw.SwitchRow()
        sw_mic.set_use_markup(False)
        sw_mic.set_title("Show Microphone Slider & Mute")
        sw_mic.set_active(bool(mcfg.get("show_mic", True)))
        sw_br = Adw.SwitchRow(title="Show Brightness Slider")
        sw_br.set_subtitle("Automatically hides on desktop machines without a laptop backlight")
        sw_br.set_active(bool(mcfg.get("show_brightness", True)))
        sw_pp = Adw.SwitchRow(title="Show Power Profiles")
        sw_pp.set_subtitle("Auto hides unless powerprofilesctl is installed")
        sw_pp.set_active(bool(mcfg.get("show_power_profiles", True)))
        sw_nl = Adw.SwitchRow(title="Show Night Light Toggle")
        sw_nl.set_subtitle("Supports hyprsunset, wlsunset, and gammastep")
        sw_nl.set_active(bool(mcfg.get("show_night_light", True)))
        sw_pwr = Adw.SwitchRow(title="Show Power Options Drawer")
        sw_pwr.set_active(bool(mcfg.get("show_power", True)))
        for r in (sw_icons, sp_pw, sp_step, sw_mic, sw_br, sw_pp, sw_nl, sw_pwr):
            grp.add(r)
        grp.set_description("Minimal control center panel with volume, mic, brightness, power profiles, WiFi, Bluetooth, Do Not Disturb, Night Light, Keep Awake, Wallpaper Widgets toggle, and power controls.")

        def save():
            mcfg["show_status_icons"] = sw_icons.get_active()
            mcfg["panel_width"] = int(sp_pw.get_value())
            mcfg["step"] = int(sp_step.get_value())
            mcfg["show_mic"] = sw_mic.get_active()
            mcfg["show_brightness"] = sw_br.get_active()
            mcfg["show_power_profiles"] = sw_pp.get_active()
            mcfg["show_night_light"] = sw_nl.get_active()
            mcfg["show_power"] = sw_pwr.get_active()
            app.save_and_reload("Updated Quick Settings Panel")
            dlg.close()

    elif mtype == "separator":
        sp_m = Adw.SpinRow.new_with_range(0, 24, 1)
        sp_m.set_title("Outer Margin (px)")
        sp_m.set_value(int(mcfg.get("margin", 4)))
        grp.add(sp_m)

        def save():
            mcfg["margin"] = int(sp_m.get_value())
            app.save_and_reload("Updated Divider")
            dlg.close()

    elif mtype == "power":
        lock_candidates = [
            ("Auto Detect Screen Locker", ""),
            ("Hyprlock", "hyprlock"),
            ("Swaylock", "swaylock"),
            ("GTKLock", "gtklock"),
            ("Waylock", "waylock"),
            ("Systemd Lock Session", "loginctl lock-session"),
        ]
        cur_lock = str(mcfg.get("lock_cmd", "")).strip()
        lk_labels: list[str] = ["Auto Detect Screen Locker"]
        lk_cmds: list[str] = [""]
        for lname, lcmd in lock_candidates[1:]:
            bin_name = lcmd.split()[0]
            if shutil.which(bin_name) or cur_lock == lcmd:
                lk_labels.append(f"{lname} ({bin_name})")
                lk_cmds.append(lcmd)
        lk_labels.append("Custom Command")
        lk_cmds.append("__custom__")

        combo_lock = Adw.ComboRow(title="Lock Screen Tool")
        combo_lock.set_subtitle("Auto detects installed screen lockers on your system")
        combo_lock.set_model(Gtk.StringList.new(lk_labels))
        if cur_lock in lk_cmds:
            combo_lock.set_selected(lk_cmds.index(cur_lock))
        else:
            combo_lock.set_selected(len(lk_cmds) - 1)

        e_lock = Adw.EntryRow(title="Custom Lock Command")
        e_lock.set_text(cur_lock)
        e_lock.set_visible(lk_cmds[combo_lock.get_selected()] == "__custom__")
        combo_lock.connect("notify::selected", lambda cr, _s: e_lock.set_visible(lk_cmds[cr.get_selected()] == "__custom__"))

        icon_picker = build_icon_picker_row("Button Icon", str(mcfg.get("icon", "system-shutdown-symbolic")), WIDGET_ICON_CHOICES)
        grp.add(combo_lock)
        grp.add(e_lock)
        grp.add(icon_picker)

        def save():
            chosen = lk_cmds[combo_lock.get_selected()]
            mcfg["lock_cmd"] = e_lock.get_text().strip() if chosen == "__custom__" else chosen
            mcfg["icon"] = icon_picker.get_icon_name_value() or "system-shutdown-symbolic"
            app.save_and_reload("Updated Power Menu")
            dlg.close()

    elif mtype == "spacer":
        spin_w = Adw.SpinRow.new_with_range(4, 200, 4)
        spin_w.set_title("Spacer Size (px)")
        spin_w.set_value(int(mcfg.get("width", 12)))
        sw_exp = Adw.SwitchRow(title="Expand to Fill Space")
        sw_exp.set_active(bool(mcfg.get("expand", False)))

        def _sync_spacer_conflicts(*_a):
            set_row_conflict(
                spin_w,
                "",
                "ignored when Expand to Fill Space is on" if sw_exp.get_active() else None,
            )

        sw_exp.connect("notify::active", _sync_spacer_conflicts)
        _sync_spacer_conflicts()
        grp.add(spin_w)
        grp.add(sw_exp)

        def save():
            mcfg["width"] = int(spin_w.get_value())
            mcfg["expand"] = sw_exp.get_active()
            app.save_and_reload("Updated Spacer")
            dlg.close()
    else:
        lbl = Gtk.Label(label="Edit custom widget settings in Custom Widgets.")
        lbl.add_css_class("dim-label")
        box.append(lbl)

        def save():
            dlg.close()

    box.append(grp)
    btn_save = Gtk.Button(label="Save & Apply" if on_saved is None else "Apply Options")
    btn_save.add_css_class("apply-btn")
    btn_save.set_halign(Gtk.Align.CENTER)

    def _do_save_wrapper(_b):
        if on_saved is not None:
            orig_sr = app.save_and_reload
            app.save_and_reload = lambda *_a, **_kw: on_saved()
            try:
                save()
            finally:
                app.save_and_reload = orig_sr
        else:
            save()

    btn_save.connect("clicked", _do_save_wrapper)
    box.append(btn_save)

    sc = Gtk.ScrolledWindow()
    sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    sc.set_propagate_natural_height(True)
    sc.set_max_content_height(600)
    sc.set_child(box)
    toolbar.set_content(sc)
    dlg.set_child(toolbar)
    dlg.present(app.win)


def _open_add_module_dialog(app, bar: dict, zkey: str, ztitle: str, on_added) -> None:
    """Searchable modal dialog to add built in or custom modules to a specific bar zone."""
    dlg = Adw.Dialog()
    dlg.set_title(f"Add Module to {ztitle}")
    dlg.set_content_width(540)
    dlg.set_content_height(600)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_margin_top(10)
    outer.set_margin_bottom(14)
    outer.set_margin_start(14)
    outer.set_margin_end(14)

    search = Gtk.SearchEntry()
    search.set_placeholder_text("Search modules (e.g. clock, audio, tray, taskbar)…")
    search.set_hexpand(True)
    outer.append(search)

    sc = Gtk.ScrolledWindow()
    sc.set_vexpand(True)
    lb = Gtk.ListBox()
    lb.set_selection_mode(Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    sc.set_child(lb)
    outer.append(sc)

    def _add(mtype: str, label: str):
        defaults = copy.deepcopy(MODULE_CATALOG[mtype]["defaults"]) if mtype in MODULE_CATALOG else {}
        bar.setdefault(zkey, []).append({
            "id": f"{mtype}-{uuid.uuid4().hex[:6]}",
            "type": mtype,
            "config": defaults,
        })
        app.save_and_reload(f"Added {label} to {ztitle}")
        on_added()
        dlg.close()

    rows: list[tuple[str, Adw.ActionRow]] = []
    for mtype, meta in MODULE_CATALOG.items():
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(meta["name"])
        row.set_subtitle(meta["description"])
        set_row_icon(row, meta["icon"])

        suf = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        suf.set_valign(Gtk.Align.CENTER)
        dep_warn = wm.get_missing_module_dep(mtype)
        if dep_warn:
            wchip = Gtk.Label(label=dep_warn)
            wchip.add_css_class("dep-warn-chip")
            wchip.set_tooltip_text(f"Install the required backend for full {meta['name']} support")
            suf.append(wchip)

        b_add = Gtk.Button(label="Add")
        b_add.add_css_class("filter-pill")
        b_add.connect("clicked", lambda _b, mt=mtype, nm=meta["name"]: _add(mt, nm))
        suf.append(b_add)
        row.add_suffix(suf)
        lb.append(row)
        rows.append((f"{meta['name'].lower()} {meta['description'].lower()} {mtype.lower()}", row))

    for cw in app.cfg.get("custom_widgets") or []:
        mtype = f"custom:{cw['id']}"
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(f"{cw['name']} (Custom)")
        row.set_subtitle(cw.get("command") or cw.get("on_click") or "Custom widget")
        set_row_icon(row, cw.get("icon") or "utilities-terminal-symbolic")

        b_add = Gtk.Button(label="Add")
        b_add.add_css_class("filter-pill")
        b_add.set_valign(Gtk.Align.CENTER)
        b_add.connect("clicked", lambda _b, mt=mtype, nm=cw["name"]: _add(mt, nm))
        row.add_suffix(b_add)
        lb.append(row)
        rows.append((f"{cw['name'].lower()} custom {str(cw.get('command', '')).lower()}", row))

    empty_row = Adw.ActionRow()
    empty_row.set_title("No matching modules")
    empty_row.set_subtitle("Try a different search term")
    empty_row.set_visible(False)
    lb.append(empty_row)

    def _on_search(entry: Gtk.SearchEntry):
        q = entry.get_text().strip().lower()
        tokens = q.split() if q else []
        any_vis = False
        for hay, r in rows:
            vis = (not tokens) or all(t in hay for t in tokens)
            r.set_visible(vis)
            if vis:
                any_vis = True
        empty_row.set_visible(not any_vis)

    search.connect("search-changed", _on_search)

    toolbar.set_content(outer)
    dlg.set_child(toolbar)
    dlg.present(app.win)
    search.grab_focus()


def _build_modules_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("modules")

    grp_sel = Adw.PreferencesGroup()
    selector = _build_bar_selector_row(app)
    grp_sel.add(selector)
    main_box.append(grp_sel)

    # Compact visual Left | Center | Right preview strip
    preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    preview_box.add_css_class("bar-preview-strip")
    preview_hdr = Gtk.Label(label="Live Bar Layout Preview (click any module to configure)")
    preview_hdr.add_css_class("dim-label")
    preview_hdr.set_halign(Gtk.Align.START)
    preview_box.append(preview_hdr)

    preview_strip = Gtk.CenterBox()
    preview_box.append(preview_strip)
    main_box.append(preview_box)

    zones_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    main_box.append(zones_container)

    zone_defs = [
        ("modules_left", "Left Zone", "format-justify-left-symbolic"),
        ("modules_center", "Center Zone", "format-justify-center-symbolic"),
        ("modules_right", "Right Zone", "format-justify-right-symbolic"),
    ]

    def _describe_entry(entry: dict) -> tuple[str, str, str]:
        mtype = entry.get("type", "")
        if mtype in MODULE_CATALOG:
            meta = MODULE_CATALOG[mtype]
            return meta["name"], meta["description"], meta["icon"]
        if mtype.startswith("custom:"):
            wid = mtype.split(":", 1)[1]
            wdef = config_mod.get_custom_widget_by_id(app.cfg, wid)
            if wdef:
                return wdef["name"], f"Custom widget: {wdef.get('command', '')}", wdef.get("icon", "utilities-terminal-symbolic")
            return f"Custom ({wid})", "Custom widget", "utilities-terminal-symbolic"
        return mtype, "", "application-x-executable-symbolic"

    def refresh_modules_page():
        selector.refresh_bar_list()
        bar = app.get_selected_bar()
        while child := zones_container.get_first_child():
            zones_container.remove(child)
        if bar is None:
            preview_box.set_visible(False)
            empty_st = Adw.StatusPage()
            empty_st.set_icon_name("video-display-symbolic")
            empty_st.set_title("No Bars Configured")
            empty_st.set_description("You currently have no bars. Create one in Bars &amp; Monitors to add modules, or use Wallpaper Widgets solo.")
            empty_st.add_css_class("compact")
            b_go = Gtk.Button(label="Go to Bars & Monitors")
            b_go.add_css_class("suggested-action")
            b_go.add_css_class("pill")
            b_go.set_halign(Gtk.Align.CENTER)
            b_go.connect("clicked", lambda _b: getattr(app, "select_page", lambda _p: None)("bars"))
            empty_st.set_child(b_go)
            zones_container.append(empty_st)
            return
        preview_box.set_visible(True)

        # Rebuild compact visual preview strip
        p_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        p_center = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        p_right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for zk, target_box in (("modules_left", p_left), ("modules_center", p_center), ("modules_right", p_right)):
            for entry in bar.get(zk) or []:
                name, _desc, icon = _describe_entry(entry)
                pb = Gtk.Button()
                pb.add_css_class("flat")
                pb.add_css_class("bar-preview-pill")
                pb.set_tooltip_text(f"Configure {name}")
                pin = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                ic = Gtk.Image.new_from_icon_name(icon)
                ic.set_pixel_size(14)
                pin.append(ic)
                short_name = name.split()[0] if len(name) > 12 else name
                pin.append(Gtk.Label(label=short_name))
                pb.set_child(pin)
                pb.connect("clicked", lambda _b, e=entry: _open_module_config_dialog(app, e))
                target_box.append(pb)
        preview_strip.set_start_widget(p_left)
        preview_strip.set_center_widget(p_center)
        preview_strip.set_end_widget(p_right)

        for zkey, ztitle, zicon in zone_defs:
            hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hdr_row.set_margin_top(20)
            hdr_row.set_margin_bottom(10)
            z_hdr = _build_section_header(ztitle, zicon)
            z_hdr.set_margin_top(0)
            z_hdr.set_margin_bottom(0)
            z_hdr.set_valign(Gtk.Align.CENTER)
            hdr_row.append(z_hdr)
            hsp = Gtk.Box()
            hsp.set_hexpand(True)
            hdr_row.append(hsp)

            btn_add_zone = Gtk.Button(label="+ Add Module")
            btn_add_zone.add_css_class("filter-pill")
            btn_add_zone.set_valign(Gtk.Align.CENTER)
            btn_add_zone.connect(
                "clicked",
                lambda _b, zk=zkey, zt=ztitle: _open_add_module_dialog(app, bar, zk, zt, refresh_modules_page),
            )
            hdr_row.append(btn_add_zone)
            zones_container.append(hdr_row)

            items = bar.setdefault(zkey, [])

            lb = Gtk.ListBox()
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")

            if not items:
                empty_row = Adw.ActionRow()
                empty_row.set_title("No modules in this zone")
                empty_row.set_subtitle("Click + Add Module above to add one")
                lb.append(empty_row)
            else:
                for idx, entry in enumerate(items):
                    name, desc, icon = _describe_entry(entry)
                    row = Adw.ActionRow()
                    row.set_use_markup(False)
                    row.set_title(name)
                    row.set_subtitle(desc)
                    set_row_icon(row, icon)

                    ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                    ctrl_box.set_valign(Gtk.Align.CENTER)

                    dep_warn = wm.get_missing_module_dep(entry.get("type", ""))
                    if dep_warn:
                        wchip = Gtk.Label(label=dep_warn)
                        wchip.add_css_class("dep-warn-chip")
                        ctrl_box.append(wchip)

                    b_up = Gtk.Button(icon_name="go-up-symbolic")
                    b_up.add_css_class("flat")
                    b_up.set_sensitive(idx > 0)
                    b_up.set_tooltip_text("Move up")

                    b_down = Gtk.Button(icon_name="go-down-symbolic")
                    b_down.add_css_class("flat")
                    b_down.set_sensitive(idx < len(items) - 1)
                    b_down.set_tooltip_text("Move down")

                    zone_order = ["modules_left", "modules_center", "modules_right"]
                    next_zone = zone_order[(zone_order.index(zkey) + 1) % len(zone_order)]
                    next_zone_lbl = {"modules_left": "Left", "modules_center": "Center", "modules_right": "Right"}[next_zone]
                    b_move_zone = Gtk.Button(icon_name="go-next-symbolic")
                    b_move_zone.add_css_class("flat")
                    b_move_zone.set_tooltip_text(f"Move to {next_zone_lbl} zone")

                    b_cfg = Gtk.Button(icon_name="preferences-system-symbolic")
                    b_cfg.add_css_class("flat")
                    b_cfg.set_tooltip_text("Configure module")

                    b_rm = Gtk.Button(icon_name="user-trash-symbolic")
                    b_rm.add_css_class("flat")
                    b_rm.set_tooltip_text("Remove module")

                    def move_item(_b, zk=zkey, i=idx, delta=-1):
                        lst = bar.get(zk) or []
                        j = i + delta
                        if 0 <= i < len(lst) and 0 <= j < len(lst):
                            lst[i], lst[j] = lst[j], lst[i]
                            app.save_and_reload()
                            refresh_modules_page()

                    def transfer_zone(_b, src=zkey, dst=next_zone, dst_lbl=next_zone_lbl, i=idx):
                        lst = bar.get(src) or []
                        if 0 <= i < len(lst):
                            item = lst.pop(i)
                            bar.setdefault(dst, []).append(item)
                            app.save_and_reload(f"Moved module to {dst_lbl} zone")
                            refresh_modules_page()

                    def remove_item(_b, zk=zkey, i=idx, mname=name, bid=bar.get("id")):
                        lst = bar.get(zk) or []
                        if 0 <= i < len(lst):
                            removed = copy.deepcopy(lst.pop(i))
                            app.save_and_reload()
                            refresh_modules_page()

                            def _undo():
                                target_bar = next(
                                    (b for b in (app.cfg.get("bars") or []) if b.get("id") == bid),
                                    None,
                                )
                                if target_bar is None:
                                    return
                                cur_lst = target_bar.setdefault(zk, [])
                                cur_lst.insert(min(i, len(cur_lst)), removed)
                                app.save_and_reload(f"Restored {mname}")
                                refresh_modules_page()

                            app._show_undo_toast(f"Removed {mname}", _undo)

                    b_up.connect("clicked", move_item, zkey, idx, -1)
                    b_down.connect("clicked", move_item, zkey, idx, 1)
                    b_move_zone.connect("clicked", transfer_zone, zkey, next_zone, next_zone_lbl, idx)
                    b_cfg.connect("clicked", lambda _b, e=entry: _open_module_config_dialog(app, e))
                    b_rm.connect("clicked", remove_item, zkey, idx, name)

                    ctrl_box.append(b_up)
                    ctrl_box.append(b_down)
                    ctrl_box.append(b_move_zone)
                    ctrl_box.append(b_cfg)
                    ctrl_box.append(b_rm)
                    row.add_suffix(ctrl_box)
                    lb.append(row)

            zones_container.append(lb)

    app.refresh_modules_page = refresh_modules_page
    refresh_modules_page()
    return scrolled


# ── Style & Presets Page ───────────────────────────────────────────────────────


def _build_style_geometry_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("style_geometry")

    grp_sel = Adw.PreferencesGroup()
    selector = _build_bar_selector_row(app)
    grp_sel.add(selector)

    sw_global_geo = Adw.SwitchRow()
    sw_global_geo.set_title("Apply Changes to All Bars (Global)")
    sw_global_geo.set_subtitle("Edit size, margins, radius, and menus across every bar at once")
    set_row_icon(sw_global_geo, "view-refresh-symbolic")
    sw_global_geo.set_active(bool(getattr(app, "_global_bar_style", False)))

    def _on_global_geo_toggled(sr, _s):
        if app._syncing_ui:
            return
        app._global_bar_style = sr.get_active()
        if hasattr(app, "refresh_style_colors_page"):
            app.refresh_style_colors_page()

    sw_global_geo.connect("notify::active", _on_global_geo_toggled)
    grp_sel.add(sw_global_geo)
    main_box.append(grp_sel)

    # Dimensions & Margins
    main_box.append(_build_section_header("Size & Margins", "view-fullscreen-symbolic"))
    grp_dim = Adw.PreferencesGroup()

    def make_spin(grp: Adw.PreferencesGroup, title: str, subtitle: str, lo: int, hi: int, step: int, key: str) -> Adw.SpinRow:
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(title)
        row.set_subtitle(subtitle)

        def on_val(sr, _s):
            if app._syncing_ui:
                return
            targets = _get_style_target_bars(app)
            if not targets:
                return
            v = int(sr.get_value())
            for b in targets:
                b[key] = v
            app.save_and_reload(debounced=True)

        row.connect("notify::value", on_val)
        grp.add(row)
        return row

    sp_height = make_spin(grp_dim, "Bar Height / Thickness (px)", "Height for horizontal bars or width for vertical bars", 22, 80, 2, "height")
    sp_mtop = make_spin(grp_dim, "Top Margin (px)", "Outer gap from the top edge", 0, 48, 2, "margin_top")
    sp_mbot = make_spin(grp_dim, "Bottom Margin (px)", "Outer gap from the bottom edge", 0, 48, 2, "margin_bottom")
    sp_mleft = make_spin(grp_dim, "Left Margin (px)", "Outer gap from the left edge", 0, 64, 2, "margin_left")
    sp_mright = make_spin(grp_dim, "Right Margin (px)", "Outer gap from the right edge", 0, 64, 2, "margin_right")
    main_box.append(grp_dim)

    # Shape & Effects
    main_box.append(_build_section_header("Shape, Spacing & Effects", "view-paged-symbolic"))
    grp_shape = Adw.PreferencesGroup()

    sp_rad = make_spin(grp_shape, "Bar Corner Radius (px)", "Roundness of the bar shell", 0, 32, 1, "border_radius")
    sp_mrad = make_spin(grp_shape, "Module Corner Radius (px)", "Roundness of individual module pills", 0, 24, 1, "module_radius")
    sp_space = make_spin(grp_shape, "Module Spacing (px)", "Gap between modules inside each zone", 0, 24, 1, "module_spacing")
    sp_pad = make_spin(grp_shape, "Horizontal Padding (px)", "Inner padding at the start and end of the bar", 0, 32, 2, "padding_x")

    sw_island = Adw.SwitchRow()
    sw_island.set_title("Floating Islands Mode")
    sw_island.set_subtitle("Make the outer bar transparent so each module floats in its own pill")
    grp_shape.add(sw_island)

    sw_shadow = Adw.SwitchRow()
    sw_shadow.set_title("Drop Shadow")
    sw_shadow.set_subtitle("Soft elevation shadow under floating bars and islands")

    def _on_shadow_toggled(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = sr.get_active()
        for b in targets:
            b["shadow"] = v
        app.save_and_reload()

    sw_shadow.connect("notify::active", _on_shadow_toggled)
    grp_shape.add(sw_shadow)

    main_box.append(grp_shape)

    # Popovers & Right Click Menus Sizing
    main_box.append(_build_section_header("Popovers & Right Click Menus", "open-menu-symbolic"))
    grp_menus = Adw.PreferencesGroup()
    sp_mw = make_spin(grp_menus, "Menu Minimum Width (px)", "Width of right click menus and module popovers", 160, 420, 10, "menu_width")
    sp_mpad = make_spin(grp_menus, "Menu Outer Padding (px)", "Inner breathing room inside popovers and right click menus", 6, 28, 2, "menu_padding")
    sp_mrad_pop = make_spin(grp_menus, "Menu Corner Radius (px)", "Roundness of popover and right click menu corners", 0, 32, 2, "menu_radius")
    sp_mfont = make_spin(grp_menus, "Menu Font Size (px)", "Text size for menu items and popover labels", 10, 20, 1, "menu_font_size")
    sp_mipad = make_spin(grp_menus, "Menu Item Padding (px)", "Vertical comfort padding for each clickable menu row", 4, 16, 1, "menu_item_padding")
    main_box.append(grp_menus)

    def _sync_geometry_conflicts(bar: dict):
        island = bool(bar.get("island_mode", False))
        is_vert = str(bar.get("edge", "top")).lower() in ("left", "right")
        css_bar = analyze_custom_css_conflicts(
            app.cfg.get("custom_css", ""),
            bar_id=bar.get("id"),
            island_mode=island,
            is_vertical=is_vert,
        )["bar"]
        rad_lock = (
            "outer bar is transparent in Floating Islands mode"
            if island
            else ("overridden by Custom CSS" if "border_radius" in css_bar else None)
        )
        set_row_conflict(sp_rad, "Roundness of the bar shell", rad_lock)
        set_row_conflict(
            sp_mrad,
            "Roundness of individual module pills",
            "overridden by Custom CSS" if "module_radius" in css_bar else None,
        )
        set_row_conflict(
            sp_pad,
            "Inner padding at the start and end of the bar",
            "overridden by Custom CSS" if "padding_x" in css_bar else None,
        )
        set_row_conflict(
            sw_shadow,
            "Soft elevation shadow under floating bars and islands",
            "overridden by Custom CSS" if "shadow" in css_bar else None,
        )
        set_row_conflict(
            sp_mw,
            "Width of right click menus and module popovers",
            "overridden by Custom CSS" if "menu_width" in css_bar else None,
        )
        set_row_conflict(
            sp_mpad,
            "Inner breathing room inside popovers and right click menus",
            "overridden by Custom CSS" if "menu_padding" in css_bar else None,
        )
        set_row_conflict(
            sp_mrad_pop,
            "Roundness of popover and right click menu corners",
            "overridden by Custom CSS" if "menu_radius" in css_bar else None,
        )
        set_row_conflict(
            sp_mfont,
            "Text size for menu items and popover labels",
            "overridden by Custom CSS" if "menu_font_size" in css_bar else None,
        )
        set_row_conflict(
            sp_mipad,
            "Vertical comfort padding for each clickable menu row",
            "overridden by Custom CSS" if "menu_item_padding" in css_bar else None,
        )

    def _on_island_toggled(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = sr.get_active()
        for b in targets:
            b["island_mode"] = v
        bar = app.get_selected_bar()
        if bar is not None:
            _sync_geometry_conflicts(bar)
        getattr(app, "refresh_style_colors_page", lambda: None)()
        app.save_and_reload()

    sw_island.connect("notify::active", _on_island_toggled)

    geo_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    geo_btn_box.set_halign(Gtk.Align.CENTER)
    geo_btn_box.set_margin_top(20)

    btn_sync_all_geo = Gtk.Button(label="Apply This Bar's Style to All Bars")
    btn_sync_all_geo.add_css_class("suggested-action")
    btn_sync_all_geo.add_css_class("pill")

    def on_sync_all_geo(_b):
        bar = app.get_selected_bar()
        if bar is None:
            return
        bars = app.cfg.get("bars") or []
        prev = {
            b.get("id"): {k: copy.deepcopy(b[k]) for k in BAR_STYLE_KEYS if k in b}
            for b in bars if b is not bar
        }
        n = _copy_bar_style_to_all(app, bar)
        if n == 0:
            app._show_toast("Only one bar is configured")
            return
        app._refresh_all_bar_pages()
        app.save_and_reload()

        def _undo():
            for b in app.cfg.get("bars") or []:
                bid = b.get("id")
                if bid in prev:
                    b.update(prev[bid])
            app._refresh_all_bar_pages()
            app.save_and_reload("Restored previous bar styles")

        app._show_undo_toast(f"Copied style from {bar.get('name', 'Bar')} to all bars", _undo)

    btn_sync_all_geo.connect("clicked", on_sync_all_geo)
    geo_btn_box.append(btn_sync_all_geo)

    btn_reset_style = Gtk.Button(label="Reset Selected Bar Style")
    btn_reset_style.add_css_class("filter-pill")

    def on_reset_style(_b):
        bar = app.get_selected_bar()
        if bar is None:
            return
        bid = bar.get("id")
        prev_vals = {k: copy.deepcopy(bar.get(k)) for k in BAR_STYLE_KEYS if k in bar}
        fresh = make_default_bar(bar["id"], bar["name"])
        for k in BAR_STYLE_KEYS:
            bar[k] = fresh[k]
        app._refresh_all_bar_pages()
        app.save_and_reload()

        def _undo_reset():
            target_bar = next((b for b in (app.cfg.get("bars") or []) if b.get("id") == bid), None)
            if target_bar is None:
                return
            target_bar.update(prev_vals)
            app._refresh_all_bar_pages()
            app.save_and_reload("Restored previous bar style")

        app._show_undo_toast("Reset selected bar style", _undo_reset)

    btn_reset_style.connect("clicked", on_reset_style)
    geo_btn_box.append(btn_reset_style)
    main_box.append(geo_btn_box)

    def refresh_style_geometry_page():
        selector.refresh_bar_list()
        bar = app.get_selected_bar()
        has_bar = bar is not None
        bars_count = len(app.cfg.get("bars") or [])
        if bars_count <= 1 and getattr(app, "_global_bar_style", False):
            app._global_bar_style = False
        with app.syncing_ui():
            sw_global_geo.set_active(bool(getattr(app, "_global_bar_style", False)))
        sw_global_geo.set_sensitive(bars_count > 1)
        grp_dim.set_sensitive(has_bar)
        grp_shape.set_sensitive(has_bar)
        grp_menus.set_sensitive(has_bar)
        btn_sync_all_geo.set_sensitive(bars_count > 1)
        btn_reset_style.set_sensitive(has_bar)
        if not has_bar:
            return
        with app.syncing_ui():
            sp_height.set_value(int(bar.get("height", 36)))
            sp_mtop.set_value(int(bar.get("margin_top", 8)))
            sp_mbot.set_value(int(bar.get("margin_bottom", 0)))
            sp_mleft.set_value(int(bar.get("margin_left", 12)))
            sp_mright.set_value(int(bar.get("margin_right", 12)))
            sp_rad.set_value(int(bar.get("border_radius", 14)))
            sp_mrad.set_value(int(bar.get("module_radius", 10)))
            sp_space.set_value(int(bar.get("module_spacing", 6)))
            sp_pad.set_value(int(bar.get("padding_x", 12)))
            sw_island.set_active(bool(bar.get("island_mode", False)))
            sw_shadow.set_active(bool(bar.get("shadow", True)))
            sp_mw.set_value(int(bar.get("menu_width", 220)))
            sp_mpad.set_value(int(bar.get("menu_padding", 14)))
            sp_mrad_pop.set_value(int(bar.get("menu_radius", 16)))
            sp_mfont.set_value(int(bar.get("menu_font_size", 13)))
            sp_mipad.set_value(int(bar.get("menu_item_padding", 8)))
        _sync_geometry_conflicts(bar)

    app.refresh_style_geometry_page = refresh_style_geometry_page
    refresh_style_geometry_page()
    return scrolled


def _build_style_colors_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("style_colors")

    grp_sel = Adw.PreferencesGroup()
    selector = _build_bar_selector_row(app)
    grp_sel.add(selector)

    sw_global_col = Adw.SwitchRow()
    sw_global_col.set_title("Apply Changes to All Bars (Global)")
    sw_global_col.set_subtitle("Edit color schemes, opacity, borders, and fonts across every bar at once")
    set_row_icon(sw_global_col, "view-refresh-symbolic")
    sw_global_col.set_active(bool(getattr(app, "_global_bar_style", False)))

    def _on_global_col_toggled(sr, _s):
        if app._syncing_ui:
            return
        app._global_bar_style = sr.get_active()
        if hasattr(app, "refresh_style_geometry_page"):
            app.refresh_style_geometry_page()

    sw_global_col.connect("notify::active", _on_global_col_toggled)
    grp_sel.add(sw_global_col)
    main_box.append(grp_sel)

    # One Click Bar Color Schemes
    main_box.append(_build_section_header("Color Schemes", "preferences-desktop-appearance-symbolic"))
    scheme_cards: list[Gtk.Widget] = []
    scheme_card_meta: list[tuple[Gtk.Button, Gtk.Label, str]] = []
    for skey, sinfo in BAR_COLOR_SCHEMES.items():
        sbtn = Gtk.Button()
        sbtn.add_css_class("preset-card-btn")
        sbtn.set_hexpand(True)

        sbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        shdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        slbl = Gtk.Label(label=sinfo["label"])
        slbl.add_css_class("heading")
        slbl.set_halign(Gtk.Align.START)
        slbl.set_hexpand(True)
        shdr.append(slbl)

        s_vals = sinfo["values"]
        swatches = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        swatches.set_valign(Gtk.Align.CENTER)
        for col_hex in (s_vals["bg_color"], s_vals["fg_color"], s_vals["custom_accent"]):
            dot = Gtk.DrawingArea()
            dot.set_content_width(14)
            dot.set_content_height(14)
            dot.set_valign(Gtk.Align.CENTER)
            rgba = _hex_to_rgba_obj(col_hex)

            def _draw_swatch(_a, cr, w, h, c=rgba):
                r = min(w, h) / 2.0 - 0.75
                cr.arc(w / 2.0, h / 2.0, max(1.0, r), 0.0, 2.0 * math.pi)
                cr.set_source_rgba(c.red, c.green, c.blue, 1.0)
                cr.fill_preserve()
                cr.set_source_rgba(0.5, 0.5, 0.5, 0.42)
                cr.set_line_width(1.0)
                cr.stroke()

            dot.set_draw_func(_draw_swatch)
            swatches.append(dot)
        shdr.append(swatches)
        sbox.append(shdr)

        sdesc = Gtk.Label(label=sinfo["description"])
        sdesc.add_css_class("dim-label")
        sdesc.set_halign(Gtk.Align.START)
        sdesc.set_xalign(0.0)
        sdesc.set_wrap(True)
        sbox.append(sdesc)
        sbtn.set_child(sbox)

        def _apply_scheme(_b, k=skey, nm=sinfo["label"]):
            targets = _get_style_target_bars(app)
            if not targets:
                return
            prev = {
                b.get("id"): {ck: copy.deepcopy(b[ck]) for ck in BAR_COLOR_FONT_KEYS if ck in b}
                for b in targets
            }
            applied = False
            for b in targets:
                if config_mod.apply_color_scheme_to_bar(b, k):
                    applied = True
            if applied:
                refresh_style_colors_page()
                scope_txt = " to all bars" if getattr(app, "_global_bar_style", False) and len(targets) > 1 else ""
                app.save_and_reload()

                def _undo():
                    for b in app.cfg.get("bars") or []:
                        bid = b.get("id")
                        if bid in prev:
                            b.update(prev[bid])
                    refresh_style_colors_page()
                    app.save_and_reload(f"Undid {nm} color scheme")

                app._show_undo_toast(f"Applied {nm} colors{scope_txt}", _undo)

        sbtn.connect("clicked", _apply_scheme)
        scheme_cards.append(sbtn)
        scheme_card_meta.append((sbtn, sdesc, sinfo["description"]))

    main_box.append(_make_card_grid(scheme_cards))

    # Opacity & Colors
    main_box.append(_build_section_header("Colors & Opacity", "applications-graphics-symbolic"))
    grp_col = Adw.PreferencesGroup()

    color_conflict_sync = {"fn": lambda _bar: None}

    def make_opacity_row(title: str, subtitle: str, key: str) -> tuple[Adw.ActionRow, Gtk.Scale, Gtk.Label]:
        row = Adw.ActionRow()
        row.set_title(title)
        row.set_subtitle(subtitle)
        sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
        sc.set_size_request(180, -1)
        sc.set_valign(Gtk.Align.CENTER)
        prevent_scroll_hijack(sc)
        lbl = Gtk.Label(label="90%")
        lbl.add_css_class("info-chip")
        lbl.set_valign(Gtk.Align.CENTER)

        def on_ch(scale):
            val = scale.get_value()
            lbl.set_text(f"{int(round(val * 100))}%")
            if app._syncing_ui:
                return
            targets = _get_style_target_bars(app)
            if not targets:
                return
            rv = round(val, 2)
            for b in targets:
                b[key] = rv
            bar = app.get_selected_bar()
            if bar is not None and key in ("opacity", "module_opacity", "border_opacity"):
                color_conflict_sync["fn"](bar)
            app.save_and_reload(debounced=True)

        sc.connect("value-changed", on_ch)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.append(sc)
        box.append(lbl)
        row.add_suffix(box)
        grp_col.add(row)
        return row, sc, lbl

    row_op, scale_op, lbl_op = make_opacity_row("Background Opacity", "Transparency of the bar background", "opacity")
    row_mod_op, scale_mod_op, lbl_mod_op = make_opacity_row("Module Pill Opacity", "Subtle background fill behind modules inside the bar", "module_opacity")
    row_brd_op, scale_brd_op, lbl_brd_op = make_opacity_row("Border Opacity", "Visibility of the bar and island border", "border_opacity")

    color_dialog = Gtk.ColorDialog()

    def make_color_row(title: str, subtitle: str, key: str) -> tuple[Adw.ActionRow, Gtk.ColorDialogButton]:
        row = Adw.ActionRow()
        row.set_title(title)
        row.set_subtitle(subtitle)
        btn = Gtk.ColorDialogButton.new(color_dialog)
        btn.set_valign(Gtk.Align.CENTER)

        def on_color(cb, _s):
            if app._syncing_ui:
                return
            targets = _get_style_target_bars(app)
            if not targets:
                return
            hx = _rgba_obj_to_hex(cb.get_rgba())
            for b in targets:
                b[key] = hx
            app.save_and_reload(debounced=True)

        btn.connect("notify::rgba", on_color)
        row.add_suffix(btn)
        grp_col.add(row)
        return row, btn

    row_bg, cb_bg = make_color_row("Background Color", "Base fill color of the bar", "bg_color")
    row_fg, cb_fg = make_color_row("Foreground Text Color", "Primary label and icon color", "fg_color")
    row_mod_bg, cb_mod_bg = make_color_row("Module Pill Color", "Tint used for module pills when pill opacity is above 0%", "module_bg_color")
    row_border, cb_border = make_color_row("Border Color", "Subtle outline around the bar or islands", "border_color")

    sp_bw = Adw.SpinRow.new_with_range(0, 4, 1)
    sp_bw.set_title("Border Width (px)")

    def _on_bw_changed(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = int(sr.get_value())
        for b in targets:
            b["border_width"] = v
        bar = app.get_selected_bar()
        if bar is not None:
            color_conflict_sync["fn"](bar)
        app.save_and_reload(debounced=True)

    sp_bw.connect("notify::value", _on_bw_changed)
    grp_col.add(sp_bw)

    sw_sync = Adw.SwitchRow()
    sw_sync.set_title("Sync Accent With App Theme")
    sw_sync.set_subtitle("Use the active accent color for active workspaces and highlights")

    def _on_sync_accent_changed(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = sr.get_active()
        for b in targets:
            b["sync_accent"] = v
        bar = app.get_selected_bar()
        if bar is not None:
            color_conflict_sync["fn"](bar)
        app.save_and_reload()

    sw_sync.connect("notify::active", _on_sync_accent_changed)
    grp_col.add(sw_sync)

    row_accent, cb_accent = make_color_row("Custom Accent Color", "Used when accent sync is turned off", "custom_accent")
    main_box.append(grp_col)

    # Typography & Icons
    main_box.append(_build_section_header("Typography & Icons", "preferences-desktop-font-symbolic"))
    grp_typo = Adw.PreferencesGroup()

    row_font = Adw.ActionRow()
    row_font.set_title("Font Family")
    row_font.set_subtitle("Pick any installed font or use the system default")
    set_row_icon(row_font, "preferences-desktop-font-symbolic")

    font_ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    font_ctrl_box.set_valign(Gtk.Align.CENTER)

    font_dlg = Gtk.FontDialog()
    btn_font = Gtk.FontDialogButton.new(font_dlg)
    btn_font.set_level(Gtk.FontLevel.FAMILY)
    btn_font.set_use_font(False)
    btn_font.set_valign(Gtk.Align.CENTER)

    btn_font_reset = Gtk.Button(label="System Default")
    btn_font_reset.add_css_class("filter-pill")
    btn_font_reset.set_valign(Gtk.Align.CENTER)

    def _on_font_picked(fb, _pspec):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        desc = fb.get_font_desc()
        fam = (desc.get_family() or "").strip() if desc else ""
        for b in targets:
            b["font_family"] = fam
        bar = app.get_selected_bar()
        if bar is not None:
            color_conflict_sync["fn"](bar)
        app.save_and_reload()

    def _on_font_reset(_b):
        targets = _get_style_target_bars(app)
        if not targets:
            return
        for b in targets:
            b["font_family"] = ""
        with app.syncing_ui():
            btn_font.set_font_desc(Pango.FontDescription.from_string("Sans"))
        bar = app.get_selected_bar()
        if bar is not None:
            color_conflict_sync["fn"](bar)
        app.save_and_reload("Reset bar font to system default")

    btn_font.connect("notify::font-desc", _on_font_picked)
    btn_font_reset.connect("clicked", _on_font_reset)
    font_ctrl_box.append(btn_font)
    font_ctrl_box.append(btn_font_reset)
    row_font.add_suffix(font_ctrl_box)
    grp_typo.add(row_font)

    weight_vals = [400, 500, 600, 700, 800]
    weight_lbls = ["Regular (400)", "Medium (500)", "SemiBold (600)", "Bold (700)", "ExtraBold (800)"]
    combo_weight = Adw.ComboRow()
    combo_weight.set_title("Font Weight")
    combo_weight.set_model(Gtk.StringList.new(weight_lbls))

    def _on_weight(cr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        idx = cr.get_selected()
        if 0 <= idx < len(weight_vals):
            for b in targets:
                b["font_weight"] = weight_vals[idx]
            app.save_and_reload()

    combo_weight.connect("notify::selected", _on_weight)
    grp_typo.add(combo_weight)

    sp_fsize = Adw.SpinRow.new_with_range(9, 24, 1)
    sp_fsize.set_title("Font Size (px)")

    def _on_fsize(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = int(sr.get_value())
        for b in targets:
            b["font_size"] = v
        app.save_and_reload(debounced=True)

    sp_fsize.connect("notify::value", _on_fsize)
    grp_typo.add(sp_fsize)

    sp_isize = Adw.SpinRow.new_with_range(12, 32, 1)
    sp_isize.set_title("Icon Size (px)")

    def _on_isize(sr, _s):
        if app._syncing_ui:
            return
        targets = _get_style_target_bars(app)
        if not targets:
            return
        v = int(sr.get_value())
        for b in targets:
            b["icon_size"] = v
        app.save_and_reload(debounced=True)

    sp_isize.connect("notify::value", _on_isize)
    grp_typo.add(sp_isize)

    main_box.append(grp_typo)

    btn_sync_all_col = Gtk.Button(label="Apply This Bar's Colors & Fonts to All Bars")
    btn_sync_all_col.add_css_class("suggested-action")
    btn_sync_all_col.add_css_class("pill")
    btn_sync_all_col.set_halign(Gtk.Align.CENTER)
    btn_sync_all_col.set_margin_top(20)

    def _on_sync_all_col(_b):
        bar = app.get_selected_bar()
        if bar is None:
            return
        bars = app.cfg.get("bars") or []
        prev = {
            b.get("id"): {k: copy.deepcopy(b[k]) for k in BAR_COLOR_FONT_KEYS if k in b}
            for b in bars if b is not bar
        }
        n = _copy_bar_style_to_all(app, bar, keys=BAR_COLOR_FONT_KEYS)
        if n == 0:
            app._show_toast("Only one bar is configured")
            return
        app._refresh_all_bar_pages()
        app.save_and_reload()

        def _undo():
            for b in app.cfg.get("bars") or []:
                bid = b.get("id")
                if bid in prev:
                    b.update(prev[bid])
            app._refresh_all_bar_pages()
            app.save_and_reload("Restored previous bar colors & fonts")

        app._show_undo_toast(f"Copied colors & fonts from {bar.get('name', 'Bar')} to all bars", _undo)

    btn_sync_all_col.connect("clicked", _on_sync_all_col)
    main_box.append(btn_sync_all_col)

    def _sync_color_conflicts(bar: dict):
        island = bool(bar.get("island_mode", False))
        css_bar = analyze_custom_css_conflicts(
            app.cfg.get("custom_css", ""),
            bar_id=bar.get("id"),
            island_mode=island,
        )["bar"]
        bg_op = float(bar.get("opacity", 0.90))
        mod_op = float(bar.get("module_opacity", 0.06))
        bw = int(bar.get("border_width", 1))
        brd_op = float(bar.get("border_opacity", 0.14))
        sync_acc = bool(bar.get("sync_accent", True))

        scheme_lock = "overridden by Custom CSS" if "color_schemes" in css_bar else None
        for sbtn, sdesc, base_desc in scheme_card_meta:
            set_card_conflict(sbtn, sdesc, base_desc, scheme_lock)

        set_row_conflict(
            row_op,
            "Transparency of the bar background",
            "overridden by Custom CSS" if "opacity" in css_bar else None,
        )
        set_row_conflict(
            row_mod_op,
            "Subtle background fill behind modules inside the bar",
            "islands use Background Color and Opacity"
            if island
            else ("overridden by Custom CSS" if "module_opacity" in css_bar else None),
        )
        set_row_conflict(
            row_brd_op,
            "Visibility of the bar and island border",
            "overridden by Custom CSS"
            if "border_opacity" in css_bar
            else ("Border Width is 0px" if bw == 0 else None),
        )
        bg_lock = (
            "overridden by Custom CSS"
            if "bg_color" in css_bar
            else ("Background Opacity is 0%" if bg_op <= 0.0 else None)
        )
        set_row_conflict(
            row_bg,
            "Base fill color of the bar",
            bg_lock,
        )
        set_row_conflict(
            row_fg,
            "Primary label and icon color",
            "overridden by Custom CSS" if "fg_color" in css_bar else None,
        )
        mod_bg_lock = (
            "islands use Background Color and Opacity"
            if island
            else (
                "overridden by Custom CSS"
                if "module_bg_color" in css_bar
                else ("Module Pill Opacity is 0%" if mod_op <= 0.0 else None)
            )
        )
        set_row_conflict(
            row_mod_bg,
            "Tint used for module pills when pill opacity is above 0%",
            mod_bg_lock,
        )
        brd_col_lock = (
            "overridden by Custom CSS"
            if "border_color" in css_bar
            else (
                "Border Width is 0px"
                if bw == 0
                else ("Border Opacity is 0%" if brd_op <= 0.0 else None)
            )
        )
        set_row_conflict(
            row_border,
            "Subtle outline around the bar or islands",
            brd_col_lock,
        )
        set_row_conflict(
            sp_bw,
            "",
            "overridden by Custom CSS" if "border_width" in css_bar else None,
        )
        set_row_conflict(
            row_accent,
            "Used when accent sync is turned off",
            "Sync Accent With App Theme is enabled" if sync_acc else None,
        )
        new_font = str(bar.get("font_family", "")).strip()
        font_sub = new_font if new_font else "Using system default font"
        set_row_conflict(
            row_font,
            font_sub,
            "overridden by Custom CSS" if "font_family" in css_bar else None,
        )
        btn_font_reset.set_sensitive(bool(new_font))
        set_row_conflict(
            combo_weight,
            "",
            "overridden by Custom CSS" if "font_weight" in css_bar else None,
        )
        set_row_conflict(
            sp_fsize,
            "",
            "overridden by Custom CSS" if "font_size" in css_bar else None,
        )

    color_conflict_sync["fn"] = _sync_color_conflicts

    def refresh_style_colors_page():
        selector.refresh_bar_list()
        bar = app.get_selected_bar()
        has_bar = bar is not None
        bars_count = len(app.cfg.get("bars") or [])
        if bars_count <= 1 and getattr(app, "_global_bar_style", False):
            app._global_bar_style = False
        with app.syncing_ui():
            sw_global_col.set_active(bool(getattr(app, "_global_bar_style", False)))
        sw_global_col.set_sensitive(bars_count > 1)
        grp_col.set_sensitive(has_bar)
        grp_typo.set_sensitive(has_bar)
        btn_sync_all_col.set_sensitive(bars_count > 1)
        for sbtn, _sdesc, _base in scheme_card_meta:
            sbtn.set_sensitive(has_bar)
        if not has_bar:
            return
        with app.syncing_ui():
            scale_op.set_value(float(bar.get("opacity", 0.90)))
            lbl_op.set_text(f"{int(round(float(bar.get('opacity', 0.90)) * 100))}%")
            scale_mod_op.set_value(float(bar.get("module_opacity", 0.06)))
            lbl_mod_op.set_text(f"{int(round(float(bar.get('module_opacity', 0.06)) * 100))}%")
            scale_brd_op.set_value(float(bar.get("border_opacity", 0.14)))
            lbl_brd_op.set_text(f"{int(round(float(bar.get('border_opacity', 0.14)) * 100))}%")
            cb_bg.set_rgba(_hex_to_rgba_obj(bar.get("bg_color", "#1a1b26")))
            cb_fg.set_rgba(_hex_to_rgba_obj(bar.get("fg_color", "#eceff4")))
            cb_mod_bg.set_rgba(_hex_to_rgba_obj(bar.get("module_bg_color", "#ffffff")))
            cb_border.set_rgba(_hex_to_rgba_obj(bar.get("border_color", "#ffffff")))
            sp_bw.set_value(int(bar.get("border_width", 1)))
            sw_sync.set_active(bool(bar.get("sync_accent", True)))
            cb_accent.set_rgba(_hex_to_rgba_obj(bar.get("custom_accent", "#3584e4")))
            new_font = str(bar.get("font_family", "")).strip()
            btn_font.set_font_desc(Pango.FontDescription.from_string(new_font or "Sans"))
            fw = int(bar.get("font_weight", 700))
            w_idx = weight_vals.index(fw) if fw in weight_vals else 3
            if combo_weight.get_selected() != w_idx:
                combo_weight.set_selected(w_idx)
            sp_fsize.set_value(int(bar.get("font_size", 13)))
            sp_isize.set_value(int(bar.get("icon_size", 16)))
        _sync_color_conflicts(bar)

    app.refresh_style_colors_page = refresh_style_colors_page
    refresh_style_colors_page()
    return scrolled


def _slug_css_id(raw: str, fallback: str = "item") -> str:
    cleaned = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(raw or fallback))
    return cleaned or fallback


def _build_custom_css_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("custom_css")

    # 1. Quick Visual CSS Builder (targets real bars, wallpaper widgets, and custom widgets)
    main_box.append(_build_section_header("Quick CSS Builder", "applications-graphics-symbolic"))

    grp_builder = Adw.PreferencesGroup()

    target_state = {"selectors": [], "labels": [], "model_key": None}

    combo_target = Adw.ComboRow()
    combo_target.set_use_markup(False)
    combo_target.set_title("Target Bar or Widget")
    combo_target.set_subtitle("Pick any of your real bars, wallpaper widgets, or modules to style")
    set_row_icon(combo_target, "find-location-symbolic")
    grp_builder.add(combo_target)

    row_color_gen = Adw.ActionRow()
    row_color_gen.set_title("Quick Color Snippets")
    row_color_gen.set_subtitle("Pick a color and insert valid GTK4 CSS for the target above")
    set_row_icon(row_color_gen, "preferences-desktop-appearance-symbolic")

    col_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    col_box.set_valign(Gtk.Align.CENTER)
    css_color_dlg = Gtk.ColorDialog()
    cb_css_col = Gtk.ColorDialogButton.new(css_color_dlg)
    cb_css_col.set_rgba(_hex_to_rgba_obj("#3584e4"))
    cb_css_col.set_valign(Gtk.Align.CENTER)
    col_box.append(cb_css_col)

    btn_bg_snip = Gtk.Button(label="+ Background")
    btn_bg_snip.add_css_class("filter-pill")
    btn_brd_snip = Gtk.Button(label="+ Border")
    btn_brd_snip.add_css_class("filter-pill")
    btn_txt_snip = Gtk.Button(label="+ Text Color")
    btn_txt_snip.add_css_class("filter-pill")
    col_box.append(btn_bg_snip)
    col_box.append(btn_brd_snip)
    col_box.append(btn_txt_snip)
    row_color_gen.add_suffix(col_box)
    grp_builder.add(row_color_gen)

    row_fx = Adw.ActionRow()
    row_fx.set_title("Quick Style Snippets")
    row_fx.set_subtitle("One click CSS effects appended cleanly for your selected target")
    fx_flow = Gtk.FlowBox()
    fx_flow.set_selection_mode(Gtk.SelectionMode.NONE)
    fx_flow.set_homogeneous(False)
    fx_flow.set_max_children_per_line(4)
    fx_flow.set_column_spacing(6)
    fx_flow.set_row_spacing(6)
    fx_flow.set_valign(Gtk.Align.CENTER)
    row_fx.add_suffix(fx_flow)
    grp_builder.add(row_fx)
    main_box.append(grp_builder)

    # 2. Live Reference of User's Real Bars, Wallpaper Widgets, Custom Widgets, and Common Classes
    grp_ref = Adw.PreferencesGroup()
    grp_ref.set_margin_top(12)
    exp_ref = Adw.ExpanderRow()
    exp_ref.set_use_markup(False)
    exp_ref.set_title("Your Bars & Widgets CSS Reference")
    exp_ref.set_subtitle("Click Insert on any real bar, wallpaper widget, or class name to add its CSS block")
    set_row_icon(exp_ref, "view-list-symbolic")
    grp_ref.add(exp_ref)
    main_box.append(grp_ref)

    ref_rows_holder: list[Gtk.Widget] = []

    # 3. Raw CSS Editor + Validator
    main_box.append(_build_section_header("Custom CSS Editor", "document-edit-symbolic"))

    hint = Gtk.Label(
        label="Saved to ~/.config/bar-gtk/custom.css (editable in Vim or any editor; run bar-gtk --reload or press F5 to apply). For centering text on a Wallpaper Widget, use the Text Align pills in Widgets → Wallpaper Widgets."
    )
    hint.add_css_class("dim-label")
    hint.set_halign(Gtk.Align.START)
    hint.set_xalign(0.0)
    hint.set_wrap(True)
    hint.set_margin_bottom(10)
    main_box.append(hint)

    css_frame = Gtk.Frame()
    css_frame.set_margin_bottom(10)
    css_sc = Gtk.ScrolledWindow()
    css_sc.set_min_content_height(300)
    css_sc.set_vexpand(True)
    css_view = Gtk.TextView()
    css_view.add_css_class("log-view")
    css_view.set_top_margin(12)
    css_view.set_bottom_margin(12)
    css_view.set_left_margin(14)
    css_view.set_right_margin(14)
    css_view.set_monospace(True)
    css_buf = css_view.get_buffer()
    css_buf.set_text(app.cfg.get("custom_css", ""))
    css_sc.set_child(css_view)
    css_frame.set_child(css_sc)
    main_box.append(css_frame)

    css_err_lbl = Gtk.Label(label="")
    css_err_lbl.add_css_class("error")
    css_err_lbl.set_halign(Gtk.Align.START)
    css_err_lbl.set_xalign(0.0)
    css_err_lbl.set_wrap(True)
    css_err_lbl.set_visible(False)
    css_err_lbl.set_margin_bottom(10)
    main_box.append(css_err_lbl)

    css_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    btn_apply_css = Gtk.Button(label="Apply Custom CSS")
    btn_apply_css.add_css_class("suggested-action")
    btn_apply_css.add_css_class("pill")

    btn_clear_css = Gtk.Button(label="Clear CSS")
    btn_clear_css.add_css_class("filter-pill")

    def _validate_css(raw_css: str) -> list[str]:
        if not raw_css.strip():
            return []
        prov = Gtk.CssProvider()
        errors: list[str] = []

        def _on_parse_err(_p, sec, err):
            loc = sec.get_start_location()
            errors.append(f"Line {loc.lines + 1}: {err.message}")

        prov.connect("parsing-error", _on_parse_err)
        prov.load_from_string(raw_css)
        return errors

    def _current_target_selector() -> str:
        idx = combo_target.get_selected()
        sels = target_state["selectors"]
        if 0 <= idx < len(sels):
            return sels[idx]
        return ".bar-shell"

    def _refresh_css_conflict_views():
        for attr in (
            "refresh_overview_page",
            "refresh_style_geometry_page",
            "refresh_style_colors_page",
            "refresh_tiles_manage_page",
        ):
            fn = getattr(app, attr, None)
            if callable(fn):
                fn()

    def _append_css_snippet(snippet: str, auto_apply: bool = True) -> None:
        start, end = css_buf.get_bounds()
        cur = css_buf.get_text(start, end, True).rstrip()
        combined = f"{cur}\n\n{snippet.strip()}\n" if cur else f"{snippet.strip()}\n"
        css_buf.set_text(combined)
        if auto_apply:
            errs = _validate_css(combined)
            if errs:
                css_err_lbl.set_text("CSS Error: " + errs[0])
                css_err_lbl.set_visible(True)
                return
            css_err_lbl.set_visible(False)
            app.cfg["custom_css"] = combined
            last_synced_css["text"] = combined
            app.save_and_reload("Added CSS snippet and applied", write_custom_css=True)
            _refresh_css_conflict_views()

    def _picked_hex() -> str:
        return _rgba_obj_to_hex(cb_css_col.get_rgba())

    btn_bg_snip.connect(
        "clicked",
        lambda _b: _append_css_snippet(f"{_current_target_selector()} {{\n    background-image: none;\n    background-color: {_picked_hex()};\n}}"),
    )
    btn_brd_snip.connect(
        "clicked",
        lambda _b: _append_css_snippet(f"{_current_target_selector()} {{\n    border: 2px solid {_picked_hex()};\n}}"),
    )
    btn_txt_snip.connect(
        "clicked",
        lambda _b: _append_css_snippet(f"{_current_target_selector()} {{\n    color: {_picked_hex()};\n}}"),
    )

    quick_effects = [
        ("Soft Glow", lambda sel, col: f"{sel} {{\n    box-shadow: 0 0 18px color-mix(in srgb, {col} 55%, transparent);\n}}"),
        ("Glass BG", lambda sel, _col: f"{sel} {{\n    background-color: rgba(20, 22, 30, 0.35);\n    border: 1px solid rgba(255, 255, 255, 0.16);\n}}"),
        ("Gradient", lambda sel, col: f"{sel} {{\n    background-image: linear-gradient(135deg, color-mix(in srgb, {col} 85%, transparent), rgba(24, 26, 36, 0.88));\n}}"),
        ("Big Bold Text", lambda sel, _col: f"{sel} {{\n    font-size: 16px;\n    font-weight: 800;\n}}"),
        ("No Shadow", lambda sel, _col: f"{sel} {{\n    box-shadow: none;\n}}"),
        ("Extra Padding", lambda sel, _col: f"{sel} {{\n    padding: 12px 20px;\n}}"),
    ]
    for fx_lbl, fx_fn in quick_effects:
        fb = Gtk.Button(label=f"+ {fx_lbl}")
        fb.add_css_class("filter-pill")
        fb.connect("clicked", lambda _b, fn=fx_fn: _append_css_snippet(fn(_current_target_selector(), _picked_hex())))
        fx_flow.append(fb)

    last_synced_css = {"text": app.cfg.get("custom_css", "")}

    def on_apply_css(_b):
        start, end = css_buf.get_bounds()
        raw = css_buf.get_text(start, end, True)
        errs = _validate_css(raw)
        if errs:
            css_err_lbl.set_text("CSS Error: " + errs[0])
            css_err_lbl.set_visible(True)
            app._show_toast("Fix CSS syntax error before applying")
            return
        css_err_lbl.set_visible(False)
        app.cfg["custom_css"] = raw
        last_synced_css["text"] = raw
        app.save_and_reload("Applied custom CSS", write_custom_css=True)
        _refresh_css_conflict_views()

    def on_clear_css(_b):
        s_it, e_it = css_buf.get_bounds()
        prev_css = css_buf.get_text(s_it, e_it, True)
        css_buf.set_text("")
        css_err_lbl.set_visible(False)
        app.cfg["custom_css"] = ""
        last_synced_css["text"] = ""
        app.save_and_reload(write_custom_css=True)
        _refresh_css_conflict_views()
        if prev_css.strip():
            def _undo_clear():
                css_buf.set_text(prev_css)
                css_err_lbl.set_visible(False)
                app.cfg["custom_css"] = prev_css
                last_synced_css["text"] = prev_css
                app.save_and_reload("Restored custom CSS", write_custom_css=True)
                _refresh_css_conflict_views()

            app._show_undo_toast("Cleared custom CSS", _undo_clear)
        else:
            app._show_toast("Cleared custom CSS")

    btn_apply_css.connect("clicked", on_apply_css)
    btn_clear_css.connect("clicked", on_clear_css)
    css_btn_row.append(btn_apply_css)
    css_btn_row.append(btn_clear_css)
    main_box.append(css_btn_row)

    def _rebuild_targets_and_reference():
        items: list[tuple[str, str, str]] = [
            ("All Bars", ".bar-shell", "Styles every bar container"),
        ]
        for b in app.cfg.get("bars") or []:
            bname = str(b.get("name") or b.get("id") or "Bar")
            bslug = _slug_css_id(b.get("id", "main"), "main")
            items.append((f"Bar: {bname}", f"window.bar-id-{bslug} .bar-shell", f"Targets only {bname}"))

        items.append(("All Wallpaper Widgets", ".tile-card", "Styles every wallpaper widget card"))
        for t in app.cfg.get("desktop_tiles") or []:
            tname = str(t.get("title") or t.get("id") or "Widget")
            tslug = _slug_css_id(t.get("id", "tile"), "tile")
            items.append((f"Wallpaper Widget: {tname}", f".tile-card.tile-id-{tslug}", f"Targets only {tname}"))

        for cw in app.cfg.get("custom_widgets") or []:
            cname = str(cw.get("name") or cw.get("id") or "Custom")
            cslug = _slug_css_id(cw.get("id", "widget"), "widget")
            items.append((f"Custom Bar Widget: {cname}", f".bar-module.widget-id-{cslug}", f"Targets only {cname}"))

        items.extend([
            ("Active Workspace Button", ".bar-ws-btn.active", "Highlighted workspace pill on bars"),
            ("Bar Clock", ".bar-clock-btn", "Clock module button on bars"),
            ("Bar Module Pills", ".bar-module", "Every module container on bars"),
            ("Wallpaper Big Value", ".tile-card .tile-hero-value", "Large time or temperature text on widgets"),
            ("Wallpaper Header", ".tile-card .tile-header", "Small uppercase header text on widgets"),
        ])

        labels = [x[0] for x in items]
        selectors = [x[1] for x in items]
        mkey = (tuple(labels), tuple(selectors))
        if target_state["model_key"] != mkey:
            target_state["model_key"] = mkey
            target_state["labels"] = labels
            target_state["selectors"] = selectors
            with app.syncing_ui():
                combo_target.set_model(Gtk.StringList.new(labels))
                combo_target.set_selected(0)

            for old_row in ref_rows_holder:
                exp_ref.remove(old_row)
            ref_rows_holder.clear()

            for lbl, sel, _desc in items:
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(lbl)
                r.set_subtitle(sel)
                b_ins = Gtk.Button(label="Insert")
                b_ins.add_css_class("filter-pill")
                b_ins.set_valign(Gtk.Align.CENTER)
                b_ins.connect(
                    "clicked",
                    lambda _b, s=sel: _append_css_snippet(f"{s} {{\n    \n}}", auto_apply=False),
                )
                r.add_suffix(b_ins)
                exp_ref.add_row(r)
                ref_rows_holder.append(r)

    def refresh_custom_css_page(force: bool = False):
        cur_txt = app.cfg.get("custom_css", "")
        s_it, e_it = css_buf.get_bounds()
        buf_txt = css_buf.get_text(s_it, e_it, True)
        has_unsaved_draft = buf_txt != last_synced_css["text"]
        if force or not has_unsaved_draft:
            css_err_lbl.set_visible(False)
            if buf_txt != cur_txt:
                css_buf.set_text(cur_txt)
            last_synced_css["text"] = cur_txt
        _rebuild_targets_and_reference()

    def sync_custom_css_from_disk():
        s_it, e_it = css_buf.get_bounds()
        buf_txt = css_buf.get_text(s_it, e_it, True)
        if buf_txt != last_synced_css["text"]:
            return
        ext_css = config_mod.load_custom_css_file()
        if ext_css is not None:
            app.cfg["custom_css"] = ext_css
            last_synced_css["text"] = ext_css
            if buf_txt != ext_css:
                css_buf.set_text(ext_css)
                css_err_lbl.set_visible(False)
                _refresh_css_conflict_views()
        elif app.cfg.get("custom_css_file"):
            app.cfg["custom_css"] = ""
            last_synced_css["text"] = ""
            if buf_txt:
                css_buf.set_text("")
                css_err_lbl.set_visible(False)
                _refresh_css_conflict_views()

    app.sync_custom_css_from_disk = sync_custom_css_from_disk
    app.refresh_custom_css_targets = _rebuild_targets_and_reference
    app.refresh_custom_css_page = refresh_custom_css_page
    refresh_custom_css_page()
    return scrolled


# ── Widget Studio Page ─────────────────────────────────────────────────────────

WIDGET_ICON_CHOICES = [
    "utilities-terminal-symbolic",
    "folder-symbolic",
    "web-browser-symbolic",
    "camera-photo-symbolic",
    "weather-few-clouds-symbolic",
    "computer-symbolic",
    "starred-symbolic",
    "audio-x-generic-symbolic",
    "security-high-symbolic",
    "emblem-system-symbolic",
    "view-app-grid-symbolic",
    "applications-science-symbolic",
    "preferences-system-time-symbolic",
    "x-office-calendar-symbolic",
    "network-wireless-symbolic",
    "bluetooth-active-symbolic",
    "battery-good-symbolic",
    "audio-volume-high-symbolic",
    "system-lock-screen-symbolic",
    "system-shutdown-symbolic",
    "mail-unread-symbolic",
    "user-available-symbolic",
    "folder-download-symbolic",
    "camera-video-symbolic",
    "input-gaming-symbolic",
    "document-edit-symbolic",
    "user-bookmarks-symbolic",
    "system-search-symbolic",
    "folder-music-symbolic",
    "video-display-symbolic",
]

WIDGET_TEMPLATES = [
    {
        "title": "App Shortcut Button",
        "description": "One click button to launch a terminal, browser, or any app",
        "icon": "utilities-terminal-symbolic",
        "mode": "shortcut",
        "preset": {
            "name": "Terminal",
            "icon": "utilities-terminal-symbolic",
            "command": "",
            "interval": 0,
            "prefix": "Term",
            "on_click": "kitty",
            "tooltip": "Open terminal",
        },
    },
    {
        "title": "Live Command Pill",
        "description": "Runs a shell command on a timer and displays its output",
        "icon": "system-run-symbolic",
        "mode": "command",
        "preset": {
            "name": "Uptime",
            "icon": "preferences-system-time-symbolic",
            "command": "uptime -p | sed 's/up //'",
            "interval": 30,
            "prefix": "",
            "on_click": "",
            "tooltip": "System uptime",
        },
    },
    {
        "title": "Weather Pill",
        "description": "Live weather summary fetched cleanly from wttr.in",
        "icon": "weather-few-clouds-symbolic",
        "mode": "command",
        "preset": {
            "name": "Weather",
            "icon": "weather-few-clouds-symbolic",
            "command": "curl -fsS --max-time 4 'https://wttr.in/?format=1' | tr -s ' '",
            "interval": 900,
            "prefix": "",
            "on_click": "",
            "tooltip": "Current weather",
        },
    },
    {
        "title": "Disk Free Pill",
        "description": "Shows free space left on your root filesystem",
        "icon": "drive-harddisk-symbolic",
        "mode": "command",
        "preset": {
            "name": "Disk Free",
            "icon": "drive-harddisk-symbolic",
            "command": "df -h / | awk 'NR==2 {print $4}'",
            "interval": 60,
            "prefix": "",
            "suffix": " free",
            "on_click": "",
            "tooltip": "Free root disk space",
        },
    },
]


def _open_custom_widget_dialog(app, existing: dict | None, on_saved, template_preset: dict | None = None) -> None:
    import subprocess
    import threading

    is_new = existing is None
    base = {
        "id": f"custom-{uuid.uuid4().hex[:8]}",
        "name": "My Widget",
        "icon": "utilities-terminal-symbolic",
        "command": "",
        "interval": 5,
        "json_output": False,
        "prefix": "",
        "suffix": "",
        "tooltip": "",
        "on_click": "",
        "on_right_click": "",
        "on_scroll_up": "",
        "on_scroll_down": "",
        "css_class": "",
    }
    if existing:
        base.update(copy.deepcopy(existing))
    elif template_preset:
        base.update(copy.deepcopy(template_preset))
    wdef = base

    is_shortcut_init = (not bool(wdef.get("command"))) and (bool(wdef.get("on_click")) or (template_preset is not None and not template_preset.get("command")))

    dlg = Adw.Dialog()
    dlg.set_title("Create Widget" if is_new else f"Edit {wdef['name']}")
    dlg.set_content_width(500)
    dlg.set_content_height(640)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    sc = Gtk.ScrolledWindow()
    sc.set_vexpand(True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_margin_top(12)
    box.set_margin_bottom(20)
    box.set_margin_start(16)
    box.set_margin_end(16)

    # Live Pill Preview
    preview_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    preview_wrap.add_css_class("hero-box")
    preview_wrap.set_margin_bottom(4)

    prev_title = Gtk.Label(label="Bar Preview")
    prev_title.add_css_class("monitor-name-label")
    prev_title.set_hexpand(True)
    prev_title.set_halign(Gtk.Align.START)
    preview_wrap.append(prev_title)

    pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    pill.add_css_class("info-chip")
    prev_icon = Gtk.Image.new_from_icon_name(wdef.get("icon") or "utilities-terminal-symbolic")
    prev_lbl = Gtk.Label(label=wdef.get("prefix") or wdef.get("name") or "Preview")
    pill.append(prev_icon)
    pill.append(prev_lbl)
    preview_wrap.append(pill)
    box.append(preview_wrap)

    # Basic Group (simple and approachable)
    grp_basic = Adw.PreferencesGroup()
    grp_basic.set_title("Basics")

    combo_mode = Adw.ComboRow()
    combo_mode.set_title("Widget Type")
    combo_mode.set_subtitle("Choose a clickable shortcut button or live command output")
    combo_mode.set_model(Gtk.StringList.new(["Shortcut Button (Click to Run)", "Live Command Output (Auto Updates)"]))
    combo_mode.set_selected(0 if is_shortcut_init else 1)
    grp_basic.add(combo_mode)

    e_name = Adw.EntryRow(title="Widget Name")
    e_name.set_text(wdef["name"])
    grp_basic.add(e_name)

    e_bar_label = Adw.EntryRow(title="Text Shown on Bar (optional for icon only)")
    e_bar_label.set_text(wdef.get("prefix", ""))
    grp_basic.add(e_bar_label)

    e_click_main = Adw.EntryRow(title="App or Command to Launch on Click")
    e_click_main.set_text(wdef.get("on_click", ""))
    btn_pick_app = Gtk.Button(label="Pick App")
    btn_pick_app.add_css_class("filter-pill")
    btn_pick_app.set_valign(Gtk.Align.CENTER)
    btn_pick_app.set_tooltip_text("Browse installed desktop apps")

    def _on_custom_app_picked(aname: str, acmd: str, aicon: str):
        if not e_name.get_text().strip() or e_name.get_text().strip() in ("New Widget", "My Widget", "Terminal"):
            e_name.set_text(aname)
        if not e_bar_label.get_text().strip() or e_bar_label.get_text().strip() == "Term":
            e_bar_label.set_text(aname)
        e_click_main.set_text(acmd)
        if aicon:
            icon_picker.set_icon_name_value(aicon)

    btn_pick_app.connect("clicked", lambda _b: open_app_picker_dialog(app.win, _on_custom_app_picked))
    e_click_main.add_suffix(btn_pick_app)
    grp_basic.add(e_click_main)

    e_cmd = Adw.EntryRow(title="Shell Command to Display")
    e_cmd.set_text(wdef.get("command", ""))

    btn_test = Gtk.Button(label="Test")
    btn_test.add_css_class("filter-pill")
    btn_test.set_valign(Gtk.Align.CENTER)
    e_cmd.add_suffix(btn_test)
    grp_basic.add(e_cmd)

    # Quick Icon Picker
    icon_changed_cb = {"fn": lambda _ic: None}
    icon_picker = build_icon_picker_row(
        "Widget Icon",
        str(wdef.get("icon", "utilities-terminal-symbolic")),
        WIDGET_ICON_CHOICES,
        on_changed=lambda ic: icon_changed_cb["fn"](ic),
    )
    if wdef.get("icon") == "":
        icon_picker.set_icon_name_value("")
    grp_basic.add(icon_picker)

    # Instant placement on active bar or solo on wallpaper (for new widgets)
    sel_bar = app.get_selected_bar()
    if sel_bar is not None:
        zone_choices = [
            ("Bar Right Zone", "modules_right"),
            ("Bar Left Zone", "modules_left"),
            ("Bar Center Zone", "modules_center"),
            ("Solo on Wallpaper (Under Apps)", "wallpaper_solo"),
            ("Save to Library Only", ""),
        ]
        place_sub = f"Add to {sel_bar.get('name', 'Bar')} or drop solo on your wallpaper"
    else:
        zone_choices = [
            ("Solo on Wallpaper (Under Apps)", "wallpaper_solo"),
            ("Save to Library Only", ""),
        ]
        place_sub = "Drop solo on your wallpaper or save to your widget library"
    combo_place = Adw.ComboRow()
    combo_place.set_use_markup(False)
    combo_place.set_title("Where to Place This Widget")
    combo_place.set_subtitle(place_sub)
    combo_place.set_model(Gtk.StringList.new([z[0] for z in zone_choices]))
    combo_place.set_selected(0)
    if is_new:
        grp_basic.add(combo_place)

    box.append(grp_basic)

    # Advanced Options (collapsed by default so beginners aren't overwhelmed)
    grp_adv = Adw.PreferencesGroup()
    exp_adv = Adw.ExpanderRow()
    exp_adv.set_use_markup(False)
    exp_adv.set_title("Advanced & Extra Actions")
    exp_adv.set_subtitle("Poll interval, JSON scripts, suffix, tooltip, right click, scroll, and CSS class")
    set_row_icon(exp_adv, "preferences-other-symbolic")

    sp_int = Adw.SpinRow.new_with_range(0, 3600, 1)
    sp_int.set_title("Poll Interval (seconds, 0 = once)")
    sp_int.set_value(int(wdef["interval"]))
    sw_json = Adw.SwitchRow(title="Parse JSON Output (text, tooltip, class)")
    sw_json.set_active(bool(wdef["json_output"]))
    e_pre = Adw.EntryRow(title="Text Prefix")
    e_pre.set_text(wdef["prefix"])
    e_suf = Adw.EntryRow(title="Text Suffix")
    e_suf.set_text(wdef["suffix"])
    e_tip = Adw.EntryRow(title="Hover Tooltip")
    e_tip.set_text(wdef["tooltip"])
    e_click_adv = Adw.EntryRow(title="Left Click Command (optional)")
    e_click_adv.set_text(wdef["on_click"])
    e_rclick = Adw.EntryRow(title="Right Click Command")
    e_rclick.set_text(wdef["on_right_click"])
    e_sup = Adw.EntryRow(title="Scroll Up Command")
    e_sup.set_text(wdef["on_scroll_up"])
    e_sdown = Adw.EntryRow(title="Scroll Down Command")
    e_sdown.set_text(wdef["on_scroll_down"])
    e_css = Adw.EntryRow(title="Extra CSS Class")
    e_css.set_text(wdef["css_class"])

    for r in (sp_int, sw_json, e_pre, e_suf, e_tip, e_click_adv, e_rclick, e_sup, e_sdown, e_css):
        exp_adv.add_row(r)
    grp_adv.add(exp_adv)
    box.append(grp_adv)

    mode_state = {"prev_shortcut": is_shortcut_init}

    def sync_mode_visibility(*_a):
        is_shortcut = combo_mode.get_selected() == 0
        if is_shortcut != mode_state["prev_shortcut"]:
            if is_shortcut:
                if e_pre.get_text() != e_bar_label.get_text():
                    e_bar_label.set_text(e_pre.get_text())
                if e_click_adv.get_text() != e_click_main.get_text():
                    e_click_main.set_text(e_click_adv.get_text())
            else:
                if e_bar_label.get_text() != e_pre.get_text():
                    e_pre.set_text(e_bar_label.get_text())
                if e_click_main.get_text() != e_click_adv.get_text():
                    e_click_adv.set_text(e_click_main.get_text())
            mode_state["prev_shortcut"] = is_shortcut
        e_bar_label.set_visible(is_shortcut)
        e_click_main.set_visible(is_shortcut)
        e_cmd.set_visible(not is_shortcut)
        sp_int.set_visible(not is_shortcut)
        sw_json.set_visible(not is_shortcut)
        e_pre.set_visible(not is_shortcut)
        e_suf.set_visible(not is_shortcut)
        e_click_adv.set_visible(not is_shortcut)
        update_preview_text()

    def update_preview_text(*_a):
        ic = icon_picker.get_icon_name_value().strip()
        if ic:
            prev_icon.set_from_icon_name(ic)
            prev_icon.set_visible(True)
        else:
            prev_icon.set_visible(False)
        if combo_mode.get_selected() == 0:
            txt = e_bar_label.get_text().strip()
            if not txt and not ic:
                txt = e_name.get_text().strip()
        else:
            pre = e_pre.get_text()
            suf = e_suf.get_text()
            txt = f"{pre}{e_name.get_text().strip() or 'Output'}{suf}"
        prev_lbl.set_text(txt)
        prev_lbl.set_visible(bool(txt))

    dlg_closed = {"value": False}
    dlg.connect("closed", lambda _d: dlg_closed.__setitem__("value", True))

    def on_test_cmd(_b):
        cmd_txt = e_cmd.get_text().strip()
        if not cmd_txt:
            prev_lbl.set_text("Enter a command first")
            return
        btn_test.set_sensitive(False)
        prev_lbl.set_text("Running...")

        def worker():
            try:
                from bar_modules import _clean_child_env
                res = subprocess.run(["/bin/sh", "-c", cmd_txt], capture_output=True, text=True, timeout=4.0, env=_clean_child_env())
                out = (res.stdout or res.stderr or "").strip().splitlines()
                line = out[0] if out else "(no output)"
            except Exception as exc:
                line = f"Error: {exc}"

            def done():
                if dlg_closed["value"]:
                    return False
                btn_test.set_sensitive(True)
                prev_lbl.set_text(f"{e_pre.get_text()}{line}{e_suf.get_text()}"[:48])
                prev_lbl.set_visible(True)
                return False

            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()

    combo_mode.connect("notify::selected", sync_mode_visibility)
    e_name.connect("notify::text", update_preview_text)
    e_bar_label.connect("notify::text", update_preview_text)
    e_pre.connect("notify::text", update_preview_text)
    e_suf.connect("notify::text", update_preview_text)
    icon_changed_cb["fn"] = lambda _ic: update_preview_text()
    btn_test.connect("clicked", on_test_cmd)
    sync_mode_visibility()

    btn_save = Gtk.Button(label="Save & Add to Bar" if is_new else "Save Changes")
    btn_save.add_css_class("apply-btn")
    btn_save.set_halign(Gtk.Align.CENTER)

    if is_new:
        def _sync_save_btn_label(*_a):
            idx = combo_place.get_selected()
            zkey = zone_choices[idx][1] if 0 <= idx < len(zone_choices) else ""
            if zkey == "wallpaper_solo":
                btn_save.set_label("Save & Add to Wallpaper")
            elif zkey:
                btn_save.set_label("Save & Add to Bar")
            else:
                btn_save.set_label("Save Widget")

        combo_place.connect("notify::selected", _sync_save_btn_label)
        _sync_save_btn_label()

    def do_save(_b):
        is_shortcut = combo_mode.get_selected() == 0
        wdef["name"] = e_name.get_text().strip() or "Custom Widget"
        wdef["icon"] = icon_picker.get_icon_name_value().strip()
        if is_shortcut:
            wdef["command"] = ""
            wdef["interval"] = 0
            wdef["json_output"] = False
            wdef["prefix"] = e_bar_label.get_text().strip()
            wdef["suffix"] = ""
            wdef["on_click"] = e_click_main.get_text().strip()
        else:
            wdef["command"] = e_cmd.get_text().strip()
            wdef["interval"] = int(sp_int.get_value())
            wdef["json_output"] = sw_json.get_active()
            wdef["prefix"] = e_pre.get_text()
            wdef["suffix"] = e_suf.get_text()
            wdef["on_click"] = e_click_adv.get_text().strip()
        wdef["tooltip"] = e_tip.get_text().strip() or wdef["name"]
        wdef["on_right_click"] = e_rclick.get_text().strip()
        wdef["on_scroll_up"] = e_sup.get_text().strip()
        wdef["on_scroll_down"] = e_sdown.get_text().strip()
        wdef["css_class"] = e_css.get_text().strip()

        lst = app.cfg.setdefault("custom_widgets", [])
        if is_new:
            lst.append(wdef)
            z_idx = combo_place.get_selected()
            if 0 <= z_idx < len(zone_choices):
                zkey = zone_choices[z_idx][1]
                if zkey == "wallpaper_solo":
                    _spawn_custom_widget_as_solo_tile(app, wdef)
                elif zkey:
                    bar = app.get_selected_bar()
                    if bar is not None:
                        bar.setdefault(zkey, []).append({
                            "id": f"custom-{uuid.uuid4().hex[:8]}",
                            "type": f"custom:{wdef['id']}",
                            "config": {},
                        })
        else:
            for i, item in enumerate(lst):
                if item.get("id") == wdef["id"]:
                    lst[i] = wdef
                    break
        app.save_and_reload("Widget saved and applied")
        on_saved()
        dlg.close()

    btn_save.connect("clicked", do_save)
    box.append(btn_save)

    sc.set_child(box)
    toolbar.set_content(sc)
    dlg.set_child(toolbar)
    dlg.present(app.win)


def _build_studio_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("studio")

    # Quick Start Templates
    main_box.append(_build_section_header("Quick Start Templates", "list-add-symbolic"))
    tpl_cards: list[Gtk.Widget] = []
    for tpl in WIDGET_TEMPLATES:
        btn = Gtk.Button()
        btn.add_css_class("preset-card-btn")
        btn.set_hexpand(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ic = Gtk.Image.new_from_icon_name(tpl["icon"])
        ic.add_css_class("category-icon")
        hdr.append(ic)
        lbl = Gtk.Label(label=tpl["title"])
        lbl.add_css_class("heading")
        lbl.set_halign(Gtk.Align.START)
        hdr.append(lbl)
        box.append(hdr)

        desc = Gtk.Label(label=tpl["description"])
        desc.add_css_class("dim-label")
        desc.set_halign(Gtk.Align.START)
        desc.set_xalign(0.0)
        desc.set_wrap(True)
        box.append(desc)

        btn.set_child(box)
        btn.connect("clicked", lambda _b, p=tpl["preset"]: _open_custom_widget_dialog(app, None, _after_widget_change, template_preset=p))
        tpl_cards.append(btn)

    main_box.append(_make_card_grid(tpl_cards))

    hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    hdr_row.append(_build_section_header("Your Custom Widgets", "utilities-terminal-symbolic"))
    spacer = Gtk.Box()
    spacer.set_hexpand(True)
    hdr_row.append(spacer)

    btn_imp_widget = Gtk.Button(label="Import Widget")
    btn_imp_widget.add_css_class("filter-pill")
    btn_imp_widget.set_valign(Gtk.Align.END)
    btn_imp_widget.set_margin_bottom(8)
    btn_imp_widget.set_tooltip_text("Import a single custom widget from a JSON file")
    hdr_row.append(btn_imp_widget)

    btn_open_canvas = Gtk.Button(label="Wallpaper Canvas")
    btn_open_canvas.add_css_class("filter-pill")
    btn_open_canvas.set_valign(Gtk.Align.END)
    btn_open_canvas.set_margin_bottom(8)
    btn_open_canvas.set_tooltip_text("Open the Virtual Wallpaper Screen to drag and shape your wallpaper widgets")
    btn_open_canvas.connect("clicked", lambda _b: getattr(app, "select_page", lambda _p: None)("tiles_manage"))
    hdr_row.append(btn_open_canvas)

    btn_add = Gtk.Button(label="Blank Widget")
    btn_add.add_css_class("suggested-action")
    btn_add.add_css_class("pill")
    btn_add.set_valign(Gtk.Align.END)
    btn_add.set_margin_bottom(8)
    hdr_row.append(btn_add)
    main_box.append(hdr_row)

    widgets_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    main_box.append(widgets_box)

    def _add_custom_to_bar(wid: str, zkey: str, zone_name: str):
        bar = app.get_selected_bar()
        if bar is None:
            app._show_toast("Create a bar in Bars & Monitors first")
            return
        bar.setdefault(zkey, []).append({
            "id": f"custom-{uuid.uuid4().hex[:8]}",
            "type": f"custom:{wid}",
            "config": {},
        })
        app.save_and_reload(f"Added to {bar.get('name', 'Bar')} ({zone_name})")
        if hasattr(app, "refresh_modules_page"):
            app.refresh_modules_page()

    def _add_custom_to_wallpaper(wdef: dict):
        _spawn_custom_widget_as_solo_tile(app, wdef)
        app.save_and_reload(f"Added {wdef['name']} to wallpaper. Open Wallpaper Widgets to drag it.")
        if hasattr(app, "refresh_tiles_manage_page"):
            app.refresh_tiles_manage_page()

    def refresh_studio_page():
        while child := widgets_box.get_first_child():
            widgets_box.remove(child)

        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")

        cws = app.cfg.get("custom_widgets") or []
        if not cws:
            r = Adw.ActionRow()
            r.set_use_markup(False)
            r.set_title("No custom widgets yet")
            r.set_subtitle("Pick a Quick Start Template above to create one in seconds")
            lb.append(r)
        else:
            for cw in cws:
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(cw["name"])
                if cw.get("command"):
                    sub = f"Command: {cw['command']} (every {cw.get('interval', 5)}s)"
                else:
                    sub = f"Shortcut: {cw.get('on_click') or 'Click action not set'}"
                r.set_subtitle(sub)
                set_row_icon(r, cw.get("icon") or "utilities-terminal-symbolic")

                b_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                b_box.set_valign(Gtk.Align.CENTER)

                has_bars = bool(app.cfg.get("bars"))
                for lbl, zk, zname in (("+ L", "modules_left", "Left"), ("+ C", "modules_center", "Center"), ("+ R", "modules_right", "Right")):
                    b_add = Gtk.Button(label=lbl)
                    b_add.add_css_class("filter-pill")
                    b_add.set_sensitive(has_bars)
                    b_add.set_tooltip_text(
                        f"Add to {zname} zone of selected bar"
                        if has_bars
                        else "Create a bar in Bars & Monitors first"
                    )
                    b_add.connect("clicked", lambda _b, w=cw["id"], z=zk, zn=zname: _add_custom_to_bar(w, z, zn))
                    b_box.append(b_add)

                b_wp = Gtk.Button(label="+ Wallpaper")
                b_wp.add_css_class("filter-pill")
                b_wp.set_tooltip_text("Drop this widget solo on your wallpaper under open apps")
                b_wp.connect("clicked", lambda _b, w=cw: _add_custom_to_wallpaper(w))
                b_box.append(b_wp)

                b_exp = Gtk.Button(icon_name="document-save-symbolic")
                b_exp.add_css_class("flat")
                b_exp.set_tooltip_text("Export widget to JSON")

                def do_exp(_b, w=cw):
                    dlg = Gtk.FileDialog()
                    dlg.set_title("Export Custom Widget")
                    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(w.get("name", "widget")).lower()).strip("-") or "widget"
                    dlg.set_initial_name(f"bar-gtk-widget-{safe_name}.json")

                    def done(d, res):
                        try:
                            gf = d.save_finish(res)
                            if gf and gf.get_path():
                                config_mod.export_custom_widget_to_file(w, gf.get_path())
                                app._show_toast(f"Exported widget '{w.get('name', 'Widget')}'")
                        except GLib.Error:
                            pass
                        except OSError as e:
                            app._show_toast(f"Export failed: {e}")

                    dlg.save(app.win, None, done)

                b_exp.connect("clicked", do_exp)

                b_edit = Gtk.Button(icon_name="document-edit-symbolic")
                b_edit.add_css_class("flat")
                b_edit.set_tooltip_text("Edit widget")
                b_edit.connect("clicked", lambda _b, w=cw: _open_custom_widget_dialog(app, w, _after_widget_change))

                b_del = Gtk.Button(icon_name="user-trash-symbolic")
                b_del.add_css_class("flat")
                b_del.set_tooltip_text("Delete widget")

                def do_del(_b, wid=cw["id"]):
                    cws_list = app.cfg.get("custom_widgets") or []
                    removed_idx = next((i for i, x in enumerate(cws_list) if x.get("id") == wid), None)
                    if removed_idx is None:
                        return
                    removed_cw = copy.deepcopy(cws_list[removed_idx])
                    target_type = f"custom:{wid}"
                    removed_refs: list[tuple[str, str, int, dict]] = []
                    for b in app.cfg.get("bars") or []:
                        for zk in ("modules_left", "modules_center", "modules_right"):
                            if zk in b:
                                for mi, m in enumerate(b[zk]):
                                    if m.get("type") == target_type:
                                        removed_refs.append((b["id"], zk, mi, copy.deepcopy(m)))
                                b[zk] = [m for m in b[zk] if m.get("type") != target_type]
                    tiles_list = app.cfg.get("desktop_tiles") or []
                    removed_tiles: list[tuple[int, dict]] = []
                    kept_tiles = []
                    for ti, t in enumerate(tiles_list):
                        if t.get("type") == "module" and (t.get("config") or {}).get("module_type") == target_type:
                            removed_tiles.append((ti, copy.deepcopy(t)))
                        else:
                            kept_tiles.append(t)
                    app.cfg["desktop_tiles"] = kept_tiles
                    app.cfg["custom_widgets"] = [x for x in cws_list if x.get("id") != wid]
                    app.save_and_reload()
                    _after_widget_change()

                    def _undo():
                        cur_list = app.cfg.setdefault("custom_widgets", [])
                        if not any(x.get("id") == wid for x in cur_list):
                            cur_list.insert(min(removed_idx, len(cur_list)), removed_cw)
                        for bid, zk, mi, mod_entry in removed_refs:
                            for b in app.cfg.get("bars") or []:
                                if b.get("id") == bid:
                                    zlist = b.setdefault(zk, [])
                                    zlist.insert(min(mi, len(zlist)), mod_entry)
                                    break
                        cur_tiles = app.cfg.setdefault("desktop_tiles", [])
                        for ti, tile_entry in removed_tiles:
                            if not any(x.get("id") == tile_entry.get("id") for x in cur_tiles):
                                cur_tiles.insert(min(ti, len(cur_tiles)), tile_entry)
                        app.save_and_reload(f"Restored {removed_cw.get('name', 'widget')}")
                        _after_widget_change()

                    app._show_undo_toast(f"Deleted {removed_cw.get('name', 'custom widget')}", _undo)

                b_del.connect("clicked", do_del)
                b_box.append(b_exp)
                b_box.append(b_edit)
                b_box.append(b_del)
                r.add_suffix(b_box)
                lb.append(r)

        widgets_box.append(lb)

    def _after_widget_change():
        refresh_studio_page()
        if hasattr(app, "refresh_modules_page"):
            app.refresh_modules_page()
        if hasattr(app, "refresh_tiles_manage_page"):
            app.refresh_tiles_manage_page()

    def on_import_widget(_b):
        dlg = Gtk.FileDialog()
        dlg.set_title("Import Custom Widget")

        def done(d, res):
            try:
                gf = d.open_finish(res)
                if gf and gf.get_path():
                    used_ids = {x.get("id", "") for x in (app.cfg.get("custom_widgets") or [])}
                    imported = config_mod.import_custom_widget_from_file(gf.get_path(), existing_ids=used_ids)
                    if imported is None:
                        app._show_toast("Could not import: file is not a valid bar-gtk widget")
                        return
                    app.cfg.setdefault("custom_widgets", []).append(imported)
                    app.save_and_reload(f"Imported widget '{imported.get('name', 'Widget')}'")
                    _after_widget_change()
            except GLib.Error:
                pass
            except OSError as e:
                app._show_toast(f"Import failed: {e}")

        dlg.open(app.win, None, done)

    btn_imp_widget.connect("clicked", on_import_widget)
    btn_add.connect("clicked", lambda _b: _open_custom_widget_dialog(app, None, _after_widget_change))
    app.refresh_studio_page = refresh_studio_page
    refresh_studio_page()
    return scrolled


# ── Wallpaper Widgets Page (Virtual Screen & Live Tiles) ──────────────────────


TILE_LAYER_OPTIONS = [
    ("bottom", "Under Open Apps (Recommended for Wallpaper)"),
    ("background", "Wallpaper Layer (May hide behind wallpaper app)"),
    ("top", "Above Open Apps"),
    ("overlay", "Overlay (Above Fullscreen)"),
]


def _next_free_pos(existing_tiles: list[dict]) -> tuple[float, float]:
    """Return a clean staggered normalized (pos_x, pos_y) on the virtual wallpaper screen."""
    idx = len(existing_tiles)
    col = idx % 4
    row = (idx // 4) % 3
    px = round(min(0.88, 0.04 + col * 0.22), 4)
    py = round(min(0.84, 0.14 + row * 0.28), 4)
    return px, py


def _apply_tile_shape(tile: dict, shape_key: str) -> None:
    """Apply a shape preset (square, rectangle, tall, circle, pill) to a tile."""
    if shape_key not in TILE_SHAPES:
        return
    _lbl, w, h, rad = TILE_SHAPES[shape_key]
    tile["shape"] = shape_key
    tile["width"] = w
    tile["height"] = h
    tile["border_radius"] = rad


def _spawn_custom_widget_as_solo_tile(app, wdef: dict) -> dict:
    """Create a linked wallpaper widget hosting a Custom Studio widget definition."""
    tiles = app.cfg.setdefault("desktop_tiles", [])
    px, py = _next_free_pos(tiles)
    tile = make_default_tile(
        f"tile-{uuid.uuid4().hex[:8]}",
        "module",
        title=wdef.get("name") or "Custom Widget",
    )
    tile["layer"] = "bottom"
    tile["free_pos"] = True
    tile["pos_x"] = px
    tile["pos_y"] = py
    tile["config"] = {
        "module_type": f"custom:{wdef['id']}",
        "module_config": {},
        "show_header": True,
        "orientation": "horizontal",
    }
    tiles.append(tile)
    return tile


def _open_tile_designer_dialog(app, tile: dict, on_saved) -> None:
    ttype = str(tile.get("type", "clock"))
    tcfg = tile.setdefault("config", {})
    meta = TILE_CATALOG.get(ttype, {"name": ttype})

    dlg = Adw.Dialog()
    dlg.set_title(f"Edit {tile.get('title') or meta['name']}")
    dlg.set_content_width(520)
    dlg.set_content_height(680)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    sc = Gtk.ScrolledWindow()
    sc.set_vexpand(True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    box.set_margin_top(12)
    box.set_margin_bottom(22)
    box.set_margin_start(16)
    box.set_margin_end(16)

    # 1. Placement & Layer
    grp_place = Adw.PreferencesGroup()
    grp_place.set_title("Placement &amp; Layer")

    e_title = Adw.EntryRow(title="Widget Title")
    e_title.set_text(str(tile.get("title", "")))
    grp_place.add(e_title)

    sw_show_title = Adw.SwitchRow(title="Show Widget Title")
    sw_show_title.set_subtitle("Show the title header at the top of this widget")
    sw_show_title.set_active(bool(tile.get("show_title", True)))
    grp_place.add(sw_show_title)

    sw_en = Adw.SwitchRow(title="Enabled")
    sw_en.set_active(bool(tile.get("enabled", True)))
    grp_place.add(sw_en)

    sw_ct = Adw.SwitchRow(title="Click Through (Ignore Mouse Clicks)")
    sw_ct.set_subtitle("Best for passive widgets like Clock, System, Weather, or Note. Disables clicking buttons on this widget.")
    sw_ct.set_active(bool(tile.get("click_through", False)))
    grp_place.add(sw_ct)

    ws_tile_picker = build_workspace_picker_row(
        app,
        title="Pin Widget to Workspaces",
        initial_ws=str(tile.get("workspaces", "")),
    )
    grp_place.add(ws_tile_picker)

    layer_vals = [x[0] for x in TILE_LAYER_OPTIONS]
    layer_lbls = [x[1] for x in TILE_LAYER_OPTIONS]
    combo_layer = Adw.ComboRow(title="Layer Depth")
    combo_layer.set_subtitle("Choose whether this widget sits under open apps or floats above them")
    combo_layer.set_model(Gtk.StringList.new(layer_lbls))
    cur_layer = str(tile.get("layer", "bottom"))
    combo_layer.set_selected(layer_vals.index(cur_layer) if cur_layer in layer_vals else 0)
    grp_place.add(combo_layer)

    mon_vals = ["primary", "all"]
    mon_lbls = ["Primary Monitor", "All Monitors"]
    for m in app.detected_monitors:
        mon_vals.append(m["name"])
        mon_lbls.append(m["name"])
    cur_mon = str(tile.get("monitor", "primary"))
    if cur_mon not in mon_vals:
        mon_vals.append(cur_mon)
        mon_lbls.append(cur_mon)
    combo_mon = Adw.ComboRow(title="Target Monitor")
    combo_mon.set_model(Gtk.StringList.new(mon_lbls))
    combo_mon.set_selected(mon_vals.index(cur_mon))
    grp_place.add(combo_mon)
    box.append(grp_place)

    grp_size = Adw.PreferencesGroup()
    grp_size.set_title("Shape &amp; Size")

    # Widget Shape Presets row (Square, Rectangle, Tall, Circle, Pill)
    shape_state = {"current": str(tile.get("shape", "square")).lower()}
    if shape_state["current"] not in TILE_SHAPES:
        shape_state["current"] = "square"

    row_shapes = Adw.ActionRow()
    row_shapes.set_title("Widget Shape")
    row_shapes.set_subtitle("Pick a shape preset or fine tune width, height, and corner radius below")
    sh_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    sh_box.set_valign(Gtk.Align.CENTER)

    sp_w = Adw.SpinRow.new_with_range(80, 1000, 10)
    sp_w.set_title("Width (px)")
    sp_w.set_value(int(tile.get("width", 180)))
    sp_h = Adw.SpinRow.new_with_range(64, 800, 10)
    sp_h.set_title("Height (px)")
    sp_h.set_value(int(tile.get("height", 180)))

    sp_rad = Adw.SpinRow.new_with_range(0, 999, 2)
    sp_rad.set_title("Corner Radius (px, 0 = sharp square, 999 = full round)")
    sp_rad.set_value(int(tile.get("border_radius", 20)))

    shape_btns: dict[str, Gtk.ToggleButton] = {}
    shape_sync = {"busy": False}
    tile_conflict_sync = {"fn": lambda: None}

    def select_shape_btn(skey: str):
        if shape_sync["busy"]:
            return
        shape_sync["busy"] = True
        try:
            shape_state["current"] = skey
            for k, b in shape_btns.items():
                b.set_active(k == skey)
            _slbl, sw_val, sh_val, srad_val = TILE_SHAPES[skey]
            sp_w.set_value(sw_val)
            sp_h.set_value(sh_val)
            sp_rad.set_value(srad_val)
        finally:
            shape_sync["busy"] = False
        tile_conflict_sync["fn"]()

    def on_shape_pill_toggled(btn: Gtk.ToggleButton, skey: str):
        if shape_sync["busy"]:
            return
        if not btn.get_active():
            if shape_state["current"] == skey:
                shape_sync["busy"] = True
                try:
                    btn.set_active(True)
                finally:
                    shape_sync["busy"] = False
            return
        select_shape_btn(skey)

    for skey, (slbl, sw_val, sh_val, _srad) in TILE_SHAPES.items():
        sb = Gtk.ToggleButton(label=slbl)
        sb.add_css_class("shape-pill-btn")
        sb.set_active(skey == shape_state["current"])
        sb.set_tooltip_text(f"{slbl} ({sw_val} x {sh_val})")
        sb.connect("toggled", on_shape_pill_toggled, skey)
        shape_btns[skey] = sb
        sh_box.append(sb)
    sp_h.set_sensitive(shape_state["current"] != "circle")

    row_shapes.add_suffix(sh_box)
    grp_size.add(row_shapes)
    grp_size.add(sp_w)
    grp_size.add(sp_h)
    box.append(grp_size)

    # 2. Type Specific Content
    grp_content = Adw.PreferencesGroup()
    grp_content.set_title("Widget Content")
    content_savers = []
    disk_widgets = {"e_path": None, "sw_all": None}

    if ttype == "clock":
        sw_12 = Adw.SwitchRow(title="12 Hour Clock")
        sw_12.set_active(bool(tcfg.get("format_12h", False)))
        sw_sec = Adw.SwitchRow(title="Show Seconds")
        sw_sec.set_active(bool(tcfg.get("show_seconds", False)))
        sw_dt = Adw.SwitchRow(title="Show Date Subtitle")
        sw_dt.set_active(bool(tcfg.get("show_date", True)))
        grp_content.add(sw_12)
        grp_content.add(sw_sec)
        grp_content.add(sw_dt)
        content_savers.append(lambda: tcfg.update({
            "format_12h": sw_12.get_active(),
            "show_seconds": sw_sec.get_active(),
            "show_date": sw_dt.get_active(),
        }))
    elif ttype == "system":
        sw_c = Adw.SwitchRow(title="Show CPU Bar")
        sw_c.set_active(bool(tcfg.get("show_cpu", True)))
        sw_r = Adw.SwitchRow(title="Show Memory Bar")
        sw_r.set_active(bool(tcfg.get("show_ram", True)))
        sw_b = Adw.SwitchRow(title="Show Battery Bar (when present)")
        sw_b.set_active(bool(tcfg.get("show_battery", True)))
        sp_i = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        for r in (sw_c, sw_r, sw_b, sp_i):
            grp_content.add(r)
        content_savers.append(lambda: tcfg.update({
            "show_cpu": sw_c.get_active(),
            "show_ram": sw_r.get_active(),
            "show_battery": sw_b.get_active(),
            "interval": int(sp_i.get_value()),
        }))
    elif ttype == "temps":
        sw_c = Adw.SwitchRow(title="Show CPU Temperature")
        sw_c.set_active(bool(tcfg.get("show_cpu", True)))
        sw_g = Adw.SwitchRow(title="Show GPU Temperature")
        sw_g.set_active(bool(tcfg.get("show_gpu", True)))
        c_unit = Adw.ComboRow(title="Temperature Unit")
        c_unit.set_model(Gtk.StringList.new(["Celsius (°C)", "Fahrenheit (°F)"]))
        c_unit.set_selected(1 if str(tcfg.get("unit", "C")).upper() == "F" else 0)
        sp_w_t = Adw.SpinRow.new_with_range(40, 115, 5)
        sp_w_t.set_title("High Temp Threshold (°C)")
        sp_w_t.set_value(int(tcfg.get("warn_temp", 80)))
        sp_i = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        for r in (sw_c, sw_g, c_unit, sp_w_t, sp_i):
            grp_content.add(r)
        content_savers.append(lambda: tcfg.update({
            "show_cpu": sw_c.get_active(),
            "show_gpu": sw_g.get_active(),
            "unit": "F" if c_unit.get_selected() == 1 else "C",
            "warn_temp": int(sp_w_t.get_value()),
            "interval": int(sp_i.get_value()),
        }))
    elif ttype == "clocks":
        sw_c = Adw.SwitchRow(title="Show CPU Clock Speed")
        sw_c.set_active(bool(tcfg.get("show_cpu", True)))
        sw_g = Adw.SwitchRow()
        sw_g.set_use_markup(False)
        sw_g.set_title("Show GPU Clock Speed & Load")
        sw_g.set_active(bool(tcfg.get("show_gpu", True)))
        c_unit = Adw.ComboRow(title="Frequency Unit")
        c_unit.set_model(Gtk.StringList.new(["GHz (e.g. 4.25 GHz)", "MHz (e.g. 4250 MHz)"]))
        c_unit.set_selected(1 if str(tcfg.get("unit", "GHz")).lower() == "mhz" else 0)
        sp_i = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        for r in (sw_c, sw_g, c_unit, sp_i):
            grp_content.add(r)
        content_savers.append(lambda: tcfg.update({
            "show_cpu": sw_c.get_active(),
            "show_gpu": sw_g.get_active(),
            "unit": "MHz" if c_unit.get_selected() == 1 else "GHz",
            "interval": int(sp_i.get_value()),
        }))
    elif ttype in ("cpu_usage", "gpu_usage", "ram_usage"):
        sp_i = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        grp_content.add(sp_i)
        content_savers.append(lambda: tcfg.update({"interval": int(sp_i.get_value())}))
    elif ttype in ("cpu_speed", "gpu_speed"):
        default_unit = "GHz" if ttype == "cpu_speed" else "MHz"
        c_unit = Adw.ComboRow(title="Frequency Unit")
        c_unit.set_model(Gtk.StringList.new(["GHz (e.g. 4.25 GHz)", "MHz (e.g. 4250 MHz)"]))
        c_unit.set_selected(1 if str(tcfg.get("unit", default_unit)).lower() == "mhz" else 0)
        sp_i = Adw.SpinRow.new_with_range(1, 30, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        grp_content.add(c_unit)
        grp_content.add(sp_i)
        content_savers.append(lambda: tcfg.update({
            "unit": "MHz" if c_unit.get_selected() == 1 else "GHz",
            "interval": int(sp_i.get_value()),
        }))
    elif ttype == "disk":
        e_path = Adw.EntryRow(title="Mount Path")
        e_path.set_text(str(tcfg.get("path", "/")))
        sw_all = Adw.SwitchRow(title="Show All Mounted Drives (up to 4)")
        sw_all.set_active(bool(tcfg.get("show_all_mounts", False)))
        disk_widgets["e_path"] = e_path
        disk_widgets["sw_all"] = sw_all
        sw_all.connect("notify::active", lambda *_a: tile_conflict_sync["fn"]())
        sp_i = Adw.SpinRow.new_with_range(5, 300, 5)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 30)))
        for r in (e_path, sw_all, sp_i):
            grp_content.add(r)
        content_savers.append(lambda: tcfg.update({
            "path": e_path.get_text().strip() or "/",
            "show_all_mounts": sw_all.get_active(),
            "interval": int(sp_i.get_value()),
        }))
    elif ttype == "module":
        mod_keys = [k for k in MODULE_CATALOG.keys() if k not in ("separator", "spacer")]
        mod_lbls = [MODULE_CATALOG[k]["name"] for k in mod_keys]
        for cw in app.cfg.get("custom_widgets") or []:
            mod_keys.append(f"custom:{cw['id']}")
            mod_lbls.append(f"{cw['name']} (Custom)")
        cur_mtype = str(tcfg.get("module_type") or "workspaces")
        if cur_mtype not in mod_keys:
            mod_keys.append(cur_mtype)
            mod_lbls.append(cur_mtype)

        c_mod = Adw.ComboRow(title="Bar Module")
        c_mod.set_model(Gtk.StringList.new(mod_lbls))
        c_mod.set_selected(mod_keys.index(cur_mtype))

        c_orient = Adw.ComboRow(title="Module Orientation")
        c_orient.set_model(Gtk.StringList.new(["Horizontal", "Vertical"]))
        c_orient.set_selected(1 if str(tcfg.get("orientation", "horizontal")).lower() == "vertical" else 0)

        row_mcfg = Adw.ActionRow(title="Module Options")
        row_mcfg.set_subtitle("Configure this module's settings (same options as on a bar)")
        btn_mcfg = Gtk.Button(label="Configure…")
        btn_mcfg.add_css_class("filter-pill")
        btn_mcfg.set_valign(Gtk.Align.CENTER)

        def _sync_hosted_mod_conflict():
            sel_mt = mod_keys[c_mod.get_selected()]
            set_row_conflict(
                row_mcfg,
                "Configure this module's settings (same options as on a bar)",
                "edit custom widgets in Custom Widgets" if sel_mt.startswith("custom:") else None,
            )

        c_mod.connect("notify::selected", lambda *_a: _sync_hosted_mod_conflict())
        _sync_hosted_mod_conflict()

        hosted_state = {
            "module_type": cur_mtype,
            "module_config": copy.deepcopy(tcfg.get("module_config")) if isinstance(tcfg.get("module_config"), dict) else {},
        }

        def _on_cfg_hosted_mod(_b):
            chosen_mtype = mod_keys[c_mod.get_selected()]
            if chosen_mtype.startswith("custom:"):
                return
            if hosted_state["module_type"] != chosen_mtype:
                hosted_state["module_type"] = chosen_mtype
                hosted_state["module_config"] = copy.deepcopy(MODULE_CATALOG[chosen_mtype]["defaults"]) if chosen_mtype in MODULE_CATALOG else {}
            m_entry = {
                "id": f"tile-mod-{tile.get('id', 'x')}",
                "type": chosen_mtype,
                "config": hosted_state["module_config"],
            }
            _open_module_config_dialog(app, m_entry, on_saved=lambda: None)

        btn_mcfg.connect("clicked", _on_cfg_hosted_mod)
        row_mcfg.add_suffix(btn_mcfg)

        for r in (c_mod, c_orient, row_mcfg):
            grp_content.add(r)

        def _save_mod_tile():
            new_mt = mod_keys[c_mod.get_selected()]
            if hosted_state["module_type"] != new_mt:
                hosted_state["module_type"] = new_mt
                hosted_state["module_config"] = copy.deepcopy(MODULE_CATALOG[new_mt]["defaults"]) if new_mt in MODULE_CATALOG else {}
            tcfg["module_type"] = hosted_state["module_type"]
            tcfg["module_config"] = hosted_state["module_config"]
            tcfg["show_header"] = sw_show_title.get_active()
            tcfg["orientation"] = "vertical" if c_orient.get_selected() == 1 else "horizontal"

        content_savers.append(_save_mod_tile)
    elif ttype == "media":
        sp_i = Adw.SpinRow.new_with_range(1, 15, 1)
        sp_i.set_title("Refresh Interval (seconds)")
        sp_i.set_value(int(tcfg.get("interval", 2)))
        grp_content.add(sp_i)
        content_savers.append(lambda: tcfg.update({"interval": int(sp_i.get_value())}))
    elif ttype == "weather":
        e_loc = Adw.EntryRow(title="City or Location (blank = auto detect)")
        e_loc.set_text(str(tcfg.get("location", "")))
        c_unit = Adw.ComboRow(title="Units")
        c_unit.set_model(Gtk.StringList.new(["Metric (°C)", "Imperial (°F)"]))
        c_unit.set_selected(1 if tcfg.get("units") == "imperial" else 0)
        grp_content.add(e_loc)
        grp_content.add(c_unit)
        content_savers.append(lambda: tcfg.update({
            "location": e_loc.get_text().strip(),
            "units": "imperial" if c_unit.get_selected() == 1 else "metric",
        }))
    elif ttype == "shortcut":
        e_cmd = Adw.EntryRow(title="App or Command to Launch")
        e_cmd.set_text(str(tcfg.get("command", "")))
        e_sub = Adw.EntryRow(title="Subtitle")
        e_sub.set_text(str(tcfg.get("subtitle", "")))
        ic_picker = build_icon_picker_row("Widget Icon", str(tcfg.get("icon", "utilities-terminal-symbolic")), WIDGET_ICON_CHOICES)

        btn_pick_tile_app = Gtk.Button(label="Pick App")
        btn_pick_tile_app.add_css_class("filter-pill")
        btn_pick_tile_app.set_valign(Gtk.Align.CENTER)
        btn_pick_tile_app.set_tooltip_text("Browse installed desktop apps")

        def _on_tile_app_picked(aname: str, acmd: str, aicon: str):
            e_title.set_text(aname)
            e_cmd.set_text(acmd)
            if aicon:
                ic_picker.set_icon_name_value(aicon)

        btn_pick_tile_app.connect("clicked", lambda _b: open_app_picker_dialog(app.win, _on_tile_app_picked))
        e_cmd.add_suffix(btn_pick_tile_app)

        grp_content.add(e_cmd)
        grp_content.add(e_sub)
        grp_content.add(ic_picker)
        content_savers.append(lambda: tcfg.update({
            "command": e_cmd.get_text().strip(),
            "subtitle": e_sub.get_text().strip(),
            "icon": ic_picker.get_icon_name_value() or "utilities-terminal-symbolic",
        }))
    elif ttype == "note":
        note_frame = Gtk.Frame()
        note_sc = Gtk.ScrolledWindow()
        note_sc.set_min_content_height(110)
        note_tv = Gtk.TextView()
        note_tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        note_tv.set_top_margin(8)
        note_tv.set_bottom_margin(8)
        note_tv.set_left_margin(10)
        note_tv.set_right_margin(10)
        note_buf = note_tv.get_buffer()
        note_buf.set_text(str(tcfg.get("body", "")))
        note_sc.set_child(note_tv)
        note_frame.set_child(note_sc)
        grp_content.add(note_frame)

        def save_note():
            s_it, e_it = note_buf.get_bounds()
            tcfg["body"] = note_buf.get_text(s_it, e_it, True)

        content_savers.append(save_note)
    else:
        e_cmd = Adw.EntryRow(title="Shell Command")
        e_cmd.set_text(str(tcfg.get("command", "")))
        sp_i = Adw.SpinRow.new_with_range(0, 3600, 1)
        sp_i.set_title("Poll Interval (seconds, 0 = once)")
        sp_i.set_value(int(tcfg.get("interval", 30)))
        sw_j = Adw.SwitchRow(title="Parse JSON Output (text, subtitle, percentage)")
        sw_j.set_active(bool(tcfg.get("json_output", False)))
        e_clk = Adw.EntryRow(title="Click Command (optional)")
        e_clk.set_text(str(tcfg.get("on_click", "")))
        ic_picker = build_icon_picker_row("Widget Icon", str(tcfg.get("icon", "utilities-terminal-symbolic")), WIDGET_ICON_CHOICES)
        for r in (e_cmd, sp_i, sw_j, e_clk, ic_picker):
            grp_content.add(r)
        content_savers.append(lambda: tcfg.update({
            "command": e_cmd.get_text().strip(),
            "interval": int(sp_i.get_value()),
            "json_output": sw_j.get_active(),
            "on_click": e_clk.get_text().strip(),
            "icon": ic_picker.get_icon_name_value() or "utilities-terminal-symbolic",
        }))

    box.append(grp_content)

    # 3. Tile Visual Style
    grp_style = Adw.PreferencesGroup()
    grp_style.set_title("Widget Look &amp; Style")

    sw_accent_bg = Adw.SwitchRow()
    sw_accent_bg.set_title("Solid Accent Card Style")
    sw_accent_bg.set_subtitle("Fill the widget with your accent color")
    sw_accent_bg.set_active(bool(tile.get("use_accent_bg", False)))
    grp_style.add(sw_accent_bg)

    sw_sync = Adw.SwitchRow(title="Sync Accent With App Theme")
    sw_sync.set_active(bool(tile.get("sync_accent", True)))
    grp_style.add(sw_sync)

    color_dlg = Gtk.ColorDialog()
    cb_bg = Gtk.ColorDialogButton.new(color_dlg)
    cb_bg.set_rgba(_hex_to_rgba_obj(tile.get("bg_color", "#1a1b26")))
    cb_bg.set_valign(Gtk.Align.CENTER)
    r_bg = Adw.ActionRow(title="Widget Background Color")
    r_bg.add_suffix(cb_bg)
    grp_style.add(r_bg)

    cb_fg = Gtk.ColorDialogButton.new(color_dlg)
    cb_fg.set_rgba(_hex_to_rgba_obj(tile.get("fg_color", "#eceff4")))
    cb_fg.set_valign(Gtk.Align.CENTER)
    r_fg = Adw.ActionRow(title="Text Color")
    r_fg.add_suffix(cb_fg)
    grp_style.add(r_fg)

    cb_brd = Gtk.ColorDialogButton.new(color_dlg)
    cb_brd.set_rgba(_hex_to_rgba_obj(tile.get("border_color", "#ffffff")))
    cb_brd.set_valign(Gtk.Align.CENTER)
    r_brd = Adw.ActionRow(title="Border Color")
    r_brd.add_suffix(cb_brd)
    grp_style.add(r_brd)

    cb_acc = Gtk.ColorDialogButton.new(color_dlg)
    cb_acc.set_rgba(_hex_to_rgba_obj(tile.get("custom_accent", "#3584e4")))
    cb_acc.set_valign(Gtk.Align.CENTER)
    r_acc = Adw.ActionRow(title="Custom Accent Color")
    r_acc.add_suffix(cb_acc)
    grp_style.add(r_acc)

    align_vals = ["auto", "left", "center", "right"]
    align_lbls = ["Auto (Center Circles, Left Cards)", "Left", "Center", "Right"]
    combo_align = Adw.ComboRow(title="Text Alignment")
    combo_align.set_model(Gtk.StringList.new(align_lbls))
    cur_ta = str(tile.get("text_align", "auto")).lower()
    combo_align.set_selected(align_vals.index(cur_ta) if cur_ta in align_vals else 0)
    grp_style.add(combo_align)

    r_op = Adw.ActionRow(title="Widget Opacity (0% = transparent text on wallpaper)")
    op_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    op_box.set_valign(Gtk.Align.CENTER)
    sc_op = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
    sc_op.set_size_request(150, -1)
    sc_op.set_valign(Gtk.Align.CENTER)
    init_op = float(tile.get("opacity", 0.86))
    sc_op.set_value(init_op)
    prevent_scroll_hijack(sc_op)
    lbl_op = Gtk.Label(label=f"{int(round(init_op * 100))}%")
    lbl_op.add_css_class("info-chip")
    lbl_op.set_width_chars(4)
    sc_op.connect("value-changed", lambda s: lbl_op.set_text(f"{int(round(s.get_value() * 100))}%"))
    op_box.append(sc_op)
    op_box.append(lbl_op)
    r_op.add_suffix(op_box)
    grp_style.add(r_op)

    grp_style.add(sp_rad)

    sp_bw = Adw.SpinRow.new_with_range(0, 4, 1)
    sp_bw.set_title("Border Width (px)")
    sp_bw.set_value(int(tile.get("border_width", 1)))
    grp_style.add(sp_bw)

    r_bop = Adw.ActionRow(title="Border Opacity (0% = hidden border)")
    bop_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    bop_box.set_valign(Gtk.Align.CENTER)
    sc_bop = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
    sc_bop.set_size_request(150, -1)
    sc_bop.set_valign(Gtk.Align.CENTER)
    init_bop = float(tile.get("border_opacity", 0.10))
    sc_bop.set_value(init_bop)
    prevent_scroll_hijack(sc_bop)
    lbl_bop = Gtk.Label(label=f"{int(round(init_bop * 100))}%")
    lbl_bop.add_css_class("info-chip")
    lbl_bop.set_width_chars(4)
    sc_bop.connect("value-changed", lambda s: lbl_bop.set_text(f"{int(round(s.get_value() * 100))}%"))
    bop_box.append(sc_bop)
    bop_box.append(lbl_bop)
    r_bop.add_suffix(bop_box)
    grp_style.add(r_bop)

    sw_sh = Adw.SwitchRow(title="Drop Shadow")
    sw_sh.set_active(bool(tile.get("shadow", True)))
    grp_style.add(sw_sh)

    box.append(grp_style)

    def _sync_tile_conflicts(*_a):
        css_tile = analyze_custom_css_conflicts(app.cfg.get("custom_css", ""), tile_id=tile.get("id"))["tile"]
        cur_shape = shape_state["current"]
        accent_bg = sw_accent_bg.get_active()
        sync_acc = sw_sync.get_active()
        wop = float(sc_op.get_value())
        bw = int(sp_bw.get_value())
        bop = float(sc_bop.get_value())

        set_row_conflict(
            sp_h,
            "",
            "Circle uses equal width and height" if cur_shape == "circle" else None,
        )
        rad_lock = (
            "Circle and Pill use full rounding"
            if cur_shape in ("circle", "pill")
            else ("overridden by Custom CSS" if "border_radius" in css_tile else None)
        )
        set_row_conflict(sp_rad, "", rad_lock)
        set_row_conflict(
            sw_accent_bg,
            "Fill the widget with your accent color",
            "overridden by Custom CSS" if "use_accent_bg" in css_tile else None,
        )
        r_bg_lock = (
            "Solid Accent Card Style is enabled"
            if accent_bg
            else (
                "overridden by Custom CSS"
                if "bg_color" in css_tile
                else ("Widget Opacity is 0%" if wop <= 0.0 else None)
            )
        )
        set_row_conflict(r_bg, "", r_bg_lock)
        set_row_conflict(
            r_fg,
            "",
            "Solid Accent Card Style is enabled"
            if accent_bg
            else ("overridden by Custom CSS" if "fg_color" in css_tile else None),
        )
        set_row_conflict(
            r_acc,
            "",
            "Sync Accent With App Theme is enabled" if sync_acc else None,
        )
        set_row_conflict(
            r_op,
            "",
            "overridden by Custom CSS" if "opacity" in css_tile else None,
        )
        set_row_conflict(
            sp_bw,
            "",
            "overridden by Custom CSS" if "border_width" in css_tile else None,
        )
        bop_lock = (
            "overridden by Custom CSS"
            if "border_opacity" in css_tile
            else ("Border Width is 0px" if bw == 0 else None)
        )
        set_row_conflict(r_bop, "", bop_lock)
        brd_lock = (
            "overridden by Custom CSS"
            if "border_color" in css_tile
            else (
                "Border Width is 0px"
                if bw == 0
                else ("Border Opacity is 0%" if bop <= 0.0 else None)
            )
        )
        set_row_conflict(r_brd, "", brd_lock)
        set_row_conflict(
            sw_sh,
            "",
            "overridden by Custom CSS" if "shadow" in css_tile else None,
        )
        if disk_widgets["e_path"] is not None and disk_widgets["sw_all"] is not None:
            set_row_conflict(
                disk_widgets["e_path"],
                "",
                "Show All Mounted Drives is enabled" if disk_widgets["sw_all"].get_active() else None,
            )

    tile_conflict_sync["fn"] = _sync_tile_conflicts
    sw_accent_bg.connect("notify::active", _sync_tile_conflicts)
    sw_sync.connect("notify::active", _sync_tile_conflicts)
    sc_op.connect("value-changed", _sync_tile_conflicts)
    sp_bw.connect("notify::value", _sync_tile_conflicts)
    sc_bop.connect("value-changed", _sync_tile_conflicts)
    _sync_tile_conflicts()

    save_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    save_btn_row.set_halign(Gtk.Align.CENTER)

    btn_save = Gtk.Button(label="Save & Update Widget")
    btn_save.add_css_class("apply-btn")

    btn_save_all = Gtk.Button(label="Save & Apply Style to All Widgets")
    btn_save_all.add_css_class("filter-pill")
    btn_save_all.set_tooltip_text("Save this widget and copy its colors, opacity, border, shadow, alignment, and layer to every wallpaper widget (preserves each widget's Click Through setting)")

    def _apply_form_to_tile():
        tile["title"] = e_title.get_text().strip() or meta["name"]
        tile["show_title"] = sw_show_title.get_active()
        tile["enabled"] = sw_en.get_active()
        tile["click_through"] = sw_ct.get_active()
        tile["workspaces"] = ws_tile_picker.get_workspaces_string()
        l_idx = combo_layer.get_selected()
        if 0 <= l_idx < len(layer_vals):
            tile["layer"] = layer_vals[l_idx]
        m_idx = combo_mon.get_selected()
        if 0 <= m_idx < len(mon_vals):
            tile["monitor"] = mon_vals[m_idx]
        tile["shape"] = shape_state["current"]
        if shape_state["current"] == "circle":
            side = min(800, int(sp_w.get_value()))
            tile["width"] = side
            tile["height"] = side
        else:
            tile["width"] = int(sp_w.get_value())
            tile["height"] = int(sp_h.get_value())
        tile["use_accent_bg"] = sw_accent_bg.get_active()
        tile["sync_accent"] = sw_sync.get_active()
        tile["bg_color"] = _rgba_obj_to_hex(cb_bg.get_rgba())
        tile["fg_color"] = _rgba_obj_to_hex(cb_fg.get_rgba())
        tile["border_color"] = _rgba_obj_to_hex(cb_brd.get_rgba())
        tile["custom_accent"] = _rgba_obj_to_hex(cb_acc.get_rgba())
        ta_idx = combo_align.get_selected()
        if 0 <= ta_idx < len(align_vals):
            tile["text_align"] = align_vals[ta_idx]
        tile["opacity"] = round(sc_op.get_value(), 2)
        tile["border_radius"] = int(sp_rad.get_value())
        tile["border_width"] = int(sp_bw.get_value())
        tile["border_opacity"] = round(sc_bop.get_value(), 2)
        tile["shadow"] = sw_sh.get_active()
        for fn in content_savers:
            fn()

    def do_save(_b):
        _apply_form_to_tile()
        app.save_and_reload("Updated wallpaper widget")
        on_saved()
        dlg.close()

    def do_save_apply_all(_b):
        tiles = app.cfg.get("desktop_tiles") or []
        prev_others = {
            t.get("id"): {k: copy.deepcopy(t[k]) for k in TILE_STYLE_KEYS if k in t}
            for t in tiles if t is not tile
        }
        _apply_form_to_tile()
        _copy_tile_style_to_all(app, tile)
        app.save_and_reload()
        on_saved()
        dlg.close()

        def _undo():
            for t in app.cfg.get("desktop_tiles") or []:
                tid = t.get("id")
                if tid in prev_others:
                    t.update(prev_others[tid])
            app.save_and_reload("Restored other widgets' styles")
            on_saved()

        app._show_undo_toast("Updated widget and applied style to all widgets", _undo)

    btn_save.connect("clicked", do_save)
    btn_save_all.connect("clicked", do_save_apply_all)
    save_btn_row.append(btn_save)
    if len(app.cfg.get("desktop_tiles") or []) > 1:
        save_btn_row.append(btn_save_all)
    box.append(save_btn_row)

    sc.set_child(box)
    toolbar.set_content(sc)
    dlg.set_child(toolbar)
    dlg.present(app.win)


def _build_tiles_manage_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("tiles_manage")

    # 1. Interactive Mini Virtual Screen Canvas + Master Visibility Switch
    canvas_hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    canvas_hdr_row.append(_build_section_header("Wallpaper Placement Canvas", "video-display-symbolic"))
    canvas_sp = Gtk.Box()
    canvas_sp.set_hexpand(True)
    canvas_hdr_row.append(canvas_sp)

    vis_lbl = Gtk.Label(label="Show on Wallpaper")
    vis_lbl.add_css_class("dim-label")
    vis_lbl.set_valign(Gtk.Align.END)
    vis_lbl.set_margin_bottom(12)
    canvas_hdr_row.append(vis_lbl)

    sw_all_tiles = Gtk.Switch()
    sw_all_tiles.set_active(bool(app.cfg.get("tiles_visible", True)))
    sw_all_tiles.set_valign(Gtk.Align.END)
    sw_all_tiles.set_margin_bottom(8)
    sw_all_tiles.set_tooltip_text("Show or hide all wallpaper widgets without deleting your layout")

    def _on_master_tiles_toggle(sw, _p):
        if app._syncing_ui:
            return
        app.cfg["tiles_visible"] = sw.get_active()
        app.save_and_reload("Wallpaper widgets shown" if sw.get_active() else "Wallpaper widgets hidden")

    sw_all_tiles.connect("notify::active", _on_master_tiles_toggle)
    app.sw_all_tiles = sw_all_tiles
    canvas_hdr_row.append(sw_all_tiles)
    main_box.append(canvas_hdr_row)

    toolbar_sync = {"busy": False}

    def _on_canvas_select(_tile):
        _sync_quick_toolbar()
        _sync_global_tile_controls()

    def _on_canvas_moved(tile):
        app.save_and_reload(debounced=True)
        _sync_quick_toolbar()
        _refresh_tile_rows_only()

    def _on_canvas_activate(tile):
        _open_tile_designer_dialog(app, tile, refresh_tiles_manage_page)

    canvas = DesktopCanvas(
        app,
        on_select=_on_canvas_select,
        on_moved=_on_canvas_moved,
        on_activate=_on_canvas_activate,
    )
    main_box.append(canvas)

    # Selected Widget Quick Shape & Style Toolbar right under the virtual screen
    qbar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    qbar.add_css_class("tile-canvas-toolbar")
    qbar.set_margin_top(10)

    qtop = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    q_sel_lbl = Gtk.Label(label="No wallpaper widget selected")
    q_sel_lbl.add_css_class("heading")
    q_sel_lbl.set_halign(Gtk.Align.START)
    q_sel_lbl.set_hexpand(True)
    qtop.append(q_sel_lbl)

    q_ct_btn = Gtk.ToggleButton(label="Click Through")
    q_ct_btn.add_css_class("shape-pill-btn")
    q_ct_btn.set_tooltip_text("Pass mouse clicks straight through to your wallpaper (best for Clock, System, Weather, or Note; disables buttons on this widget)")
    qtop.append(q_ct_btn)

    q_layer_btn = Gtk.ToggleButton(label="Under Apps")
    q_layer_btn.add_css_class("shape-pill-btn")
    q_layer_btn.set_tooltip_text("Toggle between Under Open Apps (recommended for wallpaper) and Above Open Apps")
    qtop.append(q_layer_btn)

    q_edit_btn = Gtk.Button(label="Full Settings")
    q_edit_btn.add_css_class("filter-pill")
    qtop.append(q_edit_btn)
    qbar.append(qtop)

    # Shape buttons + Center snap buttons row
    qshapes = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    sh_lbl = Gtk.Label(label="Shape:")
    sh_lbl.add_css_class("dim-label")
    sh_lbl.set_margin_end(4)
    qshapes.append(sh_lbl)

    q_shape_btns: dict[str, Gtk.ToggleButton] = {}
    for skey, (slbl, sw_val, sh_val, _srad) in TILE_SHAPES.items():
        sb = Gtk.ToggleButton(label=slbl)
        sb.add_css_class("shape-pill-btn")
        sb.set_tooltip_text(f"Set shape to {slbl} ({sw_val} x {sh_val})")
        q_shape_btns[skey] = sb
        qshapes.append(sb)

    qsh_spacer = Gtk.Box()
    qsh_spacer.set_hexpand(True)
    qshapes.append(qsh_spacer)

    btn_center_x = Gtk.Button(label="Center H")
    btn_center_x.add_css_class("filter-pill")
    btn_center_x.set_tooltip_text("Snap selected widget to horizontal screen center")
    btn_center_x.connect("clicked", lambda _b: canvas.center_selected("x"))
    qshapes.append(btn_center_x)

    btn_center_y = Gtk.Button(label="Center V")
    btn_center_y.add_css_class("filter-pill")
    btn_center_y.set_tooltip_text("Snap selected widget to vertical screen center")
    btn_center_y.connect("clicked", lambda _b: canvas.center_selected("y"))
    qshapes.append(btn_center_y)

    btn_tidy = Gtk.Button(label="Auto Arrange")
    btn_tidy.add_css_class("filter-pill")
    btn_tidy.set_tooltip_text("Neatly arrange all wallpaper widgets on this monitor into a tidy grid")

    def _on_auto_arrange(_b):
        tiles = app.cfg.get("desktop_tiles") or []
        prev_pos = {
            t.get("id"): (t.get("free_pos", False), t.get("pos_x", 0.04), t.get("pos_y", 0.12))
            for t in tiles
        }
        if canvas.auto_arrange():
            def _undo():
                for t in app.cfg.get("desktop_tiles") or []:
                    tid = t.get("id")
                    if tid in prev_pos:
                        fp, px, py = prev_pos[tid]
                        t["free_pos"] = fp
                        t["pos_x"] = px
                        t["pos_y"] = py
                canvas.refresh()
                _refresh_tile_rows_only()
                app.save_and_reload("Restored widget positions")

            app._show_undo_toast("Auto arranged wallpaper widgets", _undo)

    btn_tidy.connect("clicked", _on_auto_arrange)
    qshapes.append(btn_tidy)

    qbar.append(qshapes)

    # Text alignment + quick color row
    qalign_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    al_lbl = Gtk.Label(label="Text Align:")
    al_lbl.add_css_class("dim-label")
    al_lbl.set_margin_end(4)
    qalign_row.append(al_lbl)

    q_align_btns: dict[str, Gtk.ToggleButton] = {}
    for akey, albl in (("left", "Left"), ("center", "Center"), ("right", "Right")):
        ab = Gtk.ToggleButton(label=albl)
        ab.add_css_class("shape-pill-btn")
        ab.set_tooltip_text(f"Align widget text {albl.lower()}")
        q_align_btns[akey] = ab
        qalign_row.append(ab)

    qbar.append(qalign_row)

    # Size & Opacity sliders row
    qsliders = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)

    sz_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    sz_box.set_hexpand(True)
    sz_lbl = Gtk.Label(label="Size")
    sz_lbl.add_css_class("dim-label")
    sc_qsize = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 80, 1000, 10)
    sc_qsize.set_hexpand(True)
    prevent_scroll_hijack(sc_qsize)
    lbl_qsize = Gtk.Label(label="180px")
    lbl_qsize.add_css_class("info-chip")
    sz_box.append(sz_lbl)
    sz_box.append(sc_qsize)
    sz_box.append(lbl_qsize)
    qsliders.append(sz_box)

    op_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    op_box.set_hexpand(True)
    op_lbl = Gtk.Label(label="Opacity")
    op_lbl.add_css_class("dim-label")
    sc_qop = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
    sc_qop.set_hexpand(True)
    prevent_scroll_hijack(sc_qop)
    lbl_qop = Gtk.Label(label="86%")
    lbl_qop.add_css_class("info-chip")
    op_box.append(op_lbl)
    op_box.append(sc_qop)
    op_box.append(lbl_qop)
    qsliders.append(op_box)

    qbar.append(qsliders)
    main_box.append(qbar)

    qsize_ratio = {"tid": None, "ratio": 0.6}

    def _sync_quick_toolbar():
        sel = canvas.get_selected_tile()
        toolbar_sync["busy"] = True
        try:
            qbar.set_visible(sel is not None)
            if sel is None:
                qsize_ratio["tid"] = None
                return
            q_sel_lbl.set_text(str(sel.get("title") or "Widget"))
            cur_sh = str(sel.get("shape", "square")).lower()
            for k, b in q_shape_btns.items():
                b.set_active(k == cur_sh)
            cur_ta = str(sel.get("text_align", "auto")).lower()
            eff_ta = ("center" if cur_sh in ("circle", "pill") else "left") if cur_ta == "auto" else cur_ta
            for k, b in q_align_btns.items():
                b.set_active(k == eff_ta)
            q_ct_btn.set_active(bool(sel.get("click_through", False)))
            is_under = str(sel.get("layer", "bottom")).lower() in ("bottom", "background")
            q_layer_btn.set_active(is_under)
            q_layer_btn.set_label("Under Apps" if is_under else "Above Apps")
            w_val = max(80, min(1000, int(sel.get("width", 180))))
            h_val = max(64, min(800, int(sel.get("height", 180))))
            if qsize_ratio["tid"] != sel.get("id"):
                qsize_ratio["tid"] = sel.get("id")
                qsize_ratio["ratio"] = h_val / float(max(80, w_val))
            sc_qsize.set_value(w_val)
            lbl_qsize.set_text(f"{w_val}px")
            op_val = max(0.0, min(1.0, float(sel.get("opacity", 0.86))))
            sc_qop.set_value(op_val)
            lbl_qop.set_text(f"{int(round(op_val * 100))}%")
            css_tile = analyze_custom_css_conflicts(app.cfg.get("custom_css", ""), tile_id=sel.get("id"))["tile"]
            if "opacity" in css_tile:
                sc_qop.set_sensitive(False)
                op_lbl.set_markup("Opacity <span color='#e01b24' weight='bold' size='small'>(Locked: Custom CSS)</span>")
                sc_qop.set_tooltip_text("Locked: overridden by Custom CSS")
            else:
                sc_qop.set_sensitive(True)
                op_lbl.set_use_markup(False)
                op_lbl.set_text("Opacity")
                sc_qop.set_tooltip_text(None)
        finally:
            toolbar_sync["busy"] = False

    def _on_qshape_toggled(btn: Gtk.ToggleButton, skey: str):
        if toolbar_sync["busy"]:
            return
        if not btn.get_active():
            if not any(b.get_active() for b in q_shape_btns.values()):
                toolbar_sync["busy"] = True
                try:
                    btn.set_active(True)
                finally:
                    toolbar_sync["busy"] = False
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        _apply_tile_shape(sel, skey)
        qsize_ratio["tid"] = None
        _sync_quick_toolbar()
        _sync_global_tile_controls()
        canvas.refresh()
        _refresh_tile_rows_only()
        app.save_and_reload(f"Shape set to {TILE_SHAPES[skey][0]}")

    for skey, sb in q_shape_btns.items():
        sb.connect("toggled", _on_qshape_toggled, skey)

    def _on_qalign_toggled(btn: Gtk.ToggleButton, akey: str):
        if toolbar_sync["busy"]:
            return
        if not btn.get_active():
            if not any(b.get_active() for b in q_align_btns.values()):
                toolbar_sync["busy"] = True
                try:
                    btn.set_active(True)
                finally:
                    toolbar_sync["busy"] = False
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        sel["text_align"] = akey
        _sync_quick_toolbar()
        _sync_global_tile_controls()
        app.save_and_reload(f"Aligned widget text {akey}")

    for akey, ab in q_align_btns.items():
        ab.connect("toggled", _on_qalign_toggled, akey)

    def _on_qct_toggled(btn: Gtk.ToggleButton):
        if toolbar_sync["busy"]:
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        ct = btn.get_active()
        sel["click_through"] = ct
        canvas.refresh()
        _sync_global_tile_controls()
        _refresh_tile_rows_only()
        app.save_and_reload("Enabled click through on widget" if ct else "Disabled click through on widget")

    q_ct_btn.connect("toggled", _on_qct_toggled)

    def _on_qlayer_toggled(btn: Gtk.ToggleButton):
        if toolbar_sync["busy"]:
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        under = btn.get_active()
        sel["layer"] = "bottom" if under else "top"
        btn.set_label("Under Apps" if under else "Above Apps")
        _sync_global_tile_controls()
        _refresh_tile_rows_only()
        app.save_and_reload("Placed under open apps" if under else "Placed above open apps")

    q_layer_btn.connect("toggled", _on_qlayer_toggled)

    def _on_qedit_clicked(_b):
        sel = canvas.get_selected_tile()
        if sel:
            _open_tile_designer_dialog(app, sel, refresh_tiles_manage_page)

    q_edit_btn.connect("clicked", _on_qedit_clicked)

    tile_rows_by_id: dict[str, Adw.ActionRow] = {}

    def _format_tile_subtitle(tile: dict) -> str:
        ws_pin = (tile.get("workspaces") or "").strip()
        ws_tag = f" · WS {ws_pin}" if ws_pin else ""
        ct_tag = " · Click Through" if tile.get("click_through", False) else ""
        shape_lbl = str(tile.get("shape", "square")).capitalize()
        l_txt = layer_short.get(tile.get("layer", "bottom"), "Under Apps")
        if tile.get("free_pos", False):
            px_p = int(round(float(tile.get("pos_x", 0.04)) * 100))
            py_p = int(round(float(tile.get("pos_y", 0.12)) * 100))
            pos_txt = f"{px_p}% X, {py_p}% Y"
        else:
            pos_txt = str(tile.get("anchor", "top-left")).replace("-", " ").title()
        return f"{l_txt} · {shape_lbl} ({tile.get('width', 180)}x{tile.get('height', 180)}) · {pos_txt}{ct_tag}{ws_tag}"

    def _on_qsize_changed(sc: Gtk.Scale):
        if toolbar_sync["busy"]:
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        new_w = int(round(sc.get_value()))
        shape = str(sel.get("shape", "square")).lower()
        if shape == "circle":
            new_w = min(800, new_w)
            new_h = new_w
        elif shape == "square":
            new_h = min(800, new_w)
        elif shape == "pill":
            new_h = max(64, min(800, int(round(new_w * 0.32))))
        elif shape == "tall":
            new_h = max(120, min(800, int(round(new_w * 1.65))))
        else:
            ratio = qsize_ratio["ratio"] if qsize_ratio["tid"] == sel.get("id") else 0.6
            new_h = max(64, min(800, int(round(new_w * ratio))))
        lbl_qsize.set_text(f"{new_w}px")
        sel["width"] = new_w
        sel["height"] = new_h
        canvas.refresh()
        row_w = tile_rows_by_id.get(sel.get("id", ""))
        if row_w is not None:
            row_w.set_subtitle(_format_tile_subtitle(sel))
        app.save_and_reload(debounced=True)

    sc_qsize.connect("value-changed", _on_qsize_changed)

    def _on_qop_changed(sc: Gtk.Scale):
        if toolbar_sync["busy"]:
            return
        sel = canvas.get_selected_tile()
        if not sel:
            return
        val = round(sc.get_value(), 2)
        lbl_qop.set_text(f"{int(round(val * 100))}%")
        sel["opacity"] = val
        canvas.refresh()
        _sync_global_tile_controls()
        app.save_and_reload(debounced=True)

    sc_qop.connect("value-changed", _on_qop_changed)

    # 1b. One Click Wallpaper Widget Style Presets
    main_box.append(_build_section_header("Quick Widget Style Presets", "preferences-desktop-appearance-symbolic"))
    tile_preset_cards: list[Gtk.Widget] = []
    tile_preset_meta: list[tuple[Gtk.Button, Gtk.Label, str]] = []

    def _apply_all_tile_preset(pkey: str):
        tiles = app.cfg.get("desktop_tiles") or []
        if not tiles:
            app._show_toast("Add at least one wallpaper widget first")
            return
        prev = {t.get("id"): copy.deepcopy(t) for t in tiles}
        if config_mod.apply_tile_style_preset(tiles, pkey):
            label = TILE_STYLE_PRESETS[pkey]["label"]
            app.save_and_reload()
            refresh_tiles_manage_page()

            def _undo():
                for t in app.cfg.get("desktop_tiles") or []:
                    tid = t.get("id")
                    if tid in prev:
                        t.update(prev[tid])
                app.save_and_reload(f"Undid {label} widget style")
                refresh_tiles_manage_page()

            app._show_undo_toast(f"Applied {label} to all widgets", _undo)

    for pkey, pinfo in TILE_STYLE_PRESETS.items():
        pbtn = Gtk.Button()
        pbtn.add_css_class("preset-card-btn")
        pbtn.set_hexpand(True)

        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        phdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pic = Gtk.Image.new_from_icon_name(pinfo["icon"])
        pic.add_css_class("category-icon")
        phdr.append(pic)
        plbl = Gtk.Label(label=pinfo["label"])
        plbl.add_css_class("heading")
        plbl.set_halign(Gtk.Align.START)
        phdr.append(plbl)
        pbox.append(phdr)

        pdesc = Gtk.Label(label=pinfo["description"])
        pdesc.add_css_class("dim-label")
        pdesc.set_halign(Gtk.Align.START)
        pdesc.set_xalign(0.0)
        pdesc.set_wrap(True)
        pbox.append(pdesc)

        pbtn.set_child(pbox)
        pbtn.connect("clicked", lambda _b, k=pkey: _apply_all_tile_preset(k))
        tile_preset_cards.append(pbtn)
        tile_preset_meta.append((pbtn, pdesc, pinfo["description"]))

    main_box.append(_make_card_grid(tile_preset_cards))

    # 1c. Global Wallpaper Widget Style (Apply to All Widgets at Once)
    grp_gtile = Adw.PreferencesGroup()
    grp_gtile.set_margin_top(12)
    exp_gtile = Adw.ExpanderRow()
    exp_gtile.set_use_markup(False)
    exp_gtile.set_title("Global Widget Style (Apply to All Widgets)")
    exp_gtile.set_subtitle("Change colors, opacity, borders, radius, alignment, or layer on every wallpaper widget at once")
    set_row_icon(exp_gtile, "view-refresh-symbolic")

    gtile_sync = {"busy": False}
    gtile_cdlg = Gtk.ColorDialog()

    def _apply_all_tiles(key: str, val, debounced: bool = False, skip_round_radius: bool = False):
        if gtile_sync["busy"]:
            return
        tiles = app.cfg.get("desktop_tiles") or []
        if not tiles:
            app._show_toast("Add at least one wallpaper widget first")
            return
        for t in tiles:
            if skip_round_radius and str(t.get("shape", "")).lower() in ("circle", "pill"):
                continue
            t[key] = val
            if key == "show_title" and t.get("type") == "module" and isinstance(t.get("config"), dict):
                t["config"]["show_header"] = bool(val)
        canvas.refresh()
        _sync_quick_toolbar()
        _sync_global_tile_controls()
        _refresh_tile_rows_only()
        app.save_and_reload(debounced=debounced)

    def _on_gtile_bg_color(b, _p):
        if gtile_sync["busy"]:
            return
        tiles = app.cfg.get("desktop_tiles") or []
        if not tiles:
            app._show_toast("Add at least one wallpaper widget first")
            return
        hx = _rgba_obj_to_hex(b.get_rgba())
        for t in tiles:
            t["bg_color"] = hx
            t["use_accent_bg"] = False
        canvas.refresh()
        _sync_quick_toolbar()
        _sync_global_tile_controls()
        _refresh_tile_rows_only()
        app.save_and_reload(debounced=True)

    def _make_gtile_color_row(title: str, key: str, default_hex: str, on_cb=None) -> tuple[Adw.ActionRow, Gtk.ColorDialogButton]:
        r = Adw.ActionRow(title=title)
        cb = Gtk.ColorDialogButton.new(gtile_cdlg)
        cb.set_valign(Gtk.Align.CENTER)
        cb.set_rgba(_hex_to_rgba_obj(default_hex))
        if on_cb is not None:
            cb.connect("notify::rgba", on_cb)
        else:
            cb.connect("notify::rgba", lambda b, _p, k=key: _apply_all_tiles(k, _rgba_obj_to_hex(b.get_rgba()), debounced=True))
        r.add_suffix(cb)
        exp_gtile.add_row(r)
        return r, cb

    g_row_bg, g_cb_bg = _make_gtile_color_row("Background Color (All Widgets)", "bg_color", "#1a1b26", on_cb=_on_gtile_bg_color)
    g_row_fg, g_cb_fg = _make_gtile_color_row("Text Color (All Widgets)", "fg_color", "#eceff4")
    g_row_brd, g_cb_brd = _make_gtile_color_row("Border Color (All Widgets)", "border_color", "#ffffff")

    r_gop = Adw.ActionRow(title="Background Opacity (All Widgets)")
    gop_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    gop_box.set_valign(Gtk.Align.CENTER)
    g_sc_op = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
    g_sc_op.set_size_request(150, -1)
    g_sc_op.set_value(0.84)
    prevent_scroll_hijack(g_sc_op)
    g_lbl_op = Gtk.Label(label="84%")
    g_lbl_op.add_css_class("info-chip")
    g_lbl_op.set_width_chars(4)

    def _on_gop(sc):
        v = round(sc.get_value(), 2)
        g_lbl_op.set_text(f"{int(round(v * 100))}%")
        _apply_all_tiles("opacity", v, debounced=True)

    g_sc_op.connect("value-changed", _on_gop)
    gop_box.append(g_sc_op)
    gop_box.append(g_lbl_op)
    r_gop.add_suffix(gop_box)
    exp_gtile.add_row(r_gop)

    g_sp_rad = Adw.SpinRow.new_with_range(0, 48, 2)
    g_sp_rad.set_title("Corner Radius (px, rectangular shapes)")
    g_sp_rad.set_value(20)
    g_sp_rad.connect("notify::value", lambda sr, _p: _apply_all_tiles("border_radius", int(sr.get_value()), debounced=True, skip_round_radius=True))
    exp_gtile.add_row(g_sp_rad)

    g_sp_bw = Adw.SpinRow.new_with_range(0, 4, 1)
    g_sp_bw.set_title("Border Width (px, All Widgets)")
    g_sp_bw.set_value(1)
    g_sp_bw.connect("notify::value", lambda sr, _p: _apply_all_tiles("border_width", int(sr.get_value()), debounced=True))
    exp_gtile.add_row(g_sp_bw)

    r_gbop = Adw.ActionRow(title="Border Opacity (All Widgets)")
    gbop_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    gbop_box.set_valign(Gtk.Align.CENTER)
    g_sc_bop = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.02)
    g_sc_bop.set_size_request(150, -1)
    g_sc_bop.set_value(0.14)
    prevent_scroll_hijack(g_sc_bop)
    g_lbl_bop = Gtk.Label(label="14%")
    g_lbl_bop.add_css_class("info-chip")
    g_lbl_bop.set_width_chars(4)

    def _on_gbop(sc):
        v = round(sc.get_value(), 2)
        g_lbl_bop.set_text(f"{int(round(v * 100))}%")
        _apply_all_tiles("border_opacity", v, debounced=True)

    g_sc_bop.connect("value-changed", _on_gbop)
    gbop_box.append(g_sc_bop)
    gbop_box.append(g_lbl_bop)
    r_gbop.add_suffix(gbop_box)
    exp_gtile.add_row(r_gbop)

    g_align_vals = ["auto", "left", "center", "right"]
    g_combo_align = Adw.ComboRow(title="Text Alignment (All Widgets)")
    g_combo_align.set_model(Gtk.StringList.new(["Auto", "Left", "Center", "Right"]))
    g_combo_align.connect("notify::selected", lambda cr, _p: _apply_all_tiles("text_align", g_align_vals[cr.get_selected()]) if 0 <= cr.get_selected() < len(g_align_vals) else None)
    exp_gtile.add_row(g_combo_align)

    g_layer_vals = ["bottom", "background", "top", "overlay"]
    g_combo_layer = Adw.ComboRow(title="Layer Placement (All Widgets)")
    g_combo_layer.set_model(Gtk.StringList.new(["Under Apps (Desktop)", "Wallpaper Background", "Above Apps", "Overlay"]))
    g_combo_layer.connect("notify::selected", lambda cr, _p: _apply_all_tiles("layer", g_layer_vals[cr.get_selected()]) if 0 <= cr.get_selected() < len(g_layer_vals) else None)
    exp_gtile.add_row(g_combo_layer)

    g_sw_show_title = Adw.SwitchRow(title="Show Widget Titles (All Widgets)")
    g_sw_show_title.set_active(True)
    g_sw_show_title.connect("notify::active", lambda sr, _p: _apply_all_tiles("show_title", sr.get_active()))
    exp_gtile.add_row(g_sw_show_title)

    g_sw_sh = Adw.SwitchRow(title="Drop Shadow (All Widgets)")
    g_sw_sh.set_active(True)
    g_sw_sh.connect("notify::active", lambda sr, _p: _apply_all_tiles("shadow", sr.get_active()))
    exp_gtile.add_row(g_sw_sh)

    g_sw_sync_acc = Adw.SwitchRow(title="Sync Accent With App Theme (All Widgets)")
    g_sw_sync_acc.set_active(True)
    g_sw_sync_acc.connect("notify::active", lambda sr, _p: _apply_all_tiles("sync_accent", sr.get_active()))
    exp_gtile.add_row(g_sw_sync_acc)

    g_row_acc, g_cb_acc = _make_gtile_color_row("Custom Accent Color (All Widgets)", "custom_accent", "#3584e4")

    g_sw_acc = Adw.SwitchRow(title="Solid Accent Card Style (All Widgets)")
    g_sw_acc.set_active(False)
    g_sw_acc.connect("notify::active", lambda sr, _p: _apply_all_tiles("use_accent_bg", sr.get_active()))
    exp_gtile.add_row(g_sw_acc)

    g_sw_ct = Adw.SwitchRow(title="Click Through (All Widgets)")
    g_sw_ct.set_active(False)
    g_sw_ct.connect("notify::active", lambda sr, _p: _apply_all_tiles("click_through", sr.get_active()))
    exp_gtile.add_row(g_sw_ct)

    def _sync_global_tile_controls():
        tiles = app.cfg.get("desktop_tiles") or []
        exp_gtile.set_sensitive(bool(tiles))
        if not tiles:
            return
        ref = canvas.get_selected_tile() or tiles[0]
        gtile_sync["busy"] = True
        try:
            g_cb_bg.set_rgba(_hex_to_rgba_obj(ref.get("bg_color", "#1a1b26")))
            g_cb_fg.set_rgba(_hex_to_rgba_obj(ref.get("fg_color", "#eceff4")))
            g_cb_brd.set_rgba(_hex_to_rgba_obj(ref.get("border_color", "#ffffff")))
            g_cb_acc.set_rgba(_hex_to_rgba_obj(ref.get("custom_accent", "#3584e4")))
            op_val = max(0.0, min(1.0, float(ref.get("opacity", 0.86))))
            g_sc_op.set_value(op_val)
            g_lbl_op.set_text(f"{int(round(op_val * 100))}%")
            rad_val = max(0, min(48, int(ref.get("border_radius", 20))))
            g_sp_rad.set_value(rad_val)
            bw_val = max(0, min(4, int(ref.get("border_width", 1))))
            g_sp_bw.set_value(bw_val)
            bop_val = max(0.0, min(1.0, float(ref.get("border_opacity", 0.14))))
            g_sc_bop.set_value(bop_val)
            g_lbl_bop.set_text(f"{int(round(bop_val * 100))}%")
            cur_ta = str(ref.get("text_align", "auto")).lower()
            ta_idx = g_align_vals.index(cur_ta) if cur_ta in g_align_vals else 0
            if g_combo_align.get_selected() != ta_idx:
                g_combo_align.set_selected(ta_idx)
            cur_ly = str(ref.get("layer", "bottom")).lower()
            ly_idx = g_layer_vals.index(cur_ly) if cur_ly in g_layer_vals else 0
            if g_combo_layer.get_selected() != ly_idx:
                g_combo_layer.set_selected(ly_idx)
            g_sw_show_title.set_active(bool(ref.get("show_title", True)))
            g_sw_sh.set_active(bool(ref.get("shadow", True)))
            g_sw_sync_acc.set_active(bool(ref.get("sync_accent", True)))
            g_sw_acc.set_active(bool(ref.get("use_accent_bg", False)))
            g_sw_ct.set_active(bool(ref.get("click_through", False)))
        finally:
            gtile_sync["busy"] = False

        css_tile = analyze_custom_css_conflicts(app.cfg.get("custom_css", ""))["tile"]
        accent_bg = bool(ref.get("use_accent_bg", False))
        sync_acc = bool(ref.get("sync_accent", True))
        wop = float(ref.get("opacity", 0.86))
        bw = int(ref.get("border_width", 1))
        bop = float(ref.get("border_opacity", 0.14))

        set_row_conflict(
            g_row_acc,
            "",
            "Sync Accent With App Theme is enabled" if sync_acc else None,
        )

        set_row_conflict(
            g_sw_acc,
            "",
            "overridden by Custom CSS" if "use_accent_bg" in css_tile else None,
        )
        bg_lock = (
            "Solid Accent Card Style is enabled"
            if accent_bg
            else (
                "overridden by Custom CSS"
                if "bg_color" in css_tile
                else ("Background Opacity is 0%" if wop <= 0.0 else None)
            )
        )
        set_row_conflict(g_row_bg, "", bg_lock)
        set_row_conflict(
            g_row_fg,
            "",
            "Solid Accent Card Style is enabled"
            if accent_bg
            else ("overridden by Custom CSS" if "fg_color" in css_tile else None),
        )
        set_row_conflict(
            r_gop,
            "",
            "overridden by Custom CSS" if "opacity" in css_tile else None,
        )
        set_row_conflict(
            g_sp_rad,
            "",
            "overridden by Custom CSS" if "border_radius" in css_tile else None,
        )
        set_row_conflict(
            g_sp_bw,
            "",
            "overridden by Custom CSS" if "border_width" in css_tile else None,
        )
        set_row_conflict(
            r_gbop,
            "",
            "overridden by Custom CSS"
            if "border_opacity" in css_tile
            else ("Border Width is 0px" if bw == 0 else None),
        )
        set_row_conflict(
            g_row_brd,
            "",
            "overridden by Custom CSS"
            if "border_color" in css_tile
            else (
                "Border Width is 0px"
                if bw == 0
                else ("Border Opacity is 0%" if bop <= 0.0 else None)
            ),
        )
        set_row_conflict(
            g_sw_sh,
            "",
            "overridden by Custom CSS" if "shadow" in css_tile else None,
        )

    grp_gtile.add(exp_gtile)
    main_box.append(grp_gtile)

    # 2. Active Wallpaper Widgets List
    hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    hdr_row.append(_build_section_header("Your Wallpaper Widgets", "starred-symbolic"))
    sp = Gtk.Box()
    sp.set_hexpand(True)
    hdr_row.append(sp)

    btn_add_bar_mod = Gtk.Button(label="+ Any Bar Module")
    btn_add_bar_mod.add_css_class("filter-pill")
    btn_add_bar_mod.set_valign(Gtk.Align.END)
    btn_add_bar_mod.set_margin_bottom(8)
    btn_add_bar_mod.set_tooltip_text("Drop any built in bar module (Workspaces, Audio, Network, Quick Settings, Tray, etc.) onto your wallpaper")
    hdr_row.append(btn_add_bar_mod)

    btn_pack = Gtk.Button(label="Add Starter Set")
    btn_pack.add_css_class("suggested-action")
    btn_pack.add_css_class("pill")
    btn_pack.set_valign(Gtk.Align.END)
    btn_pack.set_margin_bottom(8)
    btn_pack.set_tooltip_text("Add a symmetrical 4 widget starter set (Clock, Weather, Terminal, System)")
    hdr_row.append(btn_pack)
    main_box.append(hdr_row)

    tiles_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    main_box.append(tiles_list_box)

    # 3. Quick Add Wallpaper Widget Templates
    main_box.append(_build_section_header("Add a Wallpaper Widget", "list-add-symbolic"))

    def _open_add_module_to_wallpaper_dialog():
        dlg = Adw.Dialog()
        dlg.set_title("Add Any Bar Module to Wallpaper")
        dlg.set_content_width(540)
        dlg.set_content_height(600)

        tb = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_margin_top(10)
        outer.set_margin_bottom(14)
        outer.set_margin_start(14)
        outer.set_margin_end(14)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search bar modules (e.g. workspaces, audio, tray, quick settings)…")
        search.set_hexpand(True)
        outer.append(search)

        sc = Gtk.ScrolledWindow()
        sc.set_vexpand(True)
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        sc.set_child(lb)
        outer.append(sc)

        def _spawn_bar_mod_tile(mtype: str, label: str):
            tiles = app.cfg.setdefault("desktop_tiles", [])
            px, py = _next_free_pos(tiles)
            new_t = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", "module", title=label)
            compact_mods = {
                "launcher", "audio", "network", "battery", "backlight", "bluetooth",
                "keyboard", "caffeine", "notifications", "power", "bar_settings",
                "tiles_toggle", "temperature", "disk", "quick_settings",
                "cpu_usage", "cpu_speed", "gpu_usage", "gpu_speed", "ram_usage",
            }
            if mtype in compact_mods:
                _apply_tile_shape(new_t, "square")
            else:
                _apply_tile_shape(new_t, "rectangle")
            new_t["layer"] = "bottom"
            new_t["free_pos"] = True
            new_t["pos_x"] = px
            new_t["pos_y"] = py
            new_t["config"] = {
                "module_type": mtype,
                "module_config": copy.deepcopy(MODULE_CATALOG[mtype]["defaults"]) if mtype in MODULE_CATALOG else {},
                "show_header": True,
                "orientation": "horizontal",
            }
            tiles.append(new_t)
            canvas.selected_tile_id = new_t["id"]
            app.save_and_reload(f"Added {label} to wallpaper")
            refresh_tiles_manage_page()
            dlg.close()

        rows: list[tuple[str, Adw.ActionRow]] = []
        for mtype, meta in MODULE_CATALOG.items():
            if mtype in ("separator", "spacer"):
                continue
            r = Adw.ActionRow()
            r.set_use_markup(False)
            r.set_title(meta["name"])
            r.set_subtitle(meta["description"])
            set_row_icon(r, meta["icon"])

            suf = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            suf.set_valign(Gtk.Align.CENTER)
            dep_warn = wm.get_missing_module_dep(mtype)
            if dep_warn:
                wchip = Gtk.Label(label=dep_warn)
                wchip.add_css_class("dep-warn-chip")
                suf.append(wchip)
            b_add = Gtk.Button(label="Add")
            b_add.add_css_class("filter-pill")
            b_add.connect("clicked", lambda _b, mt=mtype, nm=meta["name"]: _spawn_bar_mod_tile(mt, nm))
            suf.append(b_add)
            r.add_suffix(suf)
            lb.append(r)
            rows.append((f"{meta['name'].lower()} {meta['description'].lower()} {mtype.lower()}", r))

        for cw in app.cfg.get("custom_widgets") or []:
            mtype = f"custom:{cw['id']}"
            r = Adw.ActionRow()
            r.set_use_markup(False)
            r.set_title(f"{cw['name']} (Custom)")
            r.set_subtitle(cw.get("command") or cw.get("on_click") or "Custom widget")
            set_row_icon(r, cw.get("icon") or "utilities-terminal-symbolic")
            b_add = Gtk.Button(label="Add")
            b_add.add_css_class("filter-pill")
            b_add.set_valign(Gtk.Align.CENTER)
            b_add.connect("clicked", lambda _b, mt=mtype, nm=cw["name"]: _spawn_bar_mod_tile(mt, nm))
            r.add_suffix(b_add)
            lb.append(r)
            rows.append((f"{cw['name'].lower()} custom {str(cw.get('command', '')).lower()}", r))

        empty_row = Adw.ActionRow()
        empty_row.set_title("No matching modules")
        empty_row.set_subtitle("Try a different search term")
        empty_row.set_visible(False)
        lb.append(empty_row)

        def _on_search(entry: Gtk.SearchEntry):
            q = entry.get_text().strip().lower()
            tokens = q.split() if q else []
            any_vis = False
            for hay, r in rows:
                vis = (not tokens) or all(t in hay for t in tokens)
                r.set_visible(vis)
                if vis:
                    any_vis = True
            empty_row.set_visible(not any_vis)

        search.connect("search-changed", _on_search)
        tb.set_content(outer)
        dlg.set_child(tb)
        dlg.present(app.win)
        search.grab_focus()

    btn_add_bar_mod.connect("clicked", lambda _b: _open_add_module_to_wallpaper_dialog())

    def add_single_tile(ttype: str):
        if ttype == "module":
            _open_add_module_to_wallpaper_dialog()
            return
        tiles = app.cfg.setdefault("desktop_tiles", [])
        px, py = _next_free_pos(tiles)
        new_t = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", ttype)
        new_t["layer"] = "bottom"
        new_t["free_pos"] = True
        new_t["pos_x"] = px
        new_t["pos_y"] = py
        tiles.append(new_t)
        canvas.selected_tile_id = new_t["id"]
        app.save_and_reload(f"Added {new_t['title']} on wallpaper")
        refresh_tiles_manage_page()

    def add_starter_pack(_b):
        tiles = app.cfg.setdefault("desktop_tiles", [])
        existing_keys = {(t.get("type"), str(t.get("title") or "").strip().lower()) for t in tiles}

        starters = []
        if ("clock", "clock") not in existing_keys:
            t_clock = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", "clock", "Clock")
            _apply_tile_shape(t_clock, "rectangle")
            t_clock["pos_x"], t_clock["pos_y"] = 0.03, 0.12
            starters.append(t_clock)

        if ("weather", "weather") not in existing_keys:
            t_weather = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", "weather", "Weather")
            _apply_tile_shape(t_weather, "square")
            t_weather["pos_x"], t_weather["pos_y"] = 0.03, 0.34
            starters.append(t_weather)

        if ("shortcut", "terminal") not in existing_keys:
            t_term = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", "shortcut", "Terminal")
            _apply_tile_shape(t_term, "circle")
            t_term["pos_x"], t_term["pos_y"] = 0.16, 0.34
            t_term["use_accent_bg"] = True
            starters.append(t_term)

        if ("system", "system") not in existing_keys:
            t_sys = make_default_tile(f"tile-{uuid.uuid4().hex[:8]}", "system", "System")
            _apply_tile_shape(t_sys, "rectangle")
            t_sys["pos_x"], t_sys["pos_y"] = 0.03, 0.58
            starters.append(t_sys)

        if not starters:
            app._show_toast("Starter wallpaper widgets are already added")
            return

        tiles.extend(starters)
        canvas.selected_tile_id = starters[0]["id"]
        app.save_and_reload(f"Added {len(starters)} starter wallpaper widget{'s' if len(starters) != 1 else ''}")
        refresh_tiles_manage_page()

    btn_pack.connect("clicked", add_starter_pack)

    tpl_cards: list[Gtk.Widget] = []
    for ttype, meta in TILE_CATALOG.items():
        btn = Gtk.Button()
        btn.add_css_class("preset-card-btn")
        btn.set_hexpand(True)

        card_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ic = Gtk.Image.new_from_icon_name(meta["icon"])
        ic.add_css_class("category-icon")
        hdr.append(ic)
        lbl = Gtk.Label(label=meta["name"])
        lbl.add_css_class("heading")
        lbl.set_halign(Gtk.Align.START)
        hdr.append(lbl)
        card_box.append(hdr)

        desc = Gtk.Label(label=meta["description"])
        desc.add_css_class("dim-label")
        desc.set_halign(Gtk.Align.START)
        desc.set_xalign(0.0)
        desc.set_wrap(True)
        card_box.append(desc)

        btn.set_child(card_box)
        btn.connect("clicked", lambda _b, tt=ttype: add_single_tile(tt))
        tpl_cards.append(btn)

    main_box.append(_make_card_grid(tpl_cards))

    layer_short = {
        "bottom": "Under Apps",
        "background": "Wallpaper",
        "top": "Above Apps",
        "overlay": "Overlay",
    }

    def _refresh_tile_rows_only():
        tile_rows_by_id.clear()
        while child := tiles_list_box.get_first_child():
            tiles_list_box.remove(child)

        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")

        tiles = app.cfg.get("desktop_tiles") or []
        if not tiles:
            r = Adw.ActionRow()
            r.set_use_markup(False)
            r.set_title("No wallpaper widgets yet")
            r.set_subtitle("Click Add Starter Set or any widget card below, then drag it on the virtual screen")
            lb.append(r)
        else:
            for tile in tiles:
                meta = TILE_CATALOG.get(tile.get("type", "clock"), {"icon": "view-grid-symbolic"})
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(tile.get("title") or "Widget")
                r.set_subtitle(_format_tile_subtitle(tile))
                tile_rows_by_id[tile.get("id", "")] = r
                set_row_icon(r, meta["icon"])

                ctrl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                ctrl.set_valign(Gtk.Align.CENTER)

                b_pick = Gtk.Button(icon_name="find-location-symbolic")
                b_pick.add_css_class("flat")
                is_tile_enabled = bool(tile.get("enabled", True))
                b_pick.set_sensitive(is_tile_enabled)
                b_pick.set_tooltip_text(
                    "Select on virtual screen above"
                    if is_tile_enabled
                    else "Enable this widget to select it on the virtual screen"
                )
                b_pick.connect("clicked", lambda _b, tid=tile["id"]: canvas.select_tile(tid, notify=True))
                ctrl.append(b_pick)

                sw = Gtk.Switch()
                sw.set_active(bool(tile.get("enabled", True)))
                sw.set_valign(Gtk.Align.CENTER)
                sw.set_tooltip_text("Show or hide this wallpaper widget")

                def on_toggle(s, _p, t=tile, pick_btn=b_pick):
                    if app._syncing_ui:
                        return
                    enabled = s.get_active()
                    t["enabled"] = enabled
                    pick_btn.set_sensitive(enabled)
                    pick_btn.set_tooltip_text(
                        "Select on virtual screen above"
                        if enabled
                        else "Enable this widget to select it on the virtual screen"
                    )
                    canvas.refresh()
                    _sync_quick_toolbar()
                    app.save_and_reload()

                sw.connect("notify::active", on_toggle)

                b_edit = Gtk.Button(icon_name="document-edit-symbolic")
                b_edit.add_css_class("flat")
                b_edit.set_tooltip_text("Configure widget content, shape, workspace pin, and style")
                b_edit.connect("clicked", lambda _b, t=tile: _open_tile_designer_dialog(app, t, refresh_tiles_manage_page))

                b_dup = Gtk.Button(icon_name="edit-copy-symbolic")
                b_dup.add_css_class("flat")
                b_dup.set_tooltip_text("Duplicate widget")

                def on_dup(_b, t=tile):
                    dup = copy.deepcopy(t)
                    dup["id"] = f"tile-{uuid.uuid4().hex[:8]}"
                    dup["title"] = f"{t.get('title', 'Widget')} Copy"
                    dup["offset_x"] = int(t.get("offset_x", 24)) + 24
                    dup["offset_y"] = int(t.get("offset_y", 64)) + 24
                    if dup.get("free_pos", False):
                        dup["pos_x"] = round(min(0.95, float(t.get("pos_x", 0.04)) + 0.05), 4)
                        dup["pos_y"] = round(min(0.95, float(t.get("pos_y", 0.12)) + 0.05), 4)
                    app.cfg.setdefault("desktop_tiles", []).append(dup)
                    canvas.selected_tile_id = dup["id"]
                    app.save_and_reload("Duplicated wallpaper widget")
                    refresh_tiles_manage_page()

                b_dup.connect("clicked", on_dup)

                b_del = Gtk.Button(icon_name="user-trash-symbolic")
                b_del.add_css_class("flat")
                b_del.set_tooltip_text("Delete widget")

                def on_del(_b, tid=tile["id"]):
                    tlist = app.cfg.get("desktop_tiles") or []
                    removed_idx = next((i for i, x in enumerate(tlist) if x.get("id") == tid), None)
                    if removed_idx is None:
                        return
                    removed_tile = copy.deepcopy(tlist[removed_idx])
                    app.cfg["desktop_tiles"] = [x for x in tlist if x.get("id") != tid]
                    app.save_and_reload()
                    refresh_tiles_manage_page()

                    def _undo():
                        cur_tiles = app.cfg.setdefault("desktop_tiles", [])
                        if not any(x.get("id") == tid for x in cur_tiles):
                            cur_tiles.insert(min(removed_idx, len(cur_tiles)), removed_tile)
                        canvas.selected_tile_id = tid
                        app.save_and_reload(f"Restored {removed_tile.get('title', 'widget')}")
                        refresh_tiles_manage_page()

                    app._show_undo_toast(f"Deleted {removed_tile.get('title', 'wallpaper widget')}", _undo)

                b_del.connect("clicked", on_del)

                ctrl.append(sw)
                ctrl.append(b_edit)
                ctrl.append(b_dup)
                ctrl.append(b_del)
                r.add_suffix(ctrl)
                lb.append(r)

        tiles_list_box.append(lb)

    def refresh_tiles_manage_page():
        with app.syncing_ui():
            sw_all_tiles.set_active(bool(app.cfg.get("tiles_visible", True)))
        tiles = app.cfg.get("desktop_tiles") or []
        css_global = analyze_custom_css_conflicts(app.cfg.get("custom_css", ""))["global"]
        preset_lock = (
            "add a wallpaper widget first"
            if not tiles
            else ("overridden by Custom CSS" if "tile_presets" in css_global else None)
        )
        for pbtn, pdesc, base_desc in tile_preset_meta:
            set_card_conflict(pbtn, pdesc, base_desc, preset_lock)
        canvas.refresh()
        _sync_quick_toolbar()
        _sync_global_tile_controls()
        _refresh_tile_rows_only()

    app.refresh_tiles_manage_page = refresh_tiles_manage_page
    refresh_tiles_manage_page()
    return scrolled


# ── Settings Page ─────────────────────────────────────────────────────────────


def _build_settings_page(app) -> Gtk.ScrolledWindow:
    scrolled, main_box = _make_page_scaffold("settings")

    main_box.append(_build_section_header("General & Startup", "preferences-system-symbolic"))
    grp_gen = Adw.PreferencesGroup()

    theme_keys = ["default", "ryzen", "geforce", "intel", "arch", "saints", "noctua"]
    theme_labels = [
        "Adwaita Default",
        "Ryzen Red",
        "DLSS Green",
        "14nm+++ Blue",
        "Archbtw Blue",
        "Saints Purple",
        "Noctua Brown",
    ]
    row_theme = Adw.ComboRow()
    row_theme.set_title("Accent Color")
    row_theme.set_subtitle("Accent palette used across the studio and synced bars or wallpaper widgets")
    set_row_icon(row_theme, "preferences-desktop-appearance-symbolic")
    row_theme.set_model(Gtk.StringList.new(theme_labels))
    cur_theme = (app.cfg.get("ui") or {}).get("theme", "default")
    row_theme.set_selected(theme_keys.index(cur_theme) if cur_theme in theme_keys else 0)
    app.setting_theme_row = row_theme
    app.setting_theme_keys = theme_keys

    def on_theme_combo_changed(cr, _spec):
        if app._syncing_ui:
            return
        idx = cr.get_selected()
        if 0 <= idx < len(theme_keys):
            action = app.lookup_action("theme-color")
            if action:
                app.on_theme_color_changed(action, GLib.Variant.new_string(theme_keys[idx]))

    row_theme.connect("notify::selected", on_theme_combo_changed)
    btn_reset_theme = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_theme.add_css_class("flat")
    btn_reset_theme.set_tooltip_text("Reset accent color to default")
    btn_reset_theme.set_valign(Gtk.Align.CENTER)
    btn_reset_theme.connect("clicked", lambda _b: row_theme.set_selected(0))
    row_theme.add_suffix(btn_reset_theme)
    grp_gen.add(row_theme)

    sw_auto = Adw.SwitchRow()
    sw_auto.set_title("Start Bar Automatically on Login")
    sw_auto.set_subtitle("Creates an XDG autostart entry for bar-gtk")
    set_row_icon(sw_auto, "system-run-symbolic")
    sw_auto.set_active(config_mod.is_autostart_enabled())
    app.setting_autostart_switch = sw_auto

    def on_auto_toggled(sr, _s):
        if app._syncing_ui:
            return
        active = sr.get_active()
        ok, err = config_mod.set_autostart_enabled(active)
        if not ok:
            with app.syncing_ui():
                sr.set_active(not active)
            app._show_toast(f"Autostart update failed: {err}")
            return
        app.cfg["autostart"] = active
        app.save_config_only()
        app._show_toast("Autostart enabled" if active else "Autostart disabled")

    sw_auto.connect("notify::active", on_auto_toggled)
    grp_gen.add(sw_auto)

    # Export / Import Config
    row_backup = Adw.ActionRow()
    row_backup.set_title("Configuration Backup")
    row_backup.set_subtitle("Export or import your full bar-gtk JSON config")
    set_row_icon(row_backup, "document-save-symbolic")

    b_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    b_box.set_valign(Gtk.Align.CENTER)
    btn_exp = Gtk.Button(label="Export")
    btn_exp.add_css_class("filter-pill")
    btn_imp = Gtk.Button(label="Import")
    btn_imp.add_css_class("filter-pill")
    btn_exp.connect("clicked", lambda _b: app.on_export_config())
    btn_imp.connect("clicked", lambda _b: app.on_import_config())
    b_box.append(btn_exp)
    b_box.append(btn_imp)
    row_backup.add_suffix(b_box)
    grp_gen.add(row_backup)

    main_box.append(grp_gen)

    # About Section
    main_box.append(_build_section_header("About", "help-about-symbolic"))
    group_about = Adw.PreferencesGroup()

    row_version = Adw.ActionRow()
    row_version.set_title("Version")
    row_version.set_subtitle(APP_VER)
    set_row_icon(row_version, "dialog-information-symbolic")
    group_about.add(row_version)

    row_author = Adw.ActionRow()
    row_author.set_title("Developer")
    row_author.set_subtitle("Marley (marleylinux)")
    set_row_icon(row_author, "user-info-symbolic")
    group_about.add(row_author)

    row_repo = Adw.ActionRow()
    row_repo.set_use_markup(False)
    row_repo.set_title("Repository")
    row_repo.set_subtitle(REPO_URL)
    set_row_icon(row_repo, "network-server-symbolic")

    btn_link = Gtk.Button(icon_name="document-open-symbolic")
    btn_link.add_css_class("flat")
    btn_link.set_tooltip_text("Open GitHub Repo")
    btn_link.set_valign(Gtk.Align.CENTER)

    def on_open_repo(_b):
        launcher = Gtk.UriLauncher(uri=REPO_URL)
        launcher.launch(app.win, None, None)

    btn_link.connect("clicked", on_open_repo)
    row_repo.add_suffix(btn_link)
    group_about.add(row_repo)

    main_box.append(group_about)

    # Factory Reset
    btn_reset = Gtk.Button()
    btn_reset.set_tooltip_text("Wipe saved settings and restore defaults")
    btn_reset.add_css_class("destructive-action")
    btn_reset.add_css_class("pill")
    btn_reset.set_margin_top(24)
    btn_reset.set_margin_bottom(16)
    btn_reset.set_halign(Gtk.Align.CENTER)

    btn_reset_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_reset_content.append(Gtk.Image.new_from_icon_name("edit-clear-all-symbolic"))
    btn_reset_content.append(Gtk.Label(label="Factory Reset"))
    btn_reset.set_child(btn_reset_content)
    btn_reset.connect("clicked", app.on_factory_reset_clicked)
    main_box.append(btn_reset)

    return scrolled
