"""StatusNotifierItem (SNI) system tray host and DBusMenu backend via Gio.DBus."""
import logging
import os
import re

from gi.repository import Gdk, Gio, GLib, Gtk

log = logging.getLogger(__name__)

WATCHER_BUS = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
ITEM_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"

WATCHER_XML = """
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem">
      <arg type="s" name="service" direction="in"/>
    </method>
    <method name="RegisterStatusNotifierHost">
      <arg type="s" name="service" direction="in"/>
    </method>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
    <signal name="StatusNotifierItemRegistered">
      <arg type="s" name="service"/>
    </signal>
    <signal name="StatusNotifierItemUnregistered">
      <arg type="s" name="service"/>
    </signal>
    <signal name="StatusNotifierHostRegistered"/>
  </interface>
</node>
"""


def _split_service_and_path(entry: str) -> tuple[str, str]:
    s = str(entry or "").strip()
    if "/" in s:
        idx = s.index("/")
        return s[:idx], s[idx:]
    return s, "/StatusNotifierItem"


def _unescape_menu_label(raw: str) -> str:
    """Strip GTK/DBusMenu mnemonic underscores while preserving escaped double underscores."""
    return re.sub(r"_(.)", r"\1", str(raw or ""))


def pixmap_to_texture(pixmaps: list, target_size: int = 18, monochrome: bool = False) -> Gdk.Texture | None:
    """Convert SNI ARGB32 network byte order pixmap list to a modern Gdk.MemoryTexture."""
    valid = []
    for p in pixmaps or []:
        try:
            w, h, raw = int(p[0]), int(p[1]), bytes(p[2])
            if w > 0 and h > 0 and len(raw) == w * h * 4:
                valid.append((w, h, raw))
        except Exception:
            continue
    if not valid:
        return None

    # Pick smallest pixmap >= target_size, or largest available
    ge = [v for v in valid if v[0] >= target_size]
    w, h, argb = min(ge, key=lambda v: v[0]) if ge else max(valid, key=lambda v: v[0])

    rgba = bytearray(len(argb))
    rgba[0::4] = argb[1::4]
    rgba[1::4] = argb[2::4]
    rgba[2::4] = argb[3::4]
    rgba[3::4] = argb[0::4]

    if monochrome:
        for i in range(0, len(rgba), 4):
            a = rgba[i + 3]
            if a == 0:
                continue
            lum = (77 * rgba[i] + 150 * rgba[i + 1] + 29 * rgba[i + 2]) >> 8
            # Boost slightly so dark icons remain visible on dark or translucent bars
            val = min(255, int(lum * 0.85 + 38))
            rgba[i] = val
            rgba[i + 1] = val
            rgba[i + 2] = val

    gbytes = GLib.Bytes.new(bytes(rgba))
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, gbytes, w * 4)


_ICON_FILE_CACHE: dict[tuple[str, str], str | None] = {}
_SKIP_WALK_ROOTS = {"/", "/usr", "/usr/share", "/usr/share/icons", "/usr/local/share/icons", "/usr/share/pixmaps"}


def _find_icon_file(theme_path: str, icon_name: str) -> str | None:
    if not icon_name:
        return None
    if os.path.isfile(icon_name):
        return icon_name
    if not theme_path or not os.path.isdir(theme_path):
        return None
    cache_key = (theme_path, icon_name)
    if cache_key in _ICON_FILE_CACHE:
        return _ICON_FILE_CACHE[cache_key]

    def _cache(val: str | None) -> str | None:
        if len(_ICON_FILE_CACHE) >= 256:
            _ICON_FILE_CACHE.clear()
        _ICON_FILE_CACHE[cache_key] = val
        return val

    exts = ("", ".svg", ".png", ".xpm")
    for ext in exts:
        cand = os.path.join(theme_path, f"{icon_name}{ext}")
        if os.path.isfile(cand):
            return _cache(cand)

    norm_theme = os.path.normpath(theme_path)
    if norm_theme in _SKIP_WALK_ROOTS:
        return _cache(None)

    # Search nested XDG icon theme trees (e.g. hicolor/scalable/apps, hicolor/22x22/apps), bounded to depth 3
    targets = {f"{icon_name}{ext}" for ext in exts}
    best: tuple[int, str] | None = None
    base_depth = norm_theme.count(os.sep)
    for root, dirs, files in os.walk(norm_theme):
        if root.count(os.sep) - base_depth >= 3:
            dirs.clear()
        for fname in files:
            if fname in targets:
                full = os.path.join(root, fname)
                score = 1000 if fname.endswith(".svg") else 100
                if best is None or score > best[0]:
                    best = (score, full)
                    if score >= 1000:
                        return _cache(full)
    return _cache(best[1] if best else None)


