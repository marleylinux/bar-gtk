"""Reusable UI components for bar-gtk."""
import re

from gi.repository import Adw, Gio, GLib, Gtk, Pango


def set_row_conflict(row, base_subtitle: str, lock_reason: str | None) -> None:
    """Grey out a conflicting row and append a bold red lock reason like ryzenadj-gtk."""
    if not hasattr(row, "_conflict_base_title"):
        row._conflict_base_title = row.get_title() or ""
    base_title = row._conflict_base_title
    if lock_reason:
        row.set_sensitive(False)
        if hasattr(row, "set_use_markup") and hasattr(row, "set_subtitle"):
            row.set_use_markup(True)
            row.set_title(GLib.markup_escape_text(base_title))
            esc_sub = GLib.markup_escape_text(base_subtitle)
            esc_reason = GLib.markup_escape_text(lock_reason)
            prefix = f"{esc_sub} " if esc_sub else ""
            row.set_subtitle(
                f"{prefix}<span color='#e01b24' weight='bold' size='small'>(Locked: {esc_reason})</span>"
            )
        elif hasattr(row, "set_use_markup"):
            row.set_use_markup(True)
            esc_title = GLib.markup_escape_text(base_title)
            esc_reason = GLib.markup_escape_text(lock_reason)
            row.set_title(
                f"{esc_title} <span color='#e01b24' weight='bold' size='small'>(Locked: {esc_reason})</span>"
            )
        row.set_tooltip_text(f"Locked: {lock_reason}")
    else:
        row.set_sensitive(True)
        if hasattr(row, "set_use_markup") and hasattr(row, "set_subtitle"):
            row.set_use_markup(False)
            row.set_title(base_title)
            row.set_subtitle(base_subtitle)
        elif hasattr(row, "set_use_markup"):
            row.set_use_markup(False)
            row.set_title(base_title)
        row.set_tooltip_text(None)


def set_card_conflict(btn: Gtk.Button, desc_lbl: Gtk.Label, base_desc: str, lock_reason: str | None) -> None:
    """Grey out a conflicting preset/scheme card and annotate its description like ryzenadj-gtk."""
    if lock_reason:
        btn.set_sensitive(False)
        esc_desc = GLib.markup_escape_text(base_desc)
        esc_reason = GLib.markup_escape_text(lock_reason)
        desc_lbl.set_markup(
            f"{esc_desc} <span color='#e01b24' weight='bold' size='small'>(Locked: {esc_reason})</span>"
        )
        btn.set_tooltip_text(f"Locked: {lock_reason}")
    else:
        btn.set_sensitive(True)
        desc_lbl.set_use_markup(False)
        desc_lbl.set_text(base_desc)
        btn.set_tooltip_text(None)


def set_row_icon(row, icon_name: str) -> None:
    """Attach a prefix icon to an Adw row using modern add_prefix API."""
    if not icon_name:
        return
    img = Gtk.Image.new_from_icon_name(icon_name)
    img.set_valign(Gtk.Align.CENTER)
    row.add_prefix(img)


