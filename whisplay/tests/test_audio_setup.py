"""Tests for setup_audio.sh and --device auto resolution.

The shell script runs against stub arecord/aplay/amixer/alsactl binaries so
the full detect -> write-config -> verify flow is exercised without ALSA.
"""
import os
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from companion.audio import resolve_device

SCRIPT = Path(__file__).resolve().parents[1] / "setup" / "setup_audio.sh"

ARECORD_L = """**** List of CAPTURE Hardware Devices ****
card 0: audiocodec [audiocodec], device 0: sun55i-a733 [sun55i-a733]
card 1: Device [USB PnP Sound Device], device 0: USB Audio [USB Audio]
"""
APLAY_L = """**** List of PLAYBACK Hardware Devices ****
card 0: audiocodec [audiocodec], device 0: sun55i-a733 [sun55i-a733]
"""


def _stub(dir: Path, name: str, body: str):
    p = dir / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


def _stub_bins(dir: Path, capture_ok=True, cards=True):
    _stub(dir, "arecord",
          f'if [ "$1" = "-l" ]; then cat <<EOF\n{ARECORD_L if cards else ""}EOF\n'
          f'else exit {0 if capture_ok else 1}; fi\n')
    _stub(dir, "aplay", f'cat <<EOF\n{APLAY_L if cards else ""}EOF\n')
    _stub(dir, "amixer", "exit 0\n")
    _stub(dir, "alsactl", "exit 0\n")


def _run(tmp_path, capture_ok=True, cards=True, boot_env=None, overlay_dir=None):
    bins = tmp_path / "bin"
    bins.mkdir(exist_ok=True)
    _stub_bins(bins, capture_ok, cards)
    env = dict(os.environ)
    env["PATH"] = f"{bins}:{env['PATH']}"
    env["ASOUND_CONF"] = str(tmp_path / "asound.conf")
    env["BOOT_ENV"] = str(boot_env) if boot_env else "/nonexistent-boot-env"
    env["OVERLAY_DIRS"] = str(overlay_dir) if overlay_dir else "/nonexistent-overlays"
    return subprocess.run(["bash", str(SCRIPT), "apply"], env=env,
                          capture_output=True, text=True, timeout=30)


def test_setup_writes_shared_config_for_a733_codec(tmp_path):
    proc = _run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    conf = (tmp_path / "asound.conf").read_text()
    # Prefers the on-board audiocodec (card 0) over USB (card 1).
    assert 'pcm "hw:0,0"' in conf
    assert "dsnoop" in conf and "whisplay_in" in conf and "whisplay_out" in conf
    assert "capture via whisplay_in: OK" in proc.stdout


def test_setup_falls_back_to_exclusive_when_dsnoop_fails(tmp_path):
    proc = _run(tmp_path, capture_ok=False)
    assert proc.returncode == 0, proc.stderr
    conf = (tmp_path / "asound.conf").read_text()
    assert "EXCLUSIVE" in conf and "type dsnoop" not in conf
    assert "WARNING" in proc.stdout


def test_setup_enables_i2s_overlay_when_no_cards(tmp_path):
    boot_env = tmp_path / "orangepiEnv.txt"
    boot_env.write_text("verbosity=1\noverlays=spi3-cs0-spidev\n")
    overlays = tmp_path / "overlay"
    overlays.mkdir()
    (overlays / "sun55i-a733-i2s2.dtbo").write_bytes(b"")
    proc = _run(tmp_path, cards=False, boot_env=boot_env, overlay_dir=overlays)
    assert proc.returncode == 0, proc.stderr
    assert "REBOOT REQUIRED" in proc.stdout
    text = boot_env.read_text()
    assert "i2s2" in text and "spi3-cs0-spidev" in text  # existing overlay kept
    assert (tmp_path / "orangepiEnv.txt.pre-whisplay.bak").exists()


def test_setup_backs_up_foreign_asound_conf(tmp_path):
    (tmp_path / "asound.conf").write_text("pcm.!default { type hw card 5 }\n")
    proc = _run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "asound.conf.pre-whisplay.bak").read_text().startswith("pcm.!default")


# ---------------------------------------------------------------- app side
def test_resolve_device_prefers_shared_pcm(tmp_path):
    conf = tmp_path / "asound.conf"
    conf.write_text("pcm.whisplay_in { type plug }\n")
    assert resolve_device("auto", str(conf)) == "whisplay_in"


def test_resolve_device_passthrough_and_fallback(tmp_path, monkeypatch):
    assert resolve_device("plughw:1,0", str(tmp_path / "missing")) == "plughw:1,0"
    import companion.audio as audio_mod

    class FakeDone:
        stdout = ARECORD_L

    monkeypatch.setattr(audio_mod.subprocess, "run", lambda *a, **k: FakeDone())
    assert resolve_device("auto", str(tmp_path / "missing")) == "plughw:0,0"

    def boom(*a, **k):
        raise OSError("no arecord")

    monkeypatch.setattr(audio_mod.subprocess, "run", boom)
    assert resolve_device("auto", str(tmp_path / "missing")) == "default"