def _icon_is_panel_or_symbolic(icon_theme: Gtk.IconTheme, icon_name: str, size: int = 24) -> bool:
    if icon_name.endswith("-symbolic") or icon_name.endswith("_mono") or icon_name.endswith("-mono"):
        return True
    try:
        info = icon_theme.lookup_icon(icon_name, None, size, 1, Gtk.TextDirection.NONE, Gtk.IconLookupFlags(0))
        gfile = info.get_file() if info else None
        path = gfile.get_path() if gfile else ""
        if path and ("/panel/" in path or "-symbolic." in path):
            return True
    except Exception:
        pass
    return False


def _color_icon_candidates(icon_name: str, item_id: str) -> list[str]:
    """Generate full color icon name candidates when an app sends a monochrome panel icon."""
    cands: list[str] = []

    def _add(c: str) -> None:
        c = c.strip()
        if c and c not in cands:
            cands.append(c)

    low = icon_name.lower()
    if low.startswith("nm-device-wired") or low.startswith("nm-wired"):
        _add("network-wired")
    elif low.startswith("nm-signal") or low.startswith("nm-device-wireless") or low.startswith("nm-wifi"):
        _add("network-wireless")
    elif low.startswith("nm-no-connection") or low.startswith("nm-offline"):
        _add("network-offline")
    elif low.startswith("nm-vpn"):
        _add("network-vpn")

    stripped = icon_name
    for suffix in ("-symbolic", "_tray_mono", "-tray-mono", "_mono", "-mono", "_tray", "-tray", "-panel", "_panel"):
        if stripped.lower().endswith(suffix):
            stripped = stripped[: -len(suffix)]
            _add(stripped)
    _add(stripped)

    if item_id:
        _add(item_id)
        _add(item_id.lower())
        if "-" in item_id:
            _add(item_id.split("-", 1)[0].lower())
    return cands


class TrayItemData:
    """Cached state for one StatusNotifierItem."""

    def __init__(self, key: str, bus_name: str, obj_path: str):
        self.key = key
        self.bus_name = bus_name
        self.obj_path = obj_path
        self.item_id = ""
        self.title = ""
        self.tooltip = ""
        self.status = "Active"
        self.icon_name = ""
        self.icon_theme_path = ""
        self.icon_pixmap: list = []
        self.attention_icon_name = ""
        self.attention_icon_pixmap: list = []
        self.item_is_menu = False
        self.menu_path = ""
        self.loaded = False
        self.signal_sub_id: int | None = None

    def get_tooltip_text(self) -> str:
        return self.tooltip or self.title or self.item_id or self.bus_name

    def build_icon_widget(self, size: int = 18, monochrome: bool = False) -> Gtk.Image:
        img = Gtk.Image()
        img.set_pixel_size(size)
        if monochrome:
            img.add_css_class("bar-tray-mono")

        use_attn = self.status == "NeedsAttention"
        name = (self.attention_icon_name if use_attn else "") or self.icon_name
        pix = (self.attention_icon_pixmap if use_attn else []) or self.icon_pixmap

        display = Gdk.Display.get_default()
        icon_theme = Gtk.IconTheme.get_for_display(display) if display else None

        # 1. Monochrome mode: prefer symbolic or panel icon variant
        if name and monochrome and icon_theme:
            sym = name if name.endswith("-symbolic") else f"{name}-symbolic"
            if icon_theme.has_icon(sym):
                img.set_from_icon_name(sym)
                return img

        # 2. Custom IconThemePath (check before system theme so dynamic badge icons are not shadowed)
        if name:
            fpath = _find_icon_file(self.icon_theme_path, name)
            if fpath:
                if monochrome:
                    try:
                        tex = Gdk.Texture.new_from_filename(fpath)
                        img.set_from_paintable(tex)
                        return img
                    except Exception:
                        pass
                img.set_from_file(fpath)
                return img

        # 3. Colored mode: if the app sent a monochrome panel/symbolic icon, resolve full color app icon first
        if name and not monochrome and icon_theme:
            if not icon_theme.has_icon(name) or _icon_is_panel_or_symbolic(icon_theme, name, size):
                for cand in _color_icon_candidates(name, self.item_id):
                    if icon_theme.has_icon(cand) and not _icon_is_panel_or_symbolic(icon_theme, cand, size):
                        img.set_from_icon_name(cand)
                        return img

        # 4. Try named icon in system icon theme
        if name and icon_theme and icon_theme.has_icon(name):
            img.set_from_icon_name(name)
            return img

        # 5. Try raw ARGB32 IconPixmap (full color when monochrome=False, desaturated when True)
        if pix:
            tex = pixmap_to_texture(pix, target_size=size, monochrome=monochrome)
            if tex is not None:
                img.set_from_paintable(tex)
                return img

        # 6. Fallback icon
        img.set_from_icon_name("application-x-executable-symbolic")
        return img


