#!/usr/bin/env bash
# One-shot Whisplay HAT driver install for Allwinner A733 boards
# (Radxa Cubie A7Z and other A733/sun60iw2p1 boards).
#
# The HAT's audio is a WM8960 codec on I2C + I2S; on A733 the kernel only
# sees it after PiSugar's device-tree overlays and codec module are in
# place.  Rather than re-implementing that, this script runs the official
# installer from https://github.com/PiSugar/Whisplay (which compiles
# wm8960-cubie-a7z.dts, enables the TWI7/I2S0 + SPI overlays, installs
# snd-soc-wm8960, sets mixer defaults, and adds the wm8960-fix.service
# boot-time rebind), then layers our shared dsnoop/dmix ALSA config on top
# so the companion app, the whisplay-daemon (volume/settings pages), and
# the ASR service can all use audio at the same time.
#
# Usage: sudo bash install_audio_a733.sh [checkout-dir]
set -euo pipefail

CHECKOUT="${1:-/root/PiSugar-Whisplay}"
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ "$(id -u)" != 0 ]; then
    echo "run as root (sudo bash $0)"; exit 1
fi

if [ ! -d "$CHECKOUT" ]; then
    echo "== cloning PiSugar/Whisplay =="
    git clone --depth 1 https://github.com/PiSugar/Whisplay.git "$CHECKOUT"
fi

cd "$CHECKOUT"
if [ -f script/install_radxa_cubie_a7z.sh ]; then
    echo "== running PiSugar A733 driver installer =="
    bash script/install_radxa_cubie_a7z.sh
elif [ -f install_driver.sh ]; then
    echo "== running PiSugar unified driver installer =="
    bash install_driver.sh
else
    echo "PiSugar installer not found in $CHECKOUT — repo layout changed?"
    exit 1
fi

echo "== layering shared ALSA config (dsnoop/dmix) =="
bash "$HERE/setup_audio.sh" apply

cat <<'EOF'
== done ==
If overlays were just enabled you must REBOOT before the codec appears.
After reboot, verify with:
    cat /proc/asound/cards            # expect the wm8960 sound card
    /root/whisplay-companion/setup/setup_audio.sh check
Note: the A733 I2S clock only supports the 48 kHz family
(8/16/32/48 kHz) — avoid 44.1 kHz, it will distort.
EOF