def _build_section_header(title: str, icon_name: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    box.add_css_class("section-title-box")

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class("category-icon")
    box.append(icon)

    label = Gtk.Label(label=title)
    label.add_css_class("section-title-label")
    box.append(label)

    return box


def _build_monitor_card(
    label: str,
    unit: str,
    icon_name: str,
    initial_value: str = "...",
    tag_text: str | None = None,
    tag_class: str | None = None,
) -> Gtk.Box:
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    card.add_css_class("monitor-card")
    card.set_hexpand(True)

    top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    top_row.set_hexpand(True)

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class("monitor-icon")
    top_row.append(icon)

    name_lbl = Gtk.Label(label=label)
    name_lbl.add_css_class("monitor-name-label")
    name_lbl.set_halign(Gtk.Align.START)
    name_lbl.set_hexpand(True)
    top_row.append(name_lbl)

    if tag_text and tag_class:
        tag_lbl = Gtk.Label(label=tag_text)
        tag_lbl.add_css_class("monitor-tag-badge")
        tag_lbl.add_css_class(tag_class)
        tag_lbl.set_halign(Gtk.Align.END)
        top_row.append(tag_lbl)

    card.append(top_row)

    val_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    val_row.set_halign(Gtk.Align.START)
    val_row.set_margin_top(8)

    val_lbl = Gtk.Label(label=initial_value)
    val_lbl.add_css_class("monitor-value-label")
    val_lbl.set_ellipsize(Pango.EllipsizeMode.END)
    val_lbl.set_halign(Gtk.Align.START)
    val_row.append(val_lbl)

    unit_lbl = None
    if unit:
        unit_lbl = Gtk.Label(label=unit)
        unit_lbl.add_css_class("monitor-unit-label")
        unit_lbl.set_valign(Gtk.Align.END)
        unit_lbl.set_margin_bottom(6)
        val_row.append(unit_lbl)
    card.append(val_row)

    card._val_lbl = val_lbl
    card._unit_lbl = unit_lbl
    return card


def prevent_scroll_hijack(scale: Gtk.Scale) -> None:
    """Disable Gtk.Scale wheel scrolling so page scrolling passes cleanly to Gtk.ScrolledWindow."""
    disabled = False
    controllers = scale.observe_controllers()
    if controllers is not None:
        for i in range(controllers.get_n_items()):
            ctrl = controllers.get_item(i)
            if isinstance(ctrl, Gtk.EventControllerScroll):
                ctrl.set_propagation_phase(Gtk.PropagationPhase.NONE)
                disabled = True
        del controllers
    if not disabled:
        ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctrl.connect("scroll", lambda *_args: True)
        scale.add_controller(ctrl)


def _parse_ws_tokens(raw: str | None) -> list[str]:
    txt = str(raw or "").strip()
    if not txt or txt.lower() in ("all", "*"):
        return []
    out: list[str] = []
    for tok in txt.replace(",", " ").split():
        t = tok.strip()
        if t and t not in out:
            out.append(t)
    return out


def build_workspace_picker_row(
    app,
    title: str = "Pin to Workspaces",
    initial_ws: str = "",
    on_changed=None,
) -> Adw.ActionRow:
    """Visual workspace toggle pill picker populated from detected Wayland workspaces."""
    row = Adw.ActionRow()
    row.set_use_markup(False)
    row.set_title(title)
    row.set_subtitle("Show on all workspaces or select specific workspaces")
    set_row_icon(row, "view-paged-symbolic")

    pills_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    pills_box.set_valign(Gtk.Align.CENTER)
    pills_box.set_halign(Gtk.Align.END)
    row.add_suffix(pills_box)

    state = {
        "selected": set(_parse_ws_tokens(initial_ws)),
        "syncing": False,
        "extra_count": 0,
        "buttons": {},
        "btn_all": None,
    }

    def _collect_ws_choices() -> list[tuple[str, str]]:
        """Collect exact detected/configured WM workspaces plus any pinned values and user added extras."""
        seen: list[tuple[str, str]] = []
        seen_ids: set[str] = set()

        detected = getattr(app, "detected_workspaces", None) or []
        for ws in detected:
            wid = str(ws.get("id") or "").strip()
            wname = str(ws.get("name") or wid).strip()
            if wid and wid not in seen_ids:
                seen_ids.add(wid)
                seen.append((wid, wname))

        # Only fall back to 1..3 if no WM workspaces were detected at all
        if not seen:
            for n in range(1, 4):
                ns = str(n)
                seen_ids.add(ns)
                seen.append((ns, ns))

        # Add extra numbered workspaces only when the user explicitly clicks +
        if state["extra_count"] > 0:
            numeric_ids = [int(i) for i in seen_ids if i.isdigit()]
            next_num = (max(numeric_ids) + 1) if numeric_ids else 1
            for _ in range(state["extra_count"]):
                while str(next_num) in seen_ids:
                    next_num += 1
                if next_num > 10:
                    break
                ns = str(next_num)
                seen_ids.add(ns)
                seen.append((ns, ns))
                next_num += 1

        # Keep any already pinned custom/named workspace visible
        for pinned in sorted(state["selected"]):
            if pinned not in seen_ids:
                seen_ids.add(pinned)
                seen.append((pinned, pinned))

        def _sort_key(item: tuple[str, str]):
            k = item[0]
            return (0, int(k), "") if k.isdigit() else (1, 0, k.lower())

        seen.sort(key=_sort_key)
        return seen

    def _format_selected() -> str:
        if not state["selected"]:
            return ""
        ordered = sorted(state["selected"], key=lambda k: (0, int(k), "") if k.isdigit() else (1, 0, k.lower()))
        return ", ".join(ordered)

    def _update_subtitle():
        if not state["selected"]:
            row.set_subtitle("Shown on all workspaces")
        else:
            row.set_subtitle(f"Pinned to workspace {_format_selected()}")

    def _rebuild_pills():
        state["syncing"] = True
        try:
            while child := pills_box.get_first_child():
                pills_box.remove(child)
            state["buttons"].clear()

            btn_all = Gtk.ToggleButton(label="All")
            btn_all.add_css_class("ws-pin-pill")
            btn_all.set_hexpand(False)
            btn_all.set_active(not state["selected"])
            btn_all.set_tooltip_text("Show on every workspace")
            btn_all.connect("toggled", _on_all_toggled)
            state["btn_all"] = btn_all
            pills_box.append(btn_all)

            choices = _collect_ws_choices()
            for wid, wlabel in choices:
                b = Gtk.ToggleButton(label=wlabel)
                b.add_css_class("ws-pin-pill")
                b.set_hexpand(False)
                b.set_active(wid in state["selected"])
                b.set_tooltip_text(f"Pin to workspace {wlabel}")
                b.connect("toggled", _on_ws_toggled, wid)
                state["buttons"][wid] = b
                pills_box.append(b)

            # Show a small + button if fewer than 10 numbered workspaces are shown
            num_shown = sum(1 for wid, _ in choices if wid.isdigit())
            if num_shown < 10:
                b_more = Gtk.Button(label="+")
                b_more.add_css_class("ws-pin-pill")
                b_more.set_hexpand(False)
                b_more.set_tooltip_text("Add another workspace number")
                b_more.connect("clicked", _on_more_clicked)
                pills_box.append(b_more)

            _update_subtitle()
        finally:
            state["syncing"] = False

    def _on_all_toggled(btn: Gtk.ToggleButton):
        if state["syncing"]:
            return
        state["syncing"] = True
        try:
            if btn.get_active():
                state["selected"].clear()
                for b in state["buttons"].values():
                    b.set_active(False)
            elif not state["selected"]:
                # Keep All active if nothing else is chosen
                btn.set_active(True)
                return
            _update_subtitle()
        finally:
            state["syncing"] = False
        if on_changed:
            on_changed(_format_selected())

    def _on_ws_toggled(btn: Gtk.ToggleButton, wid: str):
        if state["syncing"]:
            return
        state["syncing"] = True
        try:
            if btn.get_active():
                state["selected"].add(wid)
            else:
                state["selected"].discard(wid)
            if state["btn_all"] is not None:
                state["btn_all"].set_active(not state["selected"])
            _update_subtitle()
        finally:
            state["syncing"] = False
        if on_changed:
            on_changed(_format_selected())

    def _on_more_clicked(_b):
        state["extra_count"] = min(10, state["extra_count"] + 1)
        _rebuild_pills()

    def get_workspaces_string() -> str:
        return _format_selected()

    def set_workspaces_string(ws_str: str) -> None:
        new_set = set(_parse_ws_tokens(ws_str))
        state["selected"] = new_set
        _rebuild_pills()

    _rebuild_pills()
    row.get_workspaces_string = get_workspaces_string
    row.set_workspaces_string = set_workspaces_string
    row.refresh_workspaces = _rebuild_pills
    return row


def build_icon_picker_row(
    title: str,
    initial_icon: str,
    icon_choices: list[str],
    on_changed=None,
) -> Adw.ExpanderRow:
    """Visual icon picker expander showing live chosen icon, clickable grid, and custom name fallback."""
    cur_icon = str(initial_icon or "starred-symbolic").strip() or "starred-symbolic"

    exp = Adw.ExpanderRow()
    exp.set_use_markup(False)
    exp.set_title(title)
    exp.set_subtitle(cur_icon)

    preview_img = Gtk.Image.new_from_icon_name(cur_icon)
    preview_img.set_pixel_size(20)
    preview_img.set_valign(Gtk.Align.CENTER)
    exp.add_prefix(preview_img)

    state = {"icon": cur_icon, "syncing": False}

    e_custom = Adw.EntryRow(title="Custom Icon Name (optional)")
    e_custom.set_text(cur_icon)

    def _apply_icon(name: str, from_entry: bool = False):
        clean = str(name or "").strip()
        state["icon"] = clean
        preview_img.set_from_icon_name(clean or "starred-symbolic")
        exp.set_subtitle(clean or "No icon")
        if not from_entry:
            state["syncing"] = True
            try:
                if e_custom.get_text() != clean:
                    e_custom.set_text(clean)
            finally:
                state["syncing"] = False
        if on_changed:
            on_changed(clean)

    flow_row = Adw.PreferencesRow()
    flow_row.set_activatable(False)
    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.set_max_children_per_line(8)
    flow.set_column_spacing(4)
    flow.set_row_spacing(4)
    flow.set_margin_top(8)
    flow.set_margin_bottom(8)
    flow.set_margin_start(10)
    flow.set_margin_end(10)

    for ic_name in icon_choices:
        ib = Gtk.Button(icon_name=ic_name)
        ib.add_css_class("flat")
        ib.set_tooltip_text(ic_name)
        ib.connect("clicked", lambda _b, n=ic_name: _apply_icon(n, from_entry=False))
        flow.append(ib)

    flow_row.set_child(flow)
    exp.add_row(flow_row)

    def _on_entry_changed(er, _p):
        if state["syncing"]:
            return
        _apply_icon(er.get_text(), from_entry=True)

    e_custom.connect("notify::text", _on_entry_changed)
    exp.add_row(e_custom)

    exp.get_icon_name_value = lambda: state["icon"]
    exp.set_icon_name_value = lambda n: _apply_icon(n, from_entry=False)
    return exp


def _clean_desktop_command(cmd: str) -> str:
    """Strip freedesktop Exec field codes (%u, %U, %f, %F, %i, %c, %k) cleanly."""
    cleaned = re.sub(r"\s+%[fFuUdDnNickvm]", "", str(cmd or ""))
    return " ".join(cleaned.split()).strip()


def open_app_picker_dialog(parent_win, on_picked) -> None:
    """Open a searchable picker of installed desktop apps via Gio.AppInfo."""
    dlg = Adw.Dialog()
    dlg.set_title("Choose an Installed App")
    dlg.set_content_width(440)
    dlg.set_content_height(520)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_margin_top(10)
    outer.set_margin_bottom(14)
    outer.set_margin_start(14)
    outer.set_margin_end(14)

    search = Gtk.SearchEntry()
    search.set_placeholder_text("Search installed apps…")
    search.set_hexpand(True)
    outer.append(search)

    sc = Gtk.ScrolledWindow()
    sc.set_vexpand(True)
    lb = Gtk.ListBox()
    lb.set_selection_mode(Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    sc.set_child(lb)
    outer.append(sc)

    apps_data: list[tuple[str, str, str, object]] = []
    seen_names: set[str] = set()
    try:
        for info in Gio.AppInfo.get_all():
            if not info.should_show():
                continue
            name = (info.get_display_name() or info.get_name() or "").strip()
            cmd = _clean_desktop_command(info.get_commandline() or info.get_executable() or "")
            if not name or not cmd or name.lower() in seen_names:
                continue
            seen_names.add(name.lower())
            gicon = info.get_icon()
            icon_name = ""
            if isinstance(gicon, Gio.ThemedIcon):
                names = gicon.get_names()
                icon_name = names[0] if names else ""
            apps_data.append((name, cmd, icon_name, gicon))
    except Exception:
        pass
    apps_data.sort(key=lambda x: x[0].lower())

    rows: list[tuple[str, Adw.ActionRow]] = []
    for name, cmd, icon_name, gicon in apps_data:
        r = Adw.ActionRow()
        r.set_use_markup(False)
        r.set_title(name)
        r.set_subtitle(cmd)
        r.set_activatable(True)
        if gicon is not None:
            img = Gtk.Image.new_from_gicon(gicon)
            img.set_pixel_size(22)
            img.set_valign(Gtk.Align.CENTER)
            r.add_prefix(img)
        else:
            set_row_icon(r, "application-x-executable-symbolic")

        def _pick(_row, n=name, c=cmd, ic=icon_name):
            on_picked(n, c, ic)
            dlg.close()

        r.connect("activated", _pick)
        lb.append(r)
        rows.append((f"{name.lower()} {cmd.lower()}", r))

    empty_row = Adw.ActionRow()
    empty_row.set_title("No matching apps")
    empty_row.set_subtitle("Try a different search term")
    empty_row.set_visible(not rows)
    lb.append(empty_row)

    def _on_search(entry: Gtk.SearchEntry):
        q = entry.get_text().strip().lower()
        any_vis = False
        for hay, r in rows:
            vis = (not q) or (q in hay)
            r.set_visible(vis)
            if vis:
                any_vis = True
        empty_row.set_visible(not any_vis)

    search.connect("search-changed", _on_search)

    toolbar.set_content(outer)
    dlg.set_child(toolbar)
    dlg.present(parent_win)
    search.grab_focus()
