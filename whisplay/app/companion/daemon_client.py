"""Client for the PiSugar whisplay-daemon (https://github.com/PiSugar/Whisplay).

When the daemon is running it owns the LCD, backlight, RGB LED, and button,
and provides the built-in settings pages (WiFi, Bluetooth, volume).  Instead
of fighting it for the SPI bus, the companion registers as a daemon app:

  - frames are written into the daemon's shared framebuffer (mmap, RGB565
    big-endian, row stride from `framebuffer.acquire`);
  - button presses arrive as `button_pressed`/`button_released` events;
  - 4 rapid clicks (the daemon's quad_click exit gesture) or the daemon's
    app switcher can revoke focus — we pause rendering and re-acquire when
    the wake word fires;
  - the RGB LED doubles as a status light (listening, session, error).

Protocol: line-delimited JSON over /tmp/whisplay-daemon.sock,
{"version": 1, "cmd": ..., "payload": {...}} -> {"ok": ..., "payload": ...};
async pushes look like {"event": ..., "payload": {...}}.
"""
from __future__ import annotations
import json
import mmap
import queue
import socket
import threading

W, H = 240, 280
DEFAULT_SOCKET = "/tmp/whisplay-daemon.sock"


class DaemonClient:
    def __init__(self, socket_path: str = DEFAULT_SOCKET,
                 app_id: str = "whisplay-companion",
                 display_name: str = "Companion"):
        self.app_id = app_id
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5.0)
        self.sock.connect(socket_path)
        self._resp: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._press_edges = 0
        self._button_down = False
        self.suspended = False
        self.exit_requested = False
        self.alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

        self._request("app.register", {
            "app_id": app_id, "display_name": display_name, "icon": "pet",
            "persist": True, "exit_gesture": "quad_click", "priority": 0,
            "use_daemon_default_log": True})
        self._fb = None
        self._mm = None
        self.stride = W * 2
        self._acquire_surface()
        self._request("events.subscribe", {"app_id": app_id})

    # ------------------------------------------------------------------
    def _read_loop(self):
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line.decode())
                    except json.JSONDecodeError:
                        continue
                    if "event" in msg:
                        self._handle_event(msg["event"])
                    else:
                        self._resp.put(msg)
        except OSError:
            pass
        self.alive = False

    def _handle_event(self, name: str):
        with self._lock:
            if name == "button_pressed":
                self._button_down = True
                self._press_edges += 1
            elif name == "button_released":
                self._button_down = False
            elif name == "app_focus_revoked":
                self.suspended = True
            elif name == "app_exit_requested":
                self.exit_requested = True

    def _request(self, cmd: str, payload: dict = None, timeout: float = 5.0) -> dict:
        body = {"version": 1, "cmd": cmd, "payload": payload or {}}
        self.sock.sendall((json.dumps(body) + "\n").encode())
        resp = self._resp.get(timeout=timeout)
        if not resp.get("ok", False):
            raise RuntimeError(f"{cmd}: {resp.get('error', 'daemon refused')}")
        out = dict(resp.get("payload") or {})
        for k, v in resp.items():  # some fields arrive top-level
            if k not in ("ok", "payload", "error"):
                out.setdefault(k, v)
        return out

    def _acquire_surface(self):
        tok = self._request("app.focus.acquire", {"app_id": self.app_id})["session_token"]
        fb = self._request("framebuffer.acquire",
                           {"app_id": self.app_id, "session_token": tok})
        self.stride = int(fb.get("stride") or W * 2)
        path = fb["buffer_handle"]
        if self._mm is not None:
            self._mm.close()
            self._fb.close()
        self._fb = open(path, "r+b")
        self._mm = mmap.mmap(self._fb.fileno(), 0)
        self.suspended = False

    # ------------------------------------------------------------------
    # Display interface (duck-types hw.LCD)
    def show(self, img):
        if self.suspended or not self.alive:
            return
        pix = img.convert("RGB").tobytes()
        row = bytearray(W * 2)
        mm = self._mm
        for y in range(H):
            base = y * W * 3
            j = 0
            for i in range(base, base + W * 3, 3):
                v = ((pix[i] & 0xF8) << 8) | ((pix[i + 1] & 0xFC) << 3) | (pix[i + 2] >> 3)
                row[j] = v >> 8
                row[j + 1] = v & 255
                j += 2
            off = y * self.stride
            mm[off:off + W * 2] = bytes(row)

    def resume(self):
        """Re-acquire focus + framebuffer after the daemon revoked them."""
        try:
            self._acquire_surface()
        except (RuntimeError, OSError, queue.Empty, KeyError):
            pass  # daemon UI still busy; stay suspended, try again later

    # ------------------------------------------------------------------
    # Button interface (duck-types hw.Button)
    def pressed(self) -> bool:
        with self._lock:
            if self._press_edges > 0:
                self._press_edges -= 1
                return True
        return False

    def value(self) -> int:
        return 1 if self._button_down else 0

    # ------------------------------------------------------------------
    # Extras: status LED + backlight (best effort — never fatal)
    def led(self, rgb, duration_ms: int = 0):
        try:
            r, g, b = rgb
            if duration_ms:
                self._request("led.fade", {"r": r, "g": g, "b": b,
                                           "duration_ms": duration_ms}, timeout=2.0)
            else:
                self._request("led.set", {"r": r, "g": g, "b": b}, timeout=2.0)
        except (RuntimeError, OSError, queue.Empty):
            pass

    def backlight(self, brightness: int):
        try:
            self._request("backlight.set", {"brightness": brightness}, timeout=2.0)
        except (RuntimeError, OSError, queue.Empty):
            pass

    def close(self):
        try:
            self._request("app.focus.release", {"app_id": self.app_id}, timeout=2.0)
        except (RuntimeError, OSError, queue.Empty):
            pass
        for obj in (self._mm, self._fb, self.sock):
            try:
                if obj is not None:
                    obj.close()
            except OSError:
                pass
