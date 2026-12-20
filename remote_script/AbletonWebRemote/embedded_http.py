"""
Embedded zero-dependency HTTP + SSE server that runs inside Ableton Live 12's
bundled Python 3.11 interpreter on both macOS and Windows.

Thread safety:
  - HTTP handler threads NEVER access Live API objects directly.
  - State snapshots are published as JSON strings via StateHub from Live's main thread.
  - Incoming POST /api/cmd payloads are enqueued onto a thread-safe queue.Queue
    drained on Live's main thread.
"""

from __future__ import annotations

import json
import mimetypes
import queue
import socket
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .qr import render_svg_qr

PACKAGE_DIR = Path(__file__).resolve().parent
WEB_DIR = PACKAGE_DIR / "web"
CONFIG_FILE = PACKAGE_DIR.parent / "AbletonWebRemote_config.json"
DEFAULT_PORT = 8080

_CONFIG_LOCK = threading.Lock()
_DEFAULT_CONFIG: dict[str, Any] = {
    "auto_open_qr": True,
}


def load_config() -> dict[str, Any]:
    """Load persistent user settings (stored outside AbletonWebRemote/ so updates preserve them)."""
    cfg = dict(_DEFAULT_CONFIG)
    with _CONFIG_LOCK:
        try:
            if CONFIG_FILE.is_file():
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if "auto_open_qr" in raw:
                        cfg["auto_open_qr"] = bool(raw["auto_open_qr"])
        except Exception:
            pass
    return cfg


def save_config(patch: dict[str, Any]) -> dict[str, Any]:
    """Persist user settings patch atomically and return full config."""
    with _CONFIG_LOCK:
        cfg = dict(_DEFAULT_CONFIG)
        try:
            if CONFIG_FILE.is_file():
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg.update(raw)
        except Exception:
            pass
        if "auto_open_qr" in patch:
            cfg["auto_open_qr"] = bool(patch["auto_open_qr"])
        try:
            CONFIG_FILE.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
    return cfg


def open_qr_in_browser(port: int, delay_seconds: float = 0.35) -> None:
    """Open local QR modal in the default browser on a non-blocking daemon timer."""
    target = f"http://127.0.0.1:{port}/?qr=1"

    def _launch() -> None:
        try:
            webbrowser.open(target)
        except Exception:
            pass

    t = threading.Timer(delay_seconds, _launch)
    t.daemon = True
    t.start()


def detect_lan_ip() -> str:
    """Cross-platform (macOS + Windows) LAN IP detection without spawning subprocesses."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def detect_bonjour_hostname() -> str | None:
    """Return .local hostname on macOS/mDNS environments (best-effort, no subprocess)."""
    try:
        host = socket.gethostname()
        if not host:
            return None
        if sys.platform == "darwin":
            return host if host.endswith(".local") else f"{host}.local"
        return host
    except Exception:
        return None


def read_preferred_port() -> int:
    """Allow overriding the default port by placing a port number in port.txt."""
    port_file = PACKAGE_DIR / "port.txt"
    try:
        if port_file.is_file():
            val = int(port_file.read_text(encoding="utf-8").strip())
            if 1024 <= val <= 65535:
                return val
    except Exception:
        pass
    return DEFAULT_PORT


class StateHub:
    """Thread-safe pub/sub hub broadcasting JSON state snapshots to SSE clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[str | None]] = set()
        self._latest_json: str = "{}"
        self._closed = False

    def subscribe(self) -> queue.Queue[str | None]:
        q: queue.Queue[str | None] = queue.Queue(maxsize=4)
        with self._lock:
            if self._closed:
                q.put_nowait(None)
                return q
            self._subscribers.add(q)
            if self._latest_json:
                q.put_nowait(self._latest_json)
        return q

    def unsubscribe(self, q: queue.Queue[str | None]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish_json(self, encoded_json: str) -> None:
        with self._lock:
            if self._closed:
                return
            self._latest_json = encoded_json
            dead: list[queue.Queue[str | None]] = []
            for q in self._subscribers:
                try:
                    if q.full():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass
                    q.put_nowait(encoded_json)
                except Exception:
                    dead.append(q)
            for q in dead:
                self._subscribers.discard(q)

    def latest(self) -> str:
        with self._lock:
            return self._latest_json

    def client_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def close_all(self) -> None:
        """Immediately wake and terminate all active SSE streams on shutdown."""
        with self._lock:
            self._closed = True
            for q in list(self._subscribers):
                try:
                    while not q.empty():
                        q.get_nowait()
                except Exception:
                    pass
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
            self._subscribers.clear()


class _RemoteHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        addr: tuple[str, int],
        hub: StateHub,
        cmd_queue: queue.Queue[dict[str, Any]],
        server_info: dict[str, Any],
        web_dir: Path,
    ) -> None:
        self.hub = hub
        self.cmd_queue = cmd_queue
        self.server_info = server_info
        self.web_dir = web_dir.resolve()
        super().__init__(addr, _RemoteRequestHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc_type = sys.exc_info()[0]
        if exc_type in (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError, OSError):
            return


class _RemoteRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def _send_json(self, obj: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        srv: _RemoteHTTPServer = self.server  # type: ignore[assignment]

        if path == "/api/state":
            raw = srv.hub.latest().encode("utf-8")
            self._send_bytes(raw, "application/json; charset=utf-8")
            return

        if path == "/api/info":
            info = dict(srv.server_info)
            info["clients"] = srv.hub.client_count()
            info["auto_open_qr"] = load_config().get("auto_open_qr", True)
            self._send_json(info)
            return

        if path == "/api/qr.svg":
            qs = parse_qs(parsed.query)
            target_url = qs.get("url", [srv.server_info["url"]])[0]
            try:
                svg = render_svg_qr(target_url).encode("utf-8")
                self._send_bytes(svg, "image/svg+xml; charset=utf-8")
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/events":
            self._handle_sse()
            return

        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if ".." in rel or rel.startswith("/"):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        file_path = (srv.web_dir / rel).resolve()
        if not str(file_path).startswith(str(srv.web_dir)) or not file_path.is_file():
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send_bytes(file_path.read_bytes(), ctype)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        srv: _RemoteHTTPServer = self.server  # type: ignore[assignment]

        if parsed.path == "/api/settings":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 16384))
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, dict):
                    self._send_json({"ok": False, "error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
                    return
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            updated = save_config(payload)
            self._send_json({"ok": True, **updated})
            return

        if parsed.path != "/api/cmd":
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 65536))
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict) or "cmd" not in payload:
                self._send_json({"ok": False, "error": "Missing cmd"}, status=HTTPStatus.BAD_REQUEST)
                return
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        try:
            srv.cmd_queue.put_nowait(payload)
        except queue.Full:
            pass
        self._send_json({"ok": True})

    def _handle_sse(self) -> None:
        srv: _RemoteHTTPServer = self.server  # type: ignore[assignment]
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = srv.hub.subscribe()
        try:
            while True:
                try:
                    data = q.get(timeout=15.0)
                    if data is None:
                        break
                    msg = f"data: {data}\n\n".encode("utf-8")
                except queue.Empty:
                    msg = b": keepalive\n\n"
                self.wfile.write(msg)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            srv.hub.unsubscribe(q)


