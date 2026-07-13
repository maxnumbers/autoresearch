#!/usr/bin/env python3
"""Whisplay Companion — a hands-free, Tamagotchi-style voice companion.

The original app needed the (flaky) button for everything.  This one is
fully voice-driven:

  "wake up" / its name  -> companion wakes, listens for a command
  just talk             -> dictation starts (default mode)
  "type" / "note"       -> explicit mode
  "stop stop"           -> ends the session, back to sleep
  "status" "evolve" "stay" "free" "resurrect" "new egg" -> companion care

Transcription stays streaming (live partials on the LCD) but text is only
*committed* — typed over BLE / saved to the note — when the ASR finalizes a
segment at a natural pause.  Finals carry the model's bulk-quality
punctuation, so no more run-on sentences and no dead time either: audio
captured while a segment finalizes is carried into the next segment.
"""
from __future__ import annotations
import argparse
import datetime as dt
import json
import os
import select
import signal
import subprocess
import time
import traceback
from pathlib import Path

from companion import species
from companion.asr import SegmentStream, wait_for_socket
from companion.audio import Mic, PreRoll, SpeechGate
from companion.daemon_client import DEFAULT_SOCKET, DaemonClient
from companion.hw import HAVE_HW, LCD, Button, RGBLed
from companion.state import Companion
from companion.store import Store
from companion.textproc import PhraseSpotter, TranscriptBuilder, find_phrase, parse_command
from companion.ui import AFFINITY_COLOR, UI

RX_HANDLE = "0x000e"


def log(event: str, **kw):
    print(" ".join([f"event={event}"] + [f"{k}={json.dumps(v) if isinstance(v, str) else v}"
                                         for k, v in kw.items()]), flush=True)


class BLEKeyboard:
    def __init__(self, addr: str, delay_s: float, enabled: bool):
        self.addr = addr
        self.delay_s = delay_s
        self.enabled = enabled

    def type(self, text: str, pump=None):
        """Type text on the host. `pump` is called between chunks so the mic
        keeps draining while gatttool round-trips (no lost audio)."""
        if not text:
            return
        if not self.enabled:
            log("ble_disabled_would_type", text=text)
            return
        data = text.encode()
        chunks = []
        while data:
            part = data[:15]
            while True:
                try:
                    part.decode()
                    break
                except UnicodeDecodeError:
                    part = part[:-1]
            chunks.append(part)
            data = data[len(part):]
        for idx, part in enumerate(chunks):
            payload = (b"TYPE:" + part).hex()
            ok = False
            out = ""
            for attempt in range(3):
                p = subprocess.run(["gatttool", "-t", "random", "-b", self.addr,
                                    "--char-write-req", "--handle", RX_HANDLE, "--value", payload],
                                   text=True, capture_output=True, timeout=12)
                out = (p.stdout + p.stderr).strip()
                ok = p.returncode == 0 and "fail" not in out.lower() and "error" not in out.lower()
                if ok:
                    break
                time.sleep(0.2 * (attempt + 1))
            if not ok:
                raise RuntimeError("BLE send failed")
            if pump:
                pump()
            time.sleep(self.delay_s)


