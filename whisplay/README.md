# Whisplay Companion

A hands-free, Tamagotchi-style reimagining of the Whisplay voice UI for the
Orange Pi + Whisplay HAT. You adopt one of **16 starter companions**, wake it
by **saying its name** (no button needed), dictate to your computer or save
voice notes, and the words you speak literally raise your companion —
feeding branching **evolutions**, with form-locking and **resurrection** of
past forms.

## What changed vs. the original simple UI

| Problem | Fix |
| --- | --- |
| Button is unreliable on Orange Pi power | Everything is voice-driven: wake word starts, stop phrase ends. The button still works as a fallback when it has power. |
| Streaming mode had poor punctuation / run-ons; bulk mode had dead time | **Segmented streaming**: partials paint the LCD live (never feels dead), but text is only *committed* — typed over BLE / saved — when the ASR finalizes a segment at a natural pause. Finals carry bulk-quality punctuation. Audio captured while a segment finalizes is carried into the next segment, so nothing is lost between sentences. |
| Static, cramped UI | New dusk-sky pixel look: animated companion sprites, twinkling stars, live mic level meter, XP bar, affinity colors, evolution ceremony. |

## Voice flow

```
(asleep)  "wake up"  or  "<name>"        -> companion wakes
(awake)   just start talking             -> dictation begins (default: type)
          "type" / "note"                -> pick the mode explicitly
          "status"                       -> level, XP, affinities, lineage
          "evolve"                       -> evolve now (only when ready)
          "stay" / "free"                -> lock / unlock the current form
          "resurrect [name]"             -> bring a past form back from the hall
          "new egg"                      -> retire to the hall, adopt a new starter
          "sleep"                        -> back to idle
(during dictation)  "stop stop"          -> ends the session, phrase is stripped
                                            from the transcript, back to sleep
```

The stop phrase, wake gating, pause length, and default wake mode are all
flags (`--stop-phrase`, `--speech-rms`, `--pause-s`, `--wake-default-mode`).

**One-button rule.** No screen ever needs scrolling or pointing — every
screen shows one big thing and at most one hint line. When the button does
have power it only ever means:

- adoption carousel: press = next starter, double-press = adopt
  (the carousel also auto-advances, and saying a name adopts hands-free)
- asleep: press = type session, double-press = note session
- during a session: press = stop (same as saying the stop phrase)

## The companion system

- **16 starters**, each name doubling as its wake word: pip, pixel, gizmo,
  mochi, biscuit, poppy, ember, comet, bolt, willow, fern, koda, luna,
  nimbus, atlas, quill.
- **XP = words you speak.** Stages: hatchling → sprout (400 words) → adept
  (1600) → mythic (4800).
- **Branching evolutions.** Six affinities (spark, logic, heart, wild,
  dream, order) are scored from the vocabulary of your transcripts; the
  dominant affinity since the last evolution picks the branch (e.g. ember →
  Emberdash / Embercore / Emberbloom / … → Lucid Emberdash → …).
- **Distinct creatures.** Every starter has its own hand-authored pixel
  body plan — robot, TV-head, bunny, flame lizard, owl, turtle, cloud, tree,
  crescent cat… — not palette swaps. Evolving adds visible new anatomy
  (feet and a tail at sprout, wings and horns at adept, a halo and aura at
  mythic), and the *shape* of those parts comes from the branch affinity:
  jagged lightning wings for spark, leaf wings for wild, a cape for order.
- **Evolution never auto-fires.** When ready, the XP bar says so; you say
  "evolve" whenever you like. Say "stay" to lock a form you love (it keeps
  earning XP), "free" to grow again.
- **Hall of Memories / resurrection.** Every pre-evolution form and retired
  companion is remembered. "resurrect" (optionally with a name) brings one
  back exactly as it was; the current companion swaps into the hall instead
  of being lost.

State lives in `companion.json` under the workdir; sessions/notes stay in
SQLite + Markdown as before.

## Install (Orange Pi Zero 3W / A733 + Whisplay HAT)

1. Copy `app/` to `/root/whisplay-companion/app/` and `setup/` to
   `/root/whisplay-companion/setup/` (keep `setup_audio.sh` executable).
