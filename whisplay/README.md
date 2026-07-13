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