class App:
    def __init__(self, args):
        self.args = args
        Path(args.workdir).mkdir(parents=True, exist_ok=True)
        self.daemon = None
        self.lcd = self._make_display(args)
        self.ui = UI(self.lcd)
        self.button = None
        if self.daemon:
            # The daemon owns the physical button and forwards press events.
            self.button = self.daemon
        elif args.button_enabled and HAVE_HW:
            try:
                self.button = Button(args.button_gpiochip, args.button_line)
            except Exception as e:
                log("button_unavailable", error=str(e))  # expected on flaky power
        self.rgb = None
        if not self.daemon and HAVE_HW and args.rgb_lines:
            try:
                self.rgb = RGBLed(args.rgb_lines)
            except Exception as e:
                log("rgb_unavailable", error=str(e))
        self.store = Store(args.db, args.notes_dir)
        self.companion = Companion(Path(args.workdir) / "companion.json")
        self.ble = BLEKeyboard(args.addr, args.ble_delay_s, enabled=not args.no_ble)
        self.mic = None
        self.gate = SpeechGate(args.speech_rms, hang_s=0.35)
        self.stop = False
        self.stop_spotter = PhraseSpotter({"stop": [args.stop_phrase]})
        self._seq = 0

    def _make_display(self, args):
        """Pick the display backend.

        auto: PiSugar whisplay-daemon if its socket is up (the daemon owns
        the LCD and provides the WiFi/Bluetooth/volume settings pages),
        else direct SPI, else mock (dev machines / tests).
        """
        choice = "mock" if args.mock_lcd else args.display
        if choice == "auto":
            choice = "daemon" if os.path.exists(args.daemon_socket) else \
                ("direct" if HAVE_HW else "mock")
        if choice == "daemon":
            try:
                self.daemon = DaemonClient(args.daemon_socket)
                log("display", backend="daemon", stride=self.daemon.stride)
                return self.daemon
            except (OSError, RuntimeError, KeyError) as e:
                log("daemon_unavailable", error=str(e))
                choice = "direct" if HAVE_HW else "mock"
        if choice == "direct" and HAVE_HW:
            log("display", backend="direct")
            return LCD(args.lcd_gpiochip, args.dc_line, args.rst_line, args.led_line,
                       args.spi_bus, args.spi_dev, args.spi_speed)
        log("display", backend="mock")
        return None

    def _led(self, rgb, fade_ms: int = 200):
        if self.daemon:
            self.daemon.led(rgb, duration_ms=fade_ms)
        elif self.rgb:
            try:
                self.rgb.set(rgb)
            except Exception as e:
                log("rgb_error", error=str(e))
                self.rgb = None

    def _daemon_housekeeping(self):
        """React to daemon-side control events (quad-click exit, app switch)."""
        if not self.daemon:
            return
        if self.daemon.exit_requested or not self.daemon.alive:
            log("daemon_exit_requested")
            self.stop = True

    # ------------------------------------------------------------------
    # Audio plumbing
    def _pump_mic(self, carry: list):
        pcm = self.mic.read()
        if pcm:
            carry.append(pcm)

    def run_segment(self, idle_timeout_s: float, max_s: float, pause_s: float,
                    preroll: bytes = b"", on_partial=None, spotter: PhraseSpotter = None):
        """Run one ASR segment against live mic audio.

        Returns (final_text, reason, carry_pcm) where reason is one of
        'pause', 'timeout', 'max', 'button', 'shutdown', or 'spotted:<label>'.
        carry_pcm is audio captured while waiting for the final — it seeds the
        next segment so nothing said between segments is lost.
        """
        self._seq += 1
        stream = SegmentStream(self.args.stream_socket, f"seg-{self._seq}", self.args.asr_timeout)
        started = time.monotonic()
        had_speech = False
        reason = "pause"
        carry: list[bytes] = []
        try:
            if preroll:
                stream.feed(preroll)
                if self.gate.update(preroll[-3200:], started):
                    had_speech = True
            while not self.stop:
                now = time.monotonic()
                r, _, _ = select.select([self.mic.fileno(), stream.fileno()], [], [], 0.05)
                if self.mic.fileno() in r:
                    pcm = self.mic.read()
                    if pcm:
                        stream.feed(pcm)
                        if self.gate.update(pcm, now):
                            had_speech = True
                if stream.poll() and on_partial:
                    on_partial(stream.partial)
                if stream.error:
                    raise RuntimeError(stream.error)
                if spotter and stream.partial:
                    label = spotter.spot(stream.partial)
                    if label:
                        reason = f"spotted:{label}"
                        break
                if had_speech and self.gate.silence_for(now) >= pause_s:
                    reason = "pause"
                    break
                if not had_speech and now - started >= idle_timeout_s:
                    reason = "timeout"
                    break
                if now - started >= max_s:
                    reason = "max"
                    break
                if self.button and self.button.pressed():
                    reason = "button"
                    break
            if self.stop:
                reason = "shutdown"
            stream.finish(reason)
            deadline = time.monotonic() + self.args.final_wait_s
            while stream.final is None and time.monotonic() < deadline:
                stream.poll()
                self._pump_mic(carry)
                time.sleep(0.02)
            final = stream.final if stream.final is not None else stream.partial
        finally:
            stream.close()
        return final or "", reason, b"".join(carry)

    # ------------------------------------------------------------------
    # Dictation / note session
    def session(self, mode: str, initial_text: str = "", initial_carry: bytes = b""):
        started_iso = dt.datetime.now().astimezone().isoformat()
        started = time.monotonic()
        builder = TranscriptBuilder()
        carry = initial_carry
        last_render = 0.0
        stopped_by_phrase = False

        def commit(text: str, long_pause: bool):
            nonlocal carry
            appended = builder.add(text, long_pause=long_pause)
            if appended and mode == "type":
                pump_buf: list[bytes] = []
                self.ble.type(appended, pump=lambda: self._pump_mic(pump_buf))
                carry += b"".join(pump_buf)
            return appended

        def on_partial(partial: str):
            nonlocal last_render
            now = time.monotonic()
            if now - last_render > 0.3:
                remaining = int(self.args.max_seconds - (now - started))
                footer = (f"{remaining}s left · say \"{self.args.stop_phrase}\""
                          if remaining <= self.args.warn_remaining_s else "")
                self.ui.session(self.companion, mode, builder.text, partial,
                                self.gate.meter(), int(now * 3), footer)
                last_render = now

        if self.daemon and self.daemon.suspended:
            self.daemon.resume()
        self._led(AFFINITY_COLOR["logic" if mode == "type" else "dream"])
        if initial_text:
            commit(initial_text, long_pause=True)
        self.ui.session(self.companion, mode, builder.text, "", 0, 0)

        while not self.stop:
            now = time.monotonic()
            if now - started >= self.args.max_seconds:
                break
            final, reason, carry = self.run_segment(
                idle_timeout_s=self.args.session_idle_end_s,
                max_s=min(30.0, self.args.max_seconds - (now - started)),
                pause_s=self.args.pause_s,
                preroll=carry, on_partial=on_partial, spotter=self.stop_spotter)
            if reason.startswith("spotted:stop") or find_phrase(final, self.args.stop_phrase) is not None:
                cut = find_phrase(final, self.args.stop_phrase)
                if cut is not None:
                    commit(final[:cut], long_pause=True)
                stopped_by_phrase = True
                break
            if final:
                # Short pauses get joined into the sentence; long silences end it.
                commit(final, long_pause=self.gate.silence_for(time.monotonic()) >= self.args.pause_s * 1.5)
            if reason in ("timeout", "button", "shutdown"):
                break
            self.ui.session(self.companion, mode, builder.text, "", self.gate.meter(),
                            int(time.monotonic() * 3))

        transcript = builder.text.strip()
        duration = time.monotonic() - started
        if not transcript:
            log("empty_session", mode=mode, duration_s=round(duration, 2))
            return
        sid, stats = self.store.save_session(mode, started_iso, duration, transcript, "ok")
        note_path = self.store.save_note(sid, transcript) if mode == "note" else ""
        gains = self.companion.gain(transcript)
        ready = self.companion.evolution_ready()
        log("session_saved", id=sid, mode=mode, words=stats["words"],
            duration_s=round(duration, 2), stop_phrase=stopped_by_phrase,
            evo_ready=ready, note_path=note_path)
        self.ui.summary(self.companion, mode, stats, gains, ready)
        time.sleep(2.0)

    # ------------------------------------------------------------------
    # Wake word listening (idle)
    def wake_spotter(self) -> PhraseSpotter:
        c = self.companion.active
        phrases = {"wake": ["wake up", "wake up buddy"]}
        if c:
            phrases["wake"] += species.wake_aliases(c["starter"])
        return PhraseSpotter(phrases)

    def idle_loop(self):
        """Sleep on screen, one ear open.  Returns 'wake' | 'button' | None."""
        spotter = self.wake_spotter()
        preroll = PreRoll(0.7)
        frame = 0
        last_render = 0.0
        self._led((10, 8, 30), fade_ms=600)  # dim night-light while asleep
        while not self.stop:
            self._daemon_housekeeping()
            now = time.monotonic()
            if now - last_render > 0.6:
                self.ui.idle(self.companion, frame, self.companion.evolution_ready(),
                             self.gate.meter())
                frame += 1
                last_render = now
            if self.button and self.button.pressed():
                return "button"
            r, _, _ = select.select([self.mic.fileno()], [], [], 0.08)
            if self.mic.fileno() not in r:
                continue
            pcm = self.mic.read()
            if not pcm:
                continue
            preroll.add(pcm)
            if not self.gate.update(pcm, now):
                continue
            # Sound! Spin up a short ASR segment and look for the wake word.
            final, reason, _carry = self.run_segment(
                idle_timeout_s=2.5, max_s=8.0, pause_s=0.9,
                preroll=preroll.drain(), spotter=spotter)
            woke = reason == "spotted:wake" or (final and spotter.spot(final) == "wake")
            log("wake_probe", reason=reason, text=final, woke=bool(woke))
            if woke:
                return "wake"
        return None

    # ------------------------------------------------------------------
    # Awake: command window
    def command_loop(self):
        if self.daemon and self.daemon.suspended:
            self.daemon.resume()  # wake word reclaims the screen politely
        self._led(AFFINITY_COLOR[self.companion.form_affinity()])
        frame = 0
        deadline = time.monotonic() + self.args.command_window_s
        carry = b""
        while not self.stop and time.monotonic() < deadline:
            self.ui.listening(self.companion, frame, self.gate.meter())
            frame += 1
            final, reason, carry = self.run_segment(
                idle_timeout_s=max(0.5, deadline - time.monotonic()), max_s=12.0,
                pause_s=self.args.pause_s, preroll=carry,
                on_partial=lambda p: self.ui.listening(self.companion, int(time.monotonic() * 3),
                                                       self.gate.meter(), prompt=p[-28:]))
            if reason in ("shutdown", "button"):
                return
            if not final:
                if reason == "timeout":
                    break
                continue
            cmd, rest = parse_command(final)
            log("command", text=final, command=cmd or "dictation")
            if cmd == "sleep":
                return
            if cmd in ("type", "note"):
                self.session(cmd, initial_carry=carry)
                return
            if cmd == "status":
                self.ui.status(self.companion)
                time.sleep(4.0)
                deadline = time.monotonic() + self.args.command_window_s
                continue
            if cmd == "evolve":
                self.handle_evolve()
                deadline = time.monotonic() + self.args.command_window_s
                continue
            if cmd in ("stay", "free"):
                self.companion.set_locked(cmd == "stay")
                self.ui.farewell_return(self.companion,
                                        "STAYING PUT" if cmd == "stay" else "GROWING AGAIN",
                                        "form locked, still earning XP" if cmd == "stay"
                                        else "evolution unlocked")
                time.sleep(2.0)
                deadline = time.monotonic() + self.args.command_window_s
                continue
            if cmd == "resurrect":
                name = rest[0] if rest and rest[0] in species.starter_names() else None
                revived = self.companion.resurrect(name)
                if revived:
                    self.ui.farewell_return(self.companion, "WELCOME BACK", f"{revived} has returned")
                else:
                    self.ui.farewell_return(self.companion, "NO ECHOES", "the hall of memories is empty")
                time.sleep(2.4)
                return
            if cmd == "new_egg":
                self.companion.retire()
                self.adoption_loop()
                return
            # No command: the user just started talking. Treat it as dictation.
            self.session(self.args.wake_default_mode, initial_text=final, initial_carry=carry)
            return

    def handle_evolve(self):
        if self.companion.active["locked"]:
            self.ui.farewell_return(self.companion, "FORM LOCKED", 'say "free" first to grow again')
            time.sleep(2.4)
            return
        if not self.companion.evolution_ready():
            cur, need = self.companion.xp_progress()
            self.ui.farewell_return(self.companion, "NOT YET...",
                                    f"{need - cur} more words to go")
            time.sleep(2.4)
            return
        c = self.companion.active
        before = (self.companion.form_seed(), self.companion.form_hue(),
                  c["stage"], self.companion.form_affinity())
        old, new = self.companion.evolve()
        log("evolved", old=old, new=new, branch=c["path"][-1])
        self.ui.ceremony(before, self.companion, old, new)
        time.sleep(1.5)

    # ------------------------------------------------------------------
    # First boot / adoption
    def adoption_loop(self):
        names = species.starter_names()
        spotter = PhraseSpotter({n: species.wake_aliases(n) for n in names})
        preroll = PreRoll(0.7)
        idx = 0
        frame = 0
        last_flip = time.monotonic()
        self.ui.adopt(names[idx], idx, len(names), frame)
        while not self.stop:
            now = time.monotonic()
            if now - last_flip > 3.5:
                idx = (idx + 1) % len(names)
                last_flip = now
            self.ui.adopt(names[idx], idx, len(names), frame)
            frame += 1
            if self.button and self.button.pressed():
                # Single press browses, double press adopts — the only two
                # gestures the one-button hardware supports.
                if self._double_click():
                    chosen = names[idx]
                    break
                idx = (idx + 1) % len(names)
                last_flip = time.monotonic()
                continue
            r, _, _ = select.select([self.mic.fileno()], [], [], 0.25)
            if self.mic.fileno() not in r:
                continue
            pcm = self.mic.read()
            if not pcm:
                continue
            preroll.add(pcm)
            if not self.gate.update(pcm, now):
                continue
            final, reason, _ = self.run_segment(idle_timeout_s=2.5, max_s=6.0, pause_s=0.9,
                                                preroll=preroll.drain(), spotter=spotter)
            label = (reason.split(":", 1)[1] if reason.startswith("spotted:")
                     else spotter.spot(final))
            if label:
                chosen = label
                break
            last_flip = time.monotonic()  # give the person time after a miss
        else:
            return
        self.companion.hatch(chosen)
        log("adopted", starter=chosen)
        self.ui.farewell_return(self.companion, f"{chosen.upper()}!",
                                "your companion hatched — say its name")
        time.sleep(3.0)

    # ------------------------------------------------------------------
    def run(self):
        self.ui.boot()
        wait_for_socket(self.args.stream_socket, self.args.ready_timeout_s,
                        on_wait=lambda: self.ui.boot("the speech model is stretching..."))
        self.mic = Mic(self.args.device, self.args.arecord_cmd)
        log("ready", device=self.mic.device, socket=self.args.stream_socket,
            companion=self.companion.form_name() if self.companion.active else None)

        if self.args.script:
            self._run_script()
            return

        if not self.companion.active:
            self.adoption_loop()
        while not self.stop:
            try:
                why = self.idle_loop()
                if why == "wake":
                    self.command_loop()
                elif why == "button":
                    # Classic fallback: 1 click TYPE, 2 clicks NOTE.
                    mode = "note" if self._double_click() else "type"
                    self.session(mode)
            except Exception as e:
                log("error", error=str(e), traceback=traceback.format_exc())
                self._led((255, 60, 60))
                self.ui.error(str(e)[:120])
                time.sleep(2.5)

    def _double_click(self) -> bool:
        deadline = time.monotonic() + self.args.double_click_s
        while time.monotonic() < deadline:
            if self.button and self.button.pressed():
                return True
            time.sleep(0.02)
        return False

    def _run_script(self):
        """Test harness: --script 'adopt:ember,type,note,evolve,status'."""
        for action in [a.strip() for a in self.args.script.split(",") if a.strip()]:
            log("script_action", action=action)
            if action.startswith("adopt:"):
                self.companion.hatch(action.split(":", 1)[1])
            elif action in ("type", "note"):
                self.session(action)
            elif action == "evolve":
                self.handle_evolve()
            elif action == "status":
                self.ui.status(self.companion)
            elif action == "idle_once":
                self.idle_loop()
            elif action == "command":
                self.command_loop()

    def close(self):
        seen = set()
        for obj in (self.mic, self.button, self.rgb, self.lcd):  # button may BE the daemon
            try:
                if obj and id(obj) not in seen:
                    seen.add(id(obj))
                    obj.close()
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--device", default="plughw:CARD=Device,DEV=0")
    ap.add_argument("--arecord-cmd", default="", help="override mic command (testing)")
    ap.add_argument("--stream-socket", default="/tmp/a733-nemotron1120-streaming.sock")
    ap.add_argument("--addr", default="CD:D3:F0:29:E0:D3")
    ap.add_argument("--workdir", default="/root/whisplay-companion")
    ap.add_argument("--db", default="/root/whisplay-companion/usage.sqlite3")
    ap.add_argument("--notes-dir", default="/root/whisplay-companion/notes")
    ap.add_argument("--max-seconds", type=float, default=240)
    ap.add_argument("--warn-remaining-s", type=int, default=25)
    ap.add_argument("--asr-timeout", type=float, default=90)
    ap.add_argument("--final-wait-s", type=float, default=6)
    ap.add_argument("--pause-s", type=float, default=0.8,
                    help="silence that finalizes a segment (punctuation commit point)")
    ap.add_argument("--session-idle-end-s", type=float, default=20,
                    help="end a session after this much total silence")
    ap.add_argument("--command-window-s", type=float, default=10)
    ap.add_argument("--speech-rms", type=float, default=500.0)
    ap.add_argument("--stop-phrase", default="stop stop")
    ap.add_argument("--wake-default-mode", choices=("type", "note"), default="type")
    ap.add_argument("--double-click-s", type=float, default=0.45)
    ap.add_argument("--ble-delay-s", type=float, default=0.03)
    ap.add_argument("--ready-timeout-s", type=float, default=45.0)
    ap.add_argument("--button-enabled", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--display", choices=("auto", "daemon", "direct", "mock"), default="auto",
                    help="daemon = render via PiSugar whisplay-daemon")
    ap.add_argument("--daemon-socket", default=DEFAULT_SOCKET)
    ap.add_argument("--mock-lcd", action="store_true", help="same as --display mock")
    ap.add_argument("--no-ble", action="store_true")
    ap.add_argument("--script", default="", help="test actions, e.g. adopt:ember,type,note")
    ap.add_argument("--lcd-gpiochip", default="gpiochip0")
    ap.add_argument("--dc-line", type=int, default=33)
    ap.add_argument("--rst-line", type=int, default=36)
    ap.add_argument("--led-line", type=int, default=139)
    ap.add_argument("--spi-bus", type=int, default=3)
    ap.add_argument("--spi-dev", type=int, default=0)
    ap.add_argument("--spi-speed", type=int, default=24000000)
    ap.add_argument("--button-gpiochip", default="gpiochip0")
    ap.add_argument("--button-line", type=int, default=32)
    ap.add_argument("--rgb-lines", default="0:96,1:3,1:2",
                    help="HAT RGB LED as chip:line for R,G,B (Orange Pi Zero 3W"
                         " default: PD0,PL3,PL2). Empty string disables.")
    args = ap.parse_args()
    app = App(args)

    def stop(_sig, _frame):
        app.stop = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        app.run()
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