2. Copy both units from `systemd/` to `/etc/systemd/system/` and adjust
   `--addr` (BLE keyboard) in `whisplay-companion.service` if yours differs.
3. Requires the existing Nemotron streaming ASR service, `arecord`,
   `gatttool`, Pillow, and python3-gpiod/spidev — same stack as the original
   app.
4. `systemctl daemon-reload && systemctl enable --now whisplay-audio whisplay-companion`.

Disable the old `a733-whisplay-simple-ui` unit first; both apps want the mic
and LCD.

First boot shows the adoption carousel — say a starter's name (or press the
button) to hatch it.

## Working with the PiSugar whisplay-daemon (settings service)

The official [PiSugar/Whisplay](https://github.com/PiSugar/Whisplay) stack
ships `whisplay-daemon`, which owns the LCD, backlight, RGB LED, and button,
and renders the built-in settings pages (WiFi, Bluetooth, volume). The
companion cooperates with it instead of competing for the SPI bus:

- With `--display auto` (the default), if `/tmp/whisplay-daemon.sock`
  exists the companion registers as a daemon app (`app.register`), renders
  through the daemon's shared framebuffer (RGB565 + stride), and receives
  button presses as daemon events. No direct SPI/GPIO access is needed at
  all in this mode.
- The daemon's gestures still work: its app switcher and **4 rapid clicks**
  exit the companion back to the daemon menu (where the settings pages
  live). When the daemon takes the screen, the companion pauses rendering;
  saying the wake word politely re-acquires focus — so you can flip to the
  volume/WiFi pages and just say your companion's name to come back.
- The RGB LED becomes a status light: dim night-glow while asleep, the
  companion's affinity color while listening, blue/violet during
  type/note sessions, red on errors.
- No daemon? `--display auto` falls back to driving the LCD/button directly
  (the original behavior), so nothing else is required.

Install the daemon from the PiSugar repo
(`sudo bash daemon/install_whisplay_daemon_service.sh`), and keep
`whisplay-companion.service` as shipped — it orders itself after
`whisplay-daemon.service` when that unit exists.

## Audio drivers on A733 boards (one command)

If `arecord -l` shows no cards, the HAT's codec drivers aren't set up. Run:

```bash
sudo bash setup/install_audio_a733.sh
sudo reboot   # overlays only take effect after a reboot
```

The script reads `/proc/device-tree/model` and picks the right path:

- **Orange Pi Zero 3W** → `setup/install_audio_opi_zero3w.sh`, built for
  this board's header routing (see table below), plus a patch that adds
  Orange Pi Zero 3W support to PiSugar's runtime so **whisplay-daemon (the
  settings service) runs on this board too** (upstream only knows
  Raspberry Pi and Radxa and refuses to start otherwise).
- **Radxa Cubie A7Z** → PiSugar's official installer, unchanged.

Both finish with the shared dsnoop/dmix config below. Heads-up: the A733's
I2S clock only supports the 48 kHz family (8/16/32/48 kHz); 44.1 kHz will
distort, so everything here sticks to 48k.

### Orange Pi Zero 3W pin mapping (why the stock installer doesn't work)

PiSugar's A733 support targets the Radxa Cubie A7Z, which routes different
SoC pads to the 40-pin header than the Orange Pi Zero 3W:

| HAT signal        | header pin | Cubie A7Z    | Orange Pi Zero 3W       |
| ----------------- | ---------- | ------------ | ----------------------- |
| codec I2C SDA/SCL | 3 / 5      | TWI7 (PJ22/23)| **TWI0** (PB3/PB2)     |
| I2S BCLK          | 12         | PB5          | PB5 (same)              |
| I2S LRCK          | 35         | PB6          | PB6 (same)              |
| I2S DIN / DOUT    | 38 / 40    | PB8 / PB7    | PB8 / PB7 (same)        |
| MCLK              | 36         | PB4          | PD2 — no i2s function; and **PB4 here is header pin 7 = the HAT's LCD reset**, so it must never be claimed |
| LCD               | SPI0 pos.  | SPI1         | **SPI3** (`/dev/spidev3.0`) |
| DC / RST / BL / button | 13/7/15/11 | —       | PB1(33) / PB4(36) / PE11(139) / PB0(32) on gpiochip0 |
| RGB LED R/G/B     | 22/18/16   | —            | PD0(0:96) / PL3(1:3) / PL2(1:2) |

