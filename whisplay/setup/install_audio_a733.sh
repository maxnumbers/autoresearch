#!/usr/bin/env bash
# Whisplay HAT driver install dispatcher for Allwinner A733 boards.
#
#   Orange Pi Zero 3W  -> our pinout-adapted installer (TWI0, no PB4 claim)
#                         + patch PiSugar's runtime so whisplay-daemon (the
#                         settings service) supports this board
#   Radxa Cubie A7Z    -> PiSugar's official installer (TWI7, PB4 MCLK)
#
# Both paths finish with the shared dsnoop/dmix ALSA layer so the companion
# app, the whisplay-daemon volume page, and the ASR service can hold the
# mic/speaker open at the same time.
#
# Usage: sudo bash install_audio_a733.sh [pisugar-checkout-dir]
set -uo pipefail

CHECKOUT="${1:-/root/PiSugar-Whisplay}"
HERE="$(cd "$(dirname "$0")" && pwd)"
MODEL="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"

if [ "$(id -u)" != 0 ]; then
    echo "run as root (sudo bash $0)"; exit 1
fi
echo "board: $MODEL"

ensure_checkout() {
    if [ ! -d "$CHECKOUT" ]; then
        echo "== cloning PiSugar/Whisplay =="
        git clone --depth 1 https://github.com/PiSugar/Whisplay.git "$CHECKOUT" || return 1
    fi
}

case "$(echo "$MODEL" | tr '[:upper:]' '[:lower:]')" in
*orange*)
    echo "== Orange Pi Zero 3W path =="
    bash "$HERE/install_audio_opi_zero3w.sh"
    if ensure_checkout; then
        echo "== patching PiSugar runtime for the Orange Pi Zero 3W pinout =="
        find "$CHECKOUT" -name whisplay.py -path "*runtime*" | while read -r f; do
            python3 "$HERE/patch_pisugar_opi_zero3w.py" "$f" || true
        done
        # If the daemon was installed before this patch, refresh it.
        if systemctl list-unit-files 2>/dev/null | grep -q whisplay-daemon; then
            echo "   whisplay-daemon is installed — reinstall/restart it so the"
            echo "   patched runtime takes effect:"
            echo "   sudo bash $CHECKOUT/daemon/install_whisplay_daemon_service.sh"
        else
            echo "   to install the settings service (daemon):"
            echo "   sudo bash $CHECKOUT/daemon/install_whisplay_daemon_service.sh"
        fi
    fi
    ;;
*cubie*|*radxa*)
    echo "== Radxa Cubie A7Z path (PiSugar official installer) =="
    ensure_checkout || { echo "clone failed"; exit 1; }
    cd "$CHECKOUT"
    if [ -f script/install_radxa_cubie_a7z.sh ]; then
        bash script/install_radxa_cubie_a7z.sh
    elif [ -f install_driver.sh ]; then
        bash install_driver.sh
    else
        echo "PiSugar installer not found in $CHECKOUT — repo layout changed?"
        exit 1
    fi
    echo "== layering shared ALSA config (dsnoop/dmix) =="
    bash "$HERE/setup_audio.sh" apply
    ;;
*)
    echo "unrecognized board '$MODEL'."
    echo "  Orange Pi Zero 3W: sudo bash $HERE/install_audio_opi_zero3w.sh"
    echo "  Radxa Cubie A7Z:   clone PiSugar/Whisplay and run their installer"
    exit 1
    ;;
esac

cat <<'EOF'
== done ==
If overlays were just enabled you must REBOOT before the codec appears.
After reboot, verify with:
    cat /proc/asound/cards
    setup_audio.sh check
Note: the A733 I2S clock only supports the 48 kHz family (8/16/32/48 kHz).
EOF
