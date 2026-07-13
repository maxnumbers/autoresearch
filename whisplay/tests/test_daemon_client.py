"""Tests for the PiSugar whisplay-daemon client against a mock daemon."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from companion.daemon_client import DaemonClient, H, W


class MockDaemon(threading.Thread):
    """Speaks the whisplay-daemon line-JSON protocol on a unix socket."""

    def __init__(self, sock_path: Path, fb_path: Path, stride: int = 486):
        super().__init__(daemon=True)
        self.stride = stride
        self.fb_path = fb_path
        fb_path.write_bytes(b"\x00" * (stride * H))
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(sock_path))
        self.srv.listen(2)
        self.conn = None
        self.requests = []
        self.focus_acquires = 0

    def run(self):
        self.conn, _ = self.srv.accept()
        f = self.conn.makefile("rwb", buffering=0)
        for raw in f:
            msg = json.loads(raw.decode())
            cmd = msg.get("cmd")
            self.requests.append(cmd)
            payload = {}
            if cmd == "app.focus.acquire":
                self.focus_acquires += 1
                payload = {"session_token": f"tok{self.focus_acquires}"}
            elif cmd == "framebuffer.acquire":
                payload = {"buffer_handle": str(self.fb_path), "stride": self.stride}
            f.write((json.dumps({"ok": True, "payload": payload}) + "\n").encode())

    def push_event(self, name):
        self.conn.sendall((json.dumps({"event": name, "payload": {}}) + "\n").encode())


def _wait(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert cond()


def _client(tmp_path):
    sock = tmp_path / "daemon.sock"
    daemon = MockDaemon(sock, tmp_path / "fb.bin")
    daemon.start()
    client = DaemonClient(str(sock))
    return daemon, client


def test_register_and_rgb565_frame_with_stride(tmp_path):
    daemon, client = _client(tmp_path)
    assert client.stride == 486
    img = Image.new("RGB", (W, H), (0, 0, 0))
    img.putpixel((0, 0), (255, 0, 0))    # pure red -> 0xF800 big-endian
    img.putpixel((1, 1), (0, 255, 0))    # pure green -> 0x07E0
    client.show(img)
    fb = (tmp_path / "fb.bin").read_bytes()
    assert fb[0:2] == b"\xf8\x00"
    row1 = client.stride  # second row honors the daemon's stride, not W*2
    assert fb[row1 + 2:row1 + 4] == b"\x07\xe0"
    assert "app.register" in daemon.requests and "events.subscribe" in daemon.requests
    client.close()


def test_button_events_map_to_press_edges(tmp_path):
    daemon, client = _client(tmp_path)
    assert not client.pressed()
    daemon.push_event("button_pressed")
    _wait(lambda: client.value() == 1)
    assert client.pressed()          # one edge per press event
    assert not client.pressed()
    daemon.push_event("button_released")
    _wait(lambda: client.value() == 0)
    client.close()


def test_focus_revoke_suspends_until_resume(tmp_path):
    daemon, client = _client(tmp_path)
    daemon.push_event("app_focus_revoked")
    _wait(lambda: client.suspended)
    client.show(Image.new("RGB", (W, H)))  # must be a no-op, not a crash
    client.resume()
    assert not client.suspended
    assert daemon.focus_acquires == 2      # re-acquired a fresh session
    client.close()


def test_exit_gesture_sets_flag(tmp_path):
    daemon, client = _client(tmp_path)
    daemon.push_event("app_exit_requested")
    _wait(lambda: client.exit_requested)
    client.close()
