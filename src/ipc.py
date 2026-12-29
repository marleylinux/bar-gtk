"""Local Unix socket IPC between the bar-gtk GUI and live bar daemon."""
import ctypes.util
import json
import logging
import os
import socket
import stat
import subprocess
import threading
import time

from config import get_exec_command_for_daemon

log = logging.getLogger(__name__)
_daemon_lock = threading.Lock()


def _find_layer_shell_so() -> str | None:
    for path in (
        "/usr/lib/libgtk4-layer-shell.so.0",
        "/usr/lib/libgtk4-layer-shell.so",
        "/usr/lib64/libgtk4-layer-shell.so.0",
        "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so.0",
        "/usr/lib/aarch64-linux-gnu/libgtk4-layer-shell.so.0",
    ):
        if os.path.exists(path):
            return path
    return ctypes.util.find_library("gtk4-layer-shell") or None


def get_socket_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        os.makedirs(runtime, exist_ok=True)
    else:
        cand = f"/tmp/bar-gtk-{os.getuid()}"
        safe = False
        try:
            os.makedirs(cand, mode=0o700, exist_ok=True)
            st = os.lstat(cand)
            if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_uid == os.getuid():
                os.chmod(cand, 0o700)
                safe = True
        except OSError:
            safe = False
        if safe:
            runtime = cand
        else:
            cache_base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
            runtime = os.path.join(cache_base, "bar-gtk", "run")
            os.makedirs(runtime, mode=0o700, exist_ok=True)
    return os.path.join(runtime, "bar-gtk.sock")


def send_ipc_command(cmd: str, timeout: float = 1.5) -> dict | None:
    """Send a JSON command to the running bar daemon and return its reply."""
    sock_path = get_socket_path()
    if not os.path.exists(sock_path):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(sock_path)
            payload = json.dumps({"cmd": cmd}).encode("utf-8") + b"\n"
            s.sendall(payload)
            chunks = []
            while True:
                data = s.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
            if not chunks:
                return None
            return json.loads(b"".join(chunks).decode("utf-8", errors="replace").strip())
    except OSError:
        return None
    except Exception as e:
        log.debug("IPC error for %s: %s", cmd, e)
        return None


def is_daemon_running() -> bool:
    resp = send_ipc_command("ping", timeout=0.6)
    return bool(resp and resp.get("ok"))


def get_daemon_status() -> dict | None:
    return send_ipc_command("status", timeout=0.8)


def get_code_fingerprint() -> str:
    """Return a stable fingerprint of installed Python source files to detect stale daemons."""
    src_dir = os.path.dirname(os.path.abspath(__file__))
    parts: list[str] = []
    try:
        for name in sorted(os.listdir(src_dir)):
            if not name.endswith(".py"):
                continue
            fpath = os.path.join(src_dir, name)
            try:
                st = os.stat(fpath)
                parts.append(f"{name}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                continue
    except OSError:
        return ""
    return "|".join(parts)


CODE_FINGERPRINT = get_code_fingerprint()


def is_daemon_stale(status: dict | None = None) -> bool:
    """Return True if a running daemon was launched from older code on disk."""
    st = status if status is not None else get_daemon_status()
    if not st or not st.get("ok"):
        return False
    running_fp = st.get("code_fingerprint")
    if not running_fp:
        return True
    return running_fp != get_code_fingerprint()


def reload_daemon() -> bool:
    status = get_daemon_status()
    if status and status.get("ok") and is_daemon_stale(status):
        ok, _msg = restart_daemon()
        return ok
    resp = send_ipc_command("reload", timeout=1.5)
    return bool(resp and resp.get("ok"))


def toggle_tiles_daemon() -> bool:
    resp = send_ipc_command("toggle_tiles", timeout=1.5)
    return bool(resp and resp.get("ok"))


def stop_daemon() -> bool:
    resp = send_ipc_command("stop", timeout=1.5)
    if not (resp and resp.get("ok")):
        return False
    for _ in range(20):
        if not is_daemon_running():
            return True
        time.sleep(0.08)
    return not is_daemon_running()


def get_daemon_log_path() -> str:
    cache_base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    cache_dir = os.path.join(cache_base, "bar-gtk")
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, "daemon.log")


def _start_daemon_unlocked() -> tuple[bool, str]:
    if is_daemon_running():
        return True, "Already running"
    cmd = get_exec_command_for_daemon()
    env = dict(os.environ)
    so_path = _find_layer_shell_so()
    if so_path and "libgtk4-layer-shell" not in env.get("LD_PRELOAD", ""):
        cur = env.get("LD_PRELOAD", "")
        env["LD_PRELOAD"] = f"{so_path}:{cur}" if cur else so_path
        env["BAR_GTK_PRELOADED"] = "1"
    try:
        with open(get_daemon_log_path(), "w", encoding="utf-8") as log_file:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                env=env,
                start_new_session=True,
            )
    except OSError as e:
        return False, str(e)

    for _ in range(30):
        if is_daemon_running():
            return True, "Started"
        time.sleep(0.1)
    return False, "Bar daemon did not respond in time (check ~/.cache/bar-gtk/daemon.log)"


def start_daemon() -> tuple[bool, str]:
    """Spawn the bar daemon detached in the background and wait for IPC readiness."""
    with _daemon_lock:
        return _start_daemon_unlocked()


def restart_daemon() -> tuple[bool, str]:
    with _daemon_lock:
        st = get_daemon_status()
        old_iid = st.get("instance_id") if isinstance(st, dict) else None
        local_src = os.path.dirname(os.path.abspath(__file__))
        running_src = st.get("src_dir") if isinstance(st, dict) else None
        same_src = (not running_src) or (os.path.abspath(running_src) == os.path.abspath(local_src))
        if same_src:
            resp = send_ipc_command("reexec", timeout=1.5)
            if resp and resp.get("ok"):
                for _ in range(30):
                    time.sleep(0.1)
                    st = get_daemon_status()
                    if (
                        st
                        and st.get("ok")
                        and not is_daemon_stale(st)
                        and (not old_iid or st.get("instance_id") != old_iid)
                    ):
                        return True, "Reloaded with updated code"
        stop_daemon()
        time.sleep(0.15)
        return _start_daemon_unlocked()


class IpcServer:
    """Background Unix socket server hosted inside the bar daemon."""

    def __init__(self, handler):
        self._handler = handler
        self._sock_path = get_socket_path()
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if os.path.exists(self._sock_path):
            try:
                os.unlink(self._sock_path)
            except OSError:
                pass
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self._sock_path)
        try:
            os.chmod(self._sock_path, 0o600)
        except OSError:
            pass
        self._sock.listen(8)
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()

    def _serve_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                with conn:
                    conn.settimeout(1.0)
                    chunks = []
                    while True:
                        data = conn.recv(4096)
                        if not data:
                            break
                        chunks.append(data)
                        if b"\n" in data or sum(len(c) for c in chunks) > 16384:
                            break
                    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
                    req = json.loads(raw) if raw else {}
                    cmd = str(req.get("cmd", ""))
                    reply = self._handler(cmd)
                    conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
            except Exception as e:
                log.debug("IPC client error: %s", e)

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.0)
        self._thread = None
        if os.path.exists(self._sock_path):
            try:
                os.unlink(self._sock_path)
            except OSError:
                pass