class EmbeddedWebServer:
    """Lifecycle wrapper for running the HTTP/SSE server cleanly inside Ableton Live."""

    def __init__(
        self,
        hub: StateHub,
        cmd_queue: queue.Queue[dict[str, Any]],
        preferred_port: int | None = None,
        web_dir: Path = WEB_DIR,
    ) -> None:
        self.hub = hub
        self.cmd_queue = cmd_queue
        self.web_dir = web_dir
        self._httpd: _RemoteHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = preferred_port or read_preferred_port()
        self.lan_ip: str = detect_lan_ip()
        self.bonjour: str | None = detect_bonjour_hostname()
        self.url: str = f"http://{self.lan_ip}:{self.port}"
        self.bonjour_url: str | None = f"http://{self.bonjour}:{self.port}" if self.bonjour else None

    def start(self) -> str:
        last_exc: Exception | None = None
        for offset in range(11):
            candidate = self.port + offset
            info = {
                "url": f"http://{self.lan_ip}:{candidate}",
                "bonjour_url": f"http://{self.bonjour}:{candidate}" if self.bonjour else None,
                "ip": self.lan_ip,
                "port": candidate,
                "mode": "live",
            }
            try:
                httpd = _RemoteHTTPServer(
                    ("0.0.0.0", candidate),
                    self.hub,
                    self.cmd_queue,
                    info,
                    self.web_dir,
                )
                self._httpd = httpd
                self.port = candidate
                self.url = info["url"]
                self.bonjour_url = info["bonjour_url"]
                self._thread = threading.Thread(
                    target=httpd.serve_forever,
                    kwargs={"poll_interval": 0.2},
                    daemon=True,
                    name="AbletonWebRemoteHTTP",
                )
                self._thread.start()
                self._write_url_file()
                return self.url
            except OSError as exc:
                last_exc = exc
                continue
        raise RuntimeError(f"Could not bind HTTP port {self.port}-{self.port + 10}: {last_exc}")

    def _write_url_file(self) -> None:
        try:
            (PACKAGE_DIR / "current_url.txt").write_text(
                self.url + "\n", encoding="utf-8"
            )
        except Exception:
            pass

    def stop(self) -> None:
        self.hub.close_all()
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            # Shut down off Live's main thread so Ableton exits/reloads instantaneously
            def _close() -> None:
                try:
                    httpd.shutdown()
                except Exception:
                    pass
                try:
                    httpd.server_close()
                except Exception:
                    pass

            t = threading.Thread(target=_close, daemon=True)
            t.start()
            t.join(timeout=0.3)