class TrayHostManager:
    """Shared D-Bus StatusNotifierWatcher and StatusNotifierHost for all bars."""

    _instance: "TrayHostManager | None" = None

    @classmethod
    def get_default(cls) -> "TrayHostManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._conn: Gio.DBusConnection | None = None
        self._started = False
        self._own_name_id: int | None = None
        self._reg_id: int | None = None
        self._host_own_id: int | None = None
        self._name_owner_sub: int | None = None
        self._watcher_reg_sub: int | None = None
        self._watcher_unreg_sub: int | None = None
        self._is_watcher = False
        self._items: dict[str, TrayItemData] = {}
        self._hosts: set[str] = set()
        self._listeners: list = []

    def add_listener(self, cb) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)
        if not self._started:
            self.start()

    def remove_listener(self, cb) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def get_items(self) -> list[TrayItemData]:
        return [it for it in self._items.values() if it.loaded and it.status != "Passive"]

    def _notify_listeners(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception as e:
                log.debug("Tray listener error: %s", e)

    def start(self) -> None:
        if self._started:
            return
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception as e:
            log.warning("Could not connect to session D-Bus for system tray: %s", e)
            return
        self._started = True

        # Register our host bus name
        host_name = f"org.kde.StatusNotifierHost-{os.getpid()}"
        self._host_own_id = Gio.bus_own_name_on_connection(
            self._conn,
            host_name,
            Gio.BusNameOwnerFlags.NONE,
            None,
            None,
        )
        self._hosts.add(host_name)

        # Watch D-Bus name exits so dead apps vanish automatically
        self._name_owner_sub = self._conn.signal_subscribe(
            "org.freedesktop.DBus",
            "org.freedesktop.DBus",
            "NameOwnerChanged",
            "/org/freedesktop/DBus",
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_name_owner_changed,
            None,
        )

        # Try to host StatusNotifierWatcher; fall back to joining an existing watcher
        node_info = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML)
        self._reg_id = self._conn.register_object(
            WATCHER_PATH,
            node_info.interfaces[0],
            self._on_watcher_method_call,
            self._on_watcher_get_property,
            None,
        )
        self._own_name_id = Gio.bus_own_name_on_connection(
            self._conn,
            WATCHER_BUS,
            Gio.BusNameOwnerFlags.NONE,
            self._on_watcher_acquired,
            self._on_watcher_lost,
        )

    def stop(self) -> None:
        """Unsubscribe D-Bus signals and release StatusNotifierWatcher / Host names."""
        conn = self._conn
        if conn is not None:
            for sub_attr in ("_name_owner_sub", "_watcher_reg_sub", "_watcher_unreg_sub"):
                sub_id = getattr(self, sub_attr, None)
                if sub_id is not None:
                    try:
                        conn.signal_unsubscribe(sub_id)
                    except Exception:
                        pass
                    setattr(self, sub_attr, None)
            for item in list(self._items.values()):
                if item.signal_sub_id is not None:
                    try:
                        conn.signal_unsubscribe(item.signal_sub_id)
                    except Exception:
                        pass
                    item.signal_sub_id = None
            if self._reg_id is not None:
                try:
                    conn.unregister_object(self._reg_id)
                except Exception:
                    pass
                self._reg_id = None
        for own_attr in ("_own_name_id", "_host_own_id"):
            own_id = getattr(self, own_attr, None)
            if own_id is not None:
                try:
                    Gio.bus_unown_name(own_id)
                except Exception:
                    pass
                setattr(self, own_attr, None)
        self._items.clear()
        self._hosts.clear()
        self._is_watcher = False
        self._conn = None
        self._started = False

    def _on_watcher_acquired(self, _conn, _name) -> None:
        self._is_watcher = True
        if self._conn:
            if self._watcher_reg_sub is not None:
                try:
                    self._conn.signal_unsubscribe(self._watcher_reg_sub)
                except Exception:
                    pass
                self._watcher_reg_sub = None
            if self._watcher_unreg_sub is not None:
                try:
                    self._conn.signal_unsubscribe(self._watcher_unreg_sub)
                except Exception:
                    pass
                self._watcher_unreg_sub = None
        log.info("bar-gtk owns %s", WATCHER_BUS)
        self._emit_watcher_signal("StatusNotifierHostRegistered", None)

    def _on_watcher_lost(self, _conn, _name) -> None:
        self._is_watcher = False
        if not self._conn:
            return
        host_name = f"org.kde.StatusNotifierHost-{os.getpid()}"
        self._conn.call(
            WATCHER_BUS,
            WATCHER_PATH,
            WATCHER_IFACE,
            "RegisterStatusNotifierHost",
            GLib.Variant("(s)", (host_name,)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            None,
            None,
        )
        if self._watcher_reg_sub is None:
            self._watcher_reg_sub = self._conn.signal_subscribe(
                WATCHER_BUS,
                WATCHER_IFACE,
                "StatusNotifierItemRegistered",
                WATCHER_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_ext_item_registered,
                None,
            )
        if self._watcher_unreg_sub is None:
            self._watcher_unreg_sub = self._conn.signal_subscribe(
                WATCHER_BUS,
                WATCHER_IFACE,
                "StatusNotifierItemUnregistered",
                WATCHER_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_ext_item_unregistered,
                None,
            )
        # Fetch already registered items from external watcher
        self._conn.call(
            WATCHER_BUS,
            WATCHER_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (WATCHER_IFACE, "RegisteredStatusNotifierItems")),
            GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
            self._on_ext_items_fetched,
            None,
        )

    def _on_ext_items_fetched(self, conn, res, _user) -> None:
        try:
            val = conn.call_finish(res)
            items = val.unpack()[0]
            for entry in items:
                bus, path = _split_service_and_path(entry)
                self._add_item(bus, path)
        except Exception:
            pass

    def _on_ext_item_registered(self, _c, _s, _p, _i, _sig, params, _u) -> None:
        try:
            bus, path = _split_service_and_path(params.unpack()[0])
            self._add_item(bus, path)
        except Exception:
            pass

    def _on_ext_item_unregistered(self, _c, _s, _p, _i, _sig, params, _u) -> None:
        try:
            raw = str(params.unpack()[0])
            bus, path = _split_service_and_path(raw)
            key = f"{bus}{path}"
            self._remove_item(key)
        except Exception:
            pass

    def _emit_watcher_signal(self, name: str, params: GLib.Variant | None) -> None:
        if not self._conn or not self._is_watcher:
            return
        try:
            self._conn.emit_signal(None, WATCHER_PATH, WATCHER_IFACE, name, params)
        except Exception:
            pass

    def _on_watcher_method_call(self, _conn, sender, _path, _iface, method, params, invocation) -> None:
        if method == "RegisterStatusNotifierItem":
            try:
                arg = str(params.unpack()[0]).strip()
            except Exception:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Invalid service argument")
                return
            if not arg:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Empty service argument")
                return
            if arg.startswith("/"):
                bus, obj_path = sender, arg
            else:
                bus, obj_path = _split_service_and_path(arg)
            if not bus:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Invalid bus name")
                return
            key = f"{bus}{obj_path}"
            self._add_item(bus, obj_path)
            self._emit_watcher_signal("StatusNotifierItemRegistered", GLib.Variant("(s)", (key,)))
            invocation.return_value(None)
        elif method == "RegisterStatusNotifierHost":
            try:
                host = str(params.unpack()[0]).strip()
            except Exception:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Invalid host argument")
                return
            if host:
                self._hosts.add(host)
                self._emit_watcher_signal("StatusNotifierHostRegistered", None)
            invocation.return_value(None)
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", f"Unknown method {method}")

    def _on_watcher_get_property(self, _conn, _sender, _path, _iface, prop):
        if prop == "RegisteredStatusNotifierItems":
            return GLib.Variant("as", list(self._items.keys()))
        if prop == "IsStatusNotifierHostRegistered":
            return GLib.Variant("b", True)
        if prop == "ProtocolVersion":
            return GLib.Variant("i", 0)
        return None

    def _on_name_owner_changed(self, _c, _s, _p, _i, _sig, params, _u) -> None:
        try:
            name, _old, new = params.unpack()
            if not new:
                self._hosts.discard(name)
                to_drop = [k for k, it in self._items.items() if it.bus_name == name]
                for k in to_drop:
                    self._remove_item(k)
            elif name == WATCHER_BUS and not self._is_watcher:
                self._on_watcher_lost(self._conn, WATCHER_BUS)
        except Exception:
            pass

    def _add_item(self, bus_name: str, obj_path: str) -> None:
        if not self._conn or not bus_name:
            return
        key = f"{bus_name}{obj_path}"
        if key in self._items:
            self._refresh_item_props(self._items[key])
            return
        item = TrayItemData(key, bus_name, obj_path)
        item.signal_sub_id = self._conn.signal_subscribe(
            bus_name,
            ITEM_IFACE,
            None,
            obj_path,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_item_signal,
            key,
        )
        self._items[key] = item
        self._refresh_item_props(item)

    def _remove_item(self, key: str) -> None:
        item = self._items.pop(key, None)
        if item is None:
            return
        if self._conn and item.signal_sub_id is not None:
            try:
                self._conn.signal_unsubscribe(item.signal_sub_id)
            except Exception:
                pass
        self._emit_watcher_signal("StatusNotifierItemUnregistered", GLib.Variant("(s)", (key,)))
        self._notify_listeners()

    def _on_item_signal(self, _c, _s, _p, _i, sig_name, _params, key) -> None:
        item = self._items.get(key)
        if item and sig_name in ("NewIcon", "NewIconThemePath", "NewAttentionIcon", "NewTitle", "NewToolTip", "NewStatus"):
            self._refresh_item_props(item)

    def _refresh_item_props(self, item: TrayItemData) -> None:
        if not self._conn:
            return
        self._conn.call(
            item.bus_name,
            item.obj_path,
            "org.freedesktop.DBus.Properties",
            "GetAll",
            GLib.Variant("(s)", (ITEM_IFACE,)),
            GLib.VariantType.new("(a{sv})"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
            self._on_item_props_ready,
            item.key,
        )

    def _on_item_props_ready(self, conn, res, key) -> None:
        item = self._items.get(key)
        if item is None:
            return
        try:
            val = conn.call_finish(res)
            props = val.unpack()[0]
        except Exception:
            if not item.loaded:
                self._remove_item(key)
            return

        item.loaded = True
        item.item_id = str(props.get("Id") or "")
        item.title = str(props.get("Title") or "")
        item.status = str(props.get("Status") or "Active")
        item.icon_name = str(props.get("IconName") or "")
        item.icon_theme_path = str(props.get("IconThemePath") or "")
        item.icon_pixmap = props.get("IconPixmap") or []
        item.attention_icon_name = str(props.get("AttentionIconName") or "")
        item.attention_icon_pixmap = props.get("AttentionIconPixmap") or []
        item.item_is_menu = bool(props.get("ItemIsMenu", False))
        item.menu_path = str(props.get("Menu") or "")

        tt = props.get("ToolTip")
        if isinstance(tt, (tuple, list)) and len(tt) >= 4:
            tt_title = re.sub(r"<[^>]+>", "", str(tt[2] or "")).strip()
            tt_desc = re.sub(r"<[^>]+>", "", str(tt[3] or "")).strip()
            item.tooltip = f"{tt_title}\n{tt_desc}".strip() if tt_desc else tt_title
        else:
            item.tooltip = ""

        self._notify_listeners()

    # ── Item Interactions & DBusMenu ───────────────────────────────────────────

    def activate(self, item: TrayItemData, anchor_widget: Gtk.Widget | None = None, on_closed=None) -> None:
        if not self._conn:
            return

        def _on_activate_done(conn, res, _user):
            try:
                conn.call_finish(res)
            except Exception:
                if anchor_widget is not None:
                    self.open_context_menu(item, anchor_widget, on_closed=on_closed)
                else:
                    self._call_context_menu(item)

        self._conn.call(
            item.bus_name,
            item.obj_path,
            ITEM_IFACE,
            "Activate",
            GLib.Variant("(ii)", (0, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            _on_activate_done,
            None,
        )

    def secondary_activate(self, item: TrayItemData) -> None:
        if not self._conn:
            return
        self._conn.call(
            item.bus_name,
            item.obj_path,
            ITEM_IFACE,
            "SecondaryActivate",
            GLib.Variant("(ii)", (0, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            None,
            None,
        )

    def scroll(self, item: TrayItemData, delta: int, orientation: str = "vertical") -> None:
        if not self._conn:
            return
        orient = "horizontal" if str(orientation).lower() == "horizontal" else "vertical"
        self._conn.call(
            item.bus_name,
            item.obj_path,
            ITEM_IFACE,
            "Scroll",
            GLib.Variant("(is)", (int(delta), orient)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            None,
            None,
        )

    def _call_context_menu(self, item: TrayItemData) -> None:
        if not self._conn:
            return
        self._conn.call(
            item.bus_name,
            item.obj_path,
            ITEM_IFACE,
            "ContextMenu",
            GLib.Variant("(ii)", (0, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            None,
            None,
        )

    def open_context_menu(self, item: TrayItemData, anchor_widget: Gtk.Widget, on_closed=None) -> None:
        if not self._conn:
            return
        if not item.menu_path or not item.menu_path.startswith("/") or item.menu_path == "/NO_DBUSMENU":
            self._call_context_menu(item)
            return

        # Tell the app we are about to show the menu, then fetch layout once it responds
        def _after_about_to_show(conn, res, _user):
            try:
                conn.call_finish(res)
            except Exception:
                pass
            if not self._conn or not anchor_widget.get_mapped() or anchor_widget.get_root() is None:
                return
            props = ["label", "enabled", "visible", "type", "toggle-type", "toggle-state", "children-display"]
            self._conn.call(
                item.bus_name,
                item.menu_path,
                MENU_IFACE,
                "GetLayout",
                GLib.Variant("(iias)", (0, -1, props)),
                GLib.VariantType.new("(u(ia{sv}av))"),
                Gio.DBusCallFlags.NONE,
                1500,
                None,
                self._on_menu_layout_ready,
                (item, anchor_widget, on_closed),
            )

        self._conn.call(
            item.bus_name,
            item.menu_path,
            MENU_IFACE,
            "AboutToShow",
            GLib.Variant("(i)", (0,)),
            None,
            Gio.DBusCallFlags.NONE,
            600,
            None,
            _after_about_to_show,
            None,
        )

    def _on_menu_layout_ready(self, conn, res, user_data) -> None:
        item, anchor_widget, on_closed = user_data
        try:
            val = conn.call_finish(res)
            _rev, root = val.unpack()
        except Exception:
            self._call_context_menu(item)
            return
        if not anchor_widget.get_mapped() or anchor_widget.get_root() is None:
            return

        # Close and unparent any previous popover still attached to this button
        ch = anchor_widget.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            if isinstance(ch, Gtk.Popover):
                ch.popdown()
                ch.unparent()
            ch = nxt

        pop = Gtk.Popover()
        pop.add_css_class("bar-popover")
        pop.set_parent(anchor_widget)

        def _on_pop_closed(p):
            def _finish():
                if p.get_parent() is not None:
                    p.unparent()
                if callable(on_closed):
                    on_closed()
                return False

            GLib.idle_add(_finish)

        pop.connect("closed", _on_pop_closed)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_size_request(195, -1)
        self._populate_menu_box(box, root[2], item, pop, indent=0)
        if box.get_first_child() is None:
            pop.unparent()
            return
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_propagate_natural_height(True)
        sc.set_max_content_height(420)
        sc.set_child(box)
        pop.set_child(sc)
        pop.popup()

    def _populate_menu_box(self, box: Gtk.Box, children: list, item: TrayItemData, pop: Gtk.Popover, indent: int = 0) -> None:
        for child in children or []:
            try:
                cid, cprops, csub = child[0], child[1], child[2]
            except Exception:
                continue
            if not cprops.get("visible", True):
                continue
            if cprops.get("type") == "separator":
                sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                sep.set_margin_top(4)
                sep.set_margin_bottom(4)
                box.append(sep)
                continue

            raw_lbl = _unescape_menu_label(cprops.get("label") or "")
            if not raw_lbl and not csub:
                continue

            t_type = cprops.get("toggle-type", "")
            t_state = cprops.get("toggle-state", -1)
            prefix = ""
            if t_type == "checkmark":
                prefix = "✓ " if t_state == 1 else "   "
            elif t_type == "radio":
                prefix = "● " if t_state == 1 else "○ "

            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("bar-power-action")
            btn.set_sensitive(bool(cprops.get("enabled", True)))
            lbl = Gtk.Label(label=f"{'  ' * indent}{prefix}{raw_lbl}")
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            btn.set_child(lbl)

            is_lazy_sub = (cprops.get("children-display") == "submenu") and not csub
            if csub:
                btn.set_sensitive(False)
                box.append(btn)
                self._populate_menu_box(box, csub, item, pop, indent=indent + 1)
            elif is_lazy_sub:
                lbl.set_text(f"{'  ' * indent}▸ {prefix}{raw_lbl}")
                sub_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                sub_box.set_visible(False)
                sub_state = {"loaded": False, "open": False}

                def _on_lazy_sub_clicked(_b, sub_id=cid, sbox=sub_box, st=sub_state, l_w=lbl, base=f"{'  ' * indent}", pfx=prefix, rlbl=raw_lbl, ind=indent):
                    st["open"] = not st["open"]
                    l_w.set_text(f"{base}{'▾' if st['open'] else '▸'} {pfx}{rlbl}")
                    sbox.set_visible(st["open"])
                    if st["open"] and not st["loaded"] and self._conn and item.menu_path:
                        st["loaded"] = True
                        props = ["label", "enabled", "visible", "type", "toggle-type", "toggle-state", "children-display"]

                        def _on_sub_layout(conn, res, _u):
                            try:
                                val = conn.call_finish(res)
                                _r, sub_root = val.unpack()
                                if pop.get_visible():
                                    self._populate_menu_box(sbox, sub_root[2], item, pop, indent=ind + 1)
                            except Exception:
                                pass

                        def _after_sub_about(conn, res, _u):
                            try:
                                conn.call_finish(res)
                            except Exception:
                                pass
                            if self._conn and pop.get_visible():
                                self._conn.call(
                                    item.bus_name,
                                    item.menu_path,
                                    MENU_IFACE,
                                    "GetLayout",
                                    GLib.Variant("(iias)", (int(sub_id), -1, props)),
                                    GLib.VariantType.new("(u(ia{sv}av))"),
                                    Gio.DBusCallFlags.NONE,
                                    1500,
                                    None,
                                    _on_sub_layout,
                                    None,
                                )

                        self._conn.call(
                            item.bus_name,
                            item.menu_path,
                            MENU_IFACE,
                            "AboutToShow",
                            GLib.Variant("(i)", (int(sub_id),)),
                            None,
                            Gio.DBusCallFlags.NONE,
                            600,
                            None,
                            _after_sub_about,
                            None,
                        )

                btn.connect("clicked", _on_lazy_sub_clicked)
                box.append(btn)
                box.append(sub_box)
            else:
                def on_item_clicked(_b, item_id=cid):
                    pop.popdown()
                    self._send_menu_click(item, item_id)

                btn.connect("clicked", on_item_clicked)
                box.append(btn)

    def _send_menu_click(self, item: TrayItemData, item_id: int) -> None:
        if not self._conn or not item.menu_path:
            return
        self._conn.call(
            item.bus_name,
            item.menu_path,
            MENU_IFACE,
            "Event",
            GLib.Variant("(isvu)", (int(item_id), "clicked", GLib.Variant("s", ""), 0)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            None,
            None,
        )
