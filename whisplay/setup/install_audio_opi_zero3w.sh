#!/usr/bin/env bash
# Whisplay HAT audio driver install for the ORANGE PI ZERO 3W (Allwinner
# A733).  PiSugar's official installer targets the Radxa Cubie A7Z, whose
# header routing differs; this script does the same job with the Orange Pi
# Zero 3W pinout:
#
#   HAT signal        header pin   Cubie A7Z      Orange Pi Zero 3W
#   codec I2C SDA/SCL 3 / 5        TWI7 PJ22/23   TWI0 PB3/PB2
#   I2S BCLK          12           PB5            PB5   (same)
#   I2S LRCK          35           PB6            PB6   (same)
#   I2S DIN/DOUT      38 / 40      PB8/PB7        PB8/PB7 (same)
#   MCLK              36           PB4            PD2 — NOT muxable to i2s;
#                                                 PB4 here is header pin 7 =
#                                                 the HAT's LCD RESET, so it
#                                                 must not be claimed.
#
# Steps: deps -> enable TWI0 + install our wm8960-opi-zero3w.dtbo ->
# ensure snd-soc-wm8960 module -> codec probe -> mixer defaults + boot fix
# service -> shared dsnoop/dmix ALSA layer.  Run once, reboot, run again
# (the boot services self-heal the mixer/asound parts anyway).
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DTS="$HERE/wm8960-opi-zero3w.dts"
DTBO_NAME="wm8960-opi-zero3w"

say() { echo "opi-zero3w-audio: $*"; }
[ "$(id -u)" = 0 ] || { say "run as root"; exit 1; }
[ -f "$DTS" ] || { say "missing $DTS"; exit 1; }

say "[1/6] installing dependencies"
apt-get install -y device-tree-compiler alsa-utils i2c-tools >/dev/null 2>&1 || \
    say "  apt-get failed (offline?) — assuming dtc/alsa-utils/i2c-tools exist"

say "[2/6] compiling + installing device tree overlay"
TMP_DTBO="$(mktemp -u).dtbo"
if ! dtc -@ -I dts -O dtb -o "$TMP_DTBO" "$DTS" 2>/tmp/dtc.err; then
    say "  dtc failed:"; sed 's/^/    /' /tmp/dtc.err; exit 1
fi

