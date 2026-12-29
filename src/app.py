#!/usr/bin/env python3
"""Application entry point for bar-gtk GUI and live Wayland bar daemon."""
import os
import sys


def _ensure_layer_shell_preload() -> None:
    """Reexec with LD_PRELOAD so libgtk4-layer-shell interposes libwayland before GTK starts."""
    if os.environ.get("BAR_GTK_PRELOADED") == "1":
        return
    cur = os.environ.get("LD_PRELOAD", "")
    if "libgtk4-layer-shell" in cur:
        return
    from ipc import _find_layer_shell_so
    so_path = _find_layer_shell_so()
    if not so_path:
        return
    env = dict(os.environ)
    env["LD_PRELOAD"] = f"{so_path}:{cur}" if cur else so_path
    env["BAR_GTK_PRELOADED"] = "1"
    os.execvpe(sys.executable, [sys.executable] + sys.argv, env)


def _strip_layer_shell_preload() -> None:
    """Remove libgtk4-layer-shell from LD_PRELOAD so child processes never inherit it."""
    os.environ.pop("BAR_GTK_PRELOADED", None)
    cur = os.environ.get("LD_PRELOAD", "")
    if cur:
        parts = [p for p in cur.split(":") if p and "libgtk4-layer-shell" not in p]
        if parts:
            os.environ["LD_PRELOAD"] = ":".join(parts)
        else:
            os.environ.pop("LD_PRELOAD", None)


_KNOWN_FLAGS = {
    "-h",
    "--help",
    "-V",
    "--version",
    "--bar",
    "--daemon",
    "--start",
    "--restart",
    "--status",
    "--reload",
    "--toggle-tiles",
    "--stop",
}


def _print_help() -> None:
    from constants import APP_NAME, APP_VER
    print(
        f"{APP_NAME} {APP_VER}\n"
        "Native GTK4 and Libadwaita Wayland status bar and visual studio.\n\n"
        "Usage: bar-gtk [OPTION]\n\n"
        "Options:\n"
        "  --bar, --daemon   Run the live Wayland bar and wallpaper widget daemon\n"
        "  --start           Start the bar daemon in the background\n"
        "  --restart         Restart the running bar daemon\n"
        "  --status          Show live status of the running bar daemon\n"
        "  --reload          Reload config and CSS in the running daemon\n"
        "  --toggle-tiles    Show or hide all wallpaper widgets in the running daemon\n"
        "  --stop            Stop the running daemon\n"
        "  -V, --version     Show version and exit\n"
        "  -h, --help        Show this help message and exit\n"
    )


def main() -> int:
    args = sys.argv[1:]

    if "-h" in args or "--help" in args:
        _print_help()
        return 0

    if "-V" in args or "--version" in args:
        from constants import APP_NAME, APP_VER
        print(f"{APP_NAME} {APP_VER}")
        return 0

    unknown = [a for a in args if a.startswith("-") and a not in _KNOWN_FLAGS]
    if unknown:
        print(f"bar-gtk: unknown option: {unknown[0]}\nTry 'bar-gtk --help' for usage.", file=sys.stderr)
        return 2

    if "--bar" in args or "--daemon" in args:
        _ensure_layer_shell_preload()
        import init_gi  # noqa: F401
        _strip_layer_shell_preload()
        from bar_daemon import run_daemon
        clean_argv = [sys.argv[0]] + [a for a in args if a not in ("--bar", "--daemon")]
        return run_daemon(clean_argv)

    if "--start" in args:
        import ipc
        ok, msg = ipc.start_daemon()
        if ok:
            print(msg)
            return 0
        print(f"Failed to start bar-gtk daemon: {msg}", file=sys.stderr)
        return 1

    if "--restart" in args:
        import ipc
        ok, msg = ipc.restart_daemon()
        if ok:
            print(msg)
            return 0
        print(f"Failed to restart bar-gtk daemon: {msg}", file=sys.stderr)
        return 1

    if "--status" in args:
        import ipc
        st = ipc.get_daemon_status()
        if not st or not st.get("ok"):
            print("bar-gtk daemon is not running.", file=sys.stderr)
            return 1
        bars = st.get("bars_active", 0)
        tiles = st.get("tiles_active", 0)
        vis = "visible" if st.get("tiles_visible", True) else "hidden"
        wm_name = st.get("wm", "unknown")
        layer = "yes" if st.get("layer_shell") else "no"
        print(
            f"bar-gtk daemon is running "
            f"(wm={wm_name}, layer-shell={layer}, bars={bars}, widgets={tiles} [{vis}])"
        )
        return 0

    if "--reload" in args:
        import ipc
        if ipc.reload_daemon():
            return 0
        print("bar-gtk daemon is not running (cannot reload).", file=sys.stderr)
        return 1

    if "--toggle-tiles" in args:
        import ipc
        if ipc.toggle_tiles_daemon():
            return 0
        print("bar-gtk daemon is not running (cannot toggle wallpaper widgets).", file=sys.stderr)
        return 1

    if "--stop" in args:
        import ipc
        if ipc.stop_daemon():
            return 0
        print("bar-gtk daemon is not running.", file=sys.stderr)
        return 1

    import init_gi  # noqa: F401
    from main import BarGtkApp
    app = BarGtkApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