So `setup/wm8960-opi-zero3w.dts` binds the WM8960 on **TWI0**, keeps the
identical I2S0 data pins, deliberately leaves PB4 alone, and describes the
HAT's onboard 24 MHz master clock so the codec's PLL is set up correctly
(the HAT self-clocks — PiSugar's Raspberry Pi overlay proves no host MCLK
is needed). The installer also detects which codec revision your HAT
carries (WM8960 at 0x1a vs the newer ES8389 at 0x10 — ES8389 on A733 would
need PiSugar's driver ported, and the installer says so explicitly instead
of failing silently).

The companion app's direct-mode defaults (SPI3, DC=33, RST=36, BL=139,
button=32) already match this board, and in direct mode the HAT's RGB LED
works as a status light too (`--rgb-lines 0:96,1:3,1:2`, the Zero 3W
default).

## Audio on the Orange Pi Zero 3W (A733)

The old app hardcoded a USB mic (`plughw:CARD=Device,DEV=0`) and opened it
exclusively — on a board where the HAT codec enumerates differently, or when
another service also needs the mic, that breaks. Two pieces fix it:

- **`whisplay-audio.service`** runs `setup/setup_audio.sh apply` at every
  boot, *before* the ASR and companion services. It detects the capture and
  playback cards (preferring the on-board/HAT codec, then USB, then anything
  present — indices are re-detected each boot since they can shift), unmutes
  the usual mixer controls, and writes `/etc/asound.conf` defining:
  - `whisplay_in` — capture through **dsnoop**, so the companion app and the
    ASR/other services can all hold the mic open **at the same time**;
  - `whisplay_out` — playback through **dmix**, shared the same way;
  - both become the ALSA `default`, so any service that just opens the
    default device gets the shared path automatically.

  If dsnoop is refused at 48k/16k/44.1k it falls back to an exclusive plug
  config and says so. If **no capture hardware exists at all**, it looks for
  I2S device-tree overlays (`/boot/dtb*/allwinner/overlay/*i2s*`), enables
  them in `orangepiEnv.txt`/`armbianEnv.txt` (with a backup), and asks for a
  reboot — on Allwinner boards the codec only appears once the overlay is
  active. If your HAT's codec needs a vendor driver beyond that, the script
  tells you where to look (`dmesg | grep -i -e i2s -e codec`).

- **`--device auto`** (now the service default): the app prefers
  `whisplay_in` when the managed config exists, else the first capture card
  ALSA reports, else `default`. An explicit `--device ...` still passes
  through untouched.

Diagnose any box with `setup/setup_audio.sh check` — it prints the cards it
sees and runs a 1-second test capture through `whisplay_in`.

## Development without hardware

Everything runs on a dev machine (gpiod/spidev imports are guarded):

```bash
python -m pytest tests/test_logic.py          # pure-logic unit tests
python tests/run_integration.py /tmp/int      # full loop vs mock ASR + fake mic
python tests/render_previews.py /tmp/previews # renders every screen + sprite sheet
```

`tests/mock_asr_server.py` speaks the real socket protocol, and
`tests/fake_mic.py` substitutes for `arecord` via `--arecord-cmd`, so the
exact production code paths are exercised.

## Layout

```
app/whisplay_companion.py   entrypoint: wake loop, command window, sessions
app/companion/species.py    starters, affinities, evolution graph, wake aliases
app/companion/state.py      XP, evolution, lock, hall of memories, persistence
app/companion/sprites.py    procedural pixel-art creature renderer
app/companion/ui.py         all LCD screens
app/companion/textproc.py   punctuation joining, wake/stop spotting, commands
app/companion/audio.py      mic process, RMS speech gate, pre-roll buffer
app/companion/asr.py        streaming ASR client (one stream per segment)
app/companion/hw.py         ST7789 LCD + button (guarded imports)
app/companion/store.py      SQLite sessions + Markdown notes
```