enable_named_overlay() {  # enable a stock overlay matching $1 (e.g. twi0)
    local want="$1" d f name
    # Radxa/Orange Pi extlinux style: /boot/dtbo with .disabled suffixes
    if [ -d /boot/dtbo ]; then
        f="$(ls /boot/dtbo/*${want}*.dtbo.disabled 2>/dev/null | head -1 || true)"
        [ -n "$f" ] && mv "$f" "${f%.disabled}" && say "  enabled ${f%.disabled}" && return 0
        ls /boot/dtbo/*${want}*.dtbo >/dev/null 2>&1 && say "  $want overlay already enabled" && return 0
    fi
    # Armbian/Orange Pi OS style: orangepiEnv.txt overlays= + stock overlay dir
    for d in /boot/dtb/allwinner/overlay /boot/dtb-"$(uname -r)"/allwinner/overlay; do
        [ -d "$d" ] || continue
        f="$(ls "$d"/*${want}*.dtbo 2>/dev/null | head -1 || true)"
        [ -n "$f" ] || continue
        name="$(basename "$f" .dtbo | sed 's/^sun[0-9a-z]*-[0-9a-z]*-//')"
        if [ -f /boot/orangepiEnv.txt ]; then
            grep -q "^overlays=.*\b$name\b" /boot/orangepiEnv.txt && return 0
            cp /boot/orangepiEnv.txt /boot/orangepiEnv.txt.pre-whisplay.bak
            if grep -q '^overlays=' /boot/orangepiEnv.txt; then
                sed -i "s/^overlays=/overlays=$name /" /boot/orangepiEnv.txt
            else
                echo "overlays=$name" >> /boot/orangepiEnv.txt
            fi
            say "  enabled stock overlay $name in orangepiEnv.txt"
            return 0
        fi
    done
    say "  no stock $want overlay found — if i2cdetect shows no bus after"
    say "  reboot, TWI0 may need enabling in your image's boot config"
    return 1
}

disable_named_overlay() {  # e.g. the i2s0 dummy sound overlay
    local want="$1" f
    if [ -d /boot/dtbo ]; then
        f="$(ls /boot/dtbo/*${want}*.dtbo 2>/dev/null | head -1 || true)"
        [ -n "$f" ] && mv "$f" "$f.disabled" && say "  disabled $(basename "$f")"
    fi
    if [ -f /boot/orangepiEnv.txt ] && grep -q "^overlays=.*${want}" /boot/orangepiEnv.txt; then
        sed -i "s/\b[a-z0-9-]*${want}[a-z0-9-]*\b//g" /boot/orangepiEnv.txt
        say "  removed ${want} from orangepiEnv.txt overlays"
    fi
}

# The stock 2-channel dummy i2s0 overlay conflicts with ours.
disable_named_overlay "i2s0-2ch" || true
enable_named_overlay "twi0" || true

INSTALLED=""
if [ -d /boot/dtbo ]; then
    cp "$TMP_DTBO" "/boot/dtbo/${DTBO_NAME}.dtbo"
    INSTALLED="/boot/dtbo/${DTBO_NAME}.dtbo"
    command -v u-boot-update >/dev/null 2>&1 && u-boot-update >/dev/null 2>&1 || true
elif [ -f /boot/orangepiEnv.txt ]; then
    mkdir -p /boot/overlay-user
    cp "$TMP_DTBO" "/boot/overlay-user/${DTBO_NAME}.dtbo"
    INSTALLED="/boot/overlay-user/${DTBO_NAME}.dtbo"
    grep -q "^user_overlays=.*\b${DTBO_NAME}\b" /boot/orangepiEnv.txt || {
        if grep -q '^user_overlays=' /boot/orangepiEnv.txt; then
            sed -i "s/^user_overlays=/user_overlays=${DTBO_NAME} /" /boot/orangepiEnv.txt
        else
            echo "user_overlays=${DTBO_NAME}" >> /boot/orangepiEnv.txt
        fi
    }
else
    mkdir -p /boot/dtbo
    cp "$TMP_DTBO" "/boot/dtbo/${DTBO_NAME}.dtbo"
    INSTALLED="/boot/dtbo/${DTBO_NAME}.dtbo"
    say "  unknown boot layout — installed to /boot/dtbo; wire it into your"
    say "  bootloader config (fdtoverlays/extlinux) if audio doesn't appear"
fi
rm -f "$TMP_DTBO"
say "  overlay installed at $INSTALLED"

say "[3/6] kernel modules"
grep -q "^i2c-dev" /etc/modules 2>/dev/null || echo "i2c-dev" >> /etc/modules
grep -q "^snd-soc-wm8960" /etc/modules 2>/dev/null || echo "snd-soc-wm8960" >> /etc/modules
modprobe i2c-dev 2>/dev/null || true
if ! modinfo snd-soc-wm8960 >/dev/null 2>&1; then
    KVER="$(uname -r)"
    KO="$(find /lib/modules/$KVER -name 'snd-soc-wm8960.ko*' 2>/dev/null | head -1)"
    if [ -n "$KO" ]; then
        depmod -a
    else
        # Same approach as PiSugar's installer: build the codec module from
        # the matching mainline source against this kernel's headers.
        say "  snd-soc-wm8960 missing — attempting to build it"
        [ -d "/lib/modules/$KVER/build" ] || apt-get install -y "linux-headers-$KVER" >/dev/null 2>&1 || true
        if [ -d "/lib/modules/$KVER/build" ]; then
            B="$(mktemp -d)"; MAJOR="$(echo "$KVER" | cut -d. -f1-2)"
            ( cd "$B" &&
              wget -q "https://raw.githubusercontent.com/torvalds/linux/v${MAJOR}/sound/soc/codecs/wm8960.c" &&
              wget -q "https://raw.githubusercontent.com/torvalds/linux/v${MAJOR}/sound/soc/codecs/wm8960.h" &&
              printf 'obj-m += snd-soc-wm8960.o\nsnd-soc-wm8960-objs := wm8960.o\n' > Kbuild &&
              make -C "/lib/modules/$KVER/build" M="$B" modules >/dev/null 2>&1 &&
              make -C "/lib/modules/$KVER/build" M="$B" modules_install >/dev/null 2>&1 &&
              depmod -a ) && say "  built and installed snd-soc-wm8960" \
                          || say "  WARNING: module build failed — install linux-headers-$KVER and re-run"
            rm -rf "$B"
        else
            say "  WARNING: no kernel headers for $KVER; cannot build snd-soc-wm8960"
        fi
    fi
fi
modprobe snd-soc-wm8960 2>/dev/null || true

say "[4/6] probing for the HAT codec on I2C"
CODEC=""
for dev in /dev/i2c-*; do
    [ -e "$dev" ] || continue
    n="${dev#/dev/i2c-}"
    if i2cdetect -y "$n" 0x1a 0x1a 2>/dev/null | grep -qE '\b(1a|UU)\b'; then
        CODEC="wm8960"; say "  WM8960 found on i2c-$n"; break
    fi
    if i2cdetect -y "$n" 0x10 0x10 2>/dev/null | grep -qE '\b(10|UU)\b'; then
        CODEC="es8389"; say "  ES8389 found on i2c-$n"; break
    fi
done
if [ -z "$CODEC" ]; then
    say "  no codec visible yet — normal before the overlay reboot."
elif [ "$CODEC" = "es8389" ]; then
    say "  NOTE: this HAT revision carries the ES8389 codec. PiSugar's"
    say "  ES8389 driver currently targets Raspberry Pi only; A733 support"
    say "  needs their whisplay-soundcard driver ported. The WM8960 overlay"
    say "  installed here will not bind to it."
fi

say "[5/6] mixer defaults + boot fix service"
cat > /usr/local/sbin/whisplay-wm8960-fix.sh <<'EOF'
#!/bin/sh
# Re-bind the TWI bus (codec probe can race the twi driver at boot), reload
# the codec, and apply PiSugar's reference WM8960 mixer settings.
for dev in /sys/bus/platform/drivers/sunxi-twi/*.twi; do
    [ -e "$dev" ] || continue
    n="$(basename "$dev")"
    echo "$n" > /sys/bus/platform/drivers/sunxi-twi/unbind 2>/dev/null
    echo "$n" > /sys/bus/platform/drivers/sunxi-twi/bind 2>/dev/null
done
modprobe snd-soc-wm8960 2>/dev/null
sleep 1
CARD="$(sed -n 's/^ *\([0-9]\+\) .*wm8960.*/\1/Ip' /proc/asound/cards | head -1)"
[ -n "$CARD" ] || exit 0
amixer -c "$CARD" cset name='Left Input Mixer Boost Switch' on >/dev/null 2>&1
amixer -c "$CARD" cset name='Right Input Mixer Boost Switch' on >/dev/null 2>&1
amixer -c "$CARD" cset name='Left Boost Mixer LINPUT1 Switch' on >/dev/null 2>&1
amixer -c "$CARD" cset name='Right Boost Mixer RINPUT1 Switch' on >/dev/null 2>&1
amixer -c "$CARD" cset name='Left Input Boost Mixer LINPUT1 Volume' 2 >/dev/null 2>&1
amixer -c "$CARD" cset name='Right Input Boost Mixer RINPUT1 Volume' 2 >/dev/null 2>&1
amixer -c "$CARD" cset name='Capture Volume' 50,50 >/dev/null 2>&1
amixer -c "$CARD" cset name='ADC PCM Capture Volume' 215,215 >/dev/null 2>&1
amixer -c "$CARD" cset name='ADC High Pass Filter Switch' on >/dev/null 2>&1
amixer -c "$CARD" sset 'Left Output Mixer PCM' on >/dev/null 2>&1
amixer -c "$CARD" sset 'Right Output Mixer PCM' on >/dev/null 2>&1
amixer -c "$CARD" sset 'Speaker' 121 >/dev/null 2>&1
amixer -c "$CARD" sset 'Speaker DC' 5 >/dev/null 2>&1
amixer -c "$CARD" sset 'Speaker AC' 5 >/dev/null 2>&1
amixer -c "$CARD" sset 'Headphone' 120 >/dev/null 2>&1
amixer -c "$CARD" sset 'Playback' 235 >/dev/null 2>&1
alsactl store >/dev/null 2>&1
exit 0
EOF
chmod +x /usr/local/sbin/whisplay-wm8960-fix.sh
cat > /etc/systemd/system/whisplay-wm8960-fix.service <<'EOF'
[Unit]
Description=Whisplay WM8960 boot fix (rebind TWI, mixer defaults)
After=sound.target systemd-modules-load.service
Before=whisplay-audio.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/whisplay-wm8960-fix.sh

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload 2>/dev/null || true
systemctl enable whisplay-wm8960-fix.service >/dev/null 2>&1 || true
/usr/local/sbin/whisplay-wm8960-fix.sh || true

say "[6/6] shared ALSA layer (dsnoop/dmix)"
bash "$HERE/setup_audio.sh" apply

cat <<'EOF'
== done ==
If the overlay was just installed: REBOOT, then run
    /root/whisplay-companion/setup/setup_audio.sh check
Expect 'wm8960-soundcard' in /proc/asound/cards and a passing test capture.
A733 I2S supports only the 48 kHz family (8/16/32/48 kHz).
EOF
