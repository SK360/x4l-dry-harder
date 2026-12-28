# Developing

## Set up

```bash
python3 dryer.py setup
.venv/bin/pip install -r requirements-dev.txt
export DRYER_BACKUP=/path/to/MY_FACTORY_BACKUP.bin
```

`DRYER_BACKUP` must be the unmodified factory backup. You also need clang. ESPHome 2026.12.2 built the ESP32 side.

On Apple silicon and ARM Linux, pip has to build keystone itself. If you then see "fail to load the dynamic library", do it this way:

```bash
export PATH="$PWD/.venv/bin:$PATH"
pip install "cmake<4" setuptools wheel
pip install --force-reinstall --no-cache-dir --no-deps --no-build-isolation keystone-engine==0.9.2
```

`build.py` writes an image without a dryer: `.venv/bin/python build.py out.bin --build learned`.

## How it fits together

Everything is a patch on the factory firmware: a few redirected branches, plus new code in blank flash. `build.py` stacks the parts in this order, and `--build` stops at any of them. `limit` and `learned` are alternatives.

| `--build` | Adds | Source |
|---|---|---|
| `base` | Up to 100 °C, on-screen calibration and Always On, from Faux Pi | `base/` |
| `status` | Status lines | `firmware/dryer_status.py` |
| `commands` | Serial commands, hours for the presets, and the [fan fix](findings.md#faults-in-the-factory-firmware) | `firmware/dryer_control.py`, `firmware/preset_hours.py`, `firmware/fan_fix.py` |
| `limit` | A heater limit you set yourself | same file |
| `learned` | A heater limit the dryer learns | same file |
| `full` | The update command and the updater | `wireless/` |

The heater limit works without an ESP32, but it shares a timer, memory and start/stop code with the serial commands, so it can't be built without them yet.

`base/`, the emulator and part of `flash/` came from Faux Pi, and their headers say so. They are maintained here now. [For the Faux Pi developer](for-faux-pi.md) explains how to take our parts the other way.

[How it was made](how-it-was-made.md) explains each part from the inside.

## Change the firmware

Assembled and compiled code is stored in `base/compiled.json`, so users need no assembler. After you change any assembly or `update_command.c`:

```bash
python build.py --recompile
python base/make_oscal_module.py      # only after changing oscal_build.py
```

If you add a hook or use more flash, also update `base/undo.py`. Otherwise `backup` won't recognize a dryer with your build. `updater.c` has its own step: `python wireless/build_updater.py`.

## Code and memory map

| Part | Hooks | Code | RAM |
|---|---|---|---|
| Status output | `0x08004726` | `0x08007C00`–`7D7F` | `0x20001A10` |
| Preset hours | `0x080049EC`, `0x08004A46` | `0x08007D80`–`7DF8` | |
| Serial commands | `0x08004752`, `0x08005B94`, `0x08004DE4` | From `0x08008000` | `0x20001A20`–`1B5F` |
| Heater limit | `0x08000D88`, `0x08000E1C` | Same block | `0x20001B60` |
| Learned limit | `0x080076D8` | Same block, to `0x08009655`; strings to `0x08009A6F` | `0x20001BA0`–`1CDF` |
| Fan fix | `0x08004722` | `0x08009A80`–`9AAC` | |
| Update command | `0x08004752`, `0x08008156`, `0x080085C0` | `0x08009B00`–`9EE4` | `0x20002000` |
| Updater | Start address at `0x08000004` | `0x08018000`–`8D8B` | |

The start-up text at `0x08004904` is also replaced, with the instruction at `0x08004602` that points to it. The learned limits are a 20-byte record with a CRC at `0x0801E800`. [Wireless updates](wireless-updates.md#how-it-stays-safe) has the whole flash layout.

## The version text

The dryer prints this at start-up, and Home Assistant shows it as "Dryer firmware":

```
X4L Dry Harder 1.1
```

- The ESP32 takes the name as "the dryer just started".
- Raise `VERSION` in `dryer_control.py` for every firmware you give to anyone.
- A build with a lower maximum shows it: `X4L Dry Harder 1.1 90C`.

What is in the build follows after the end of the text, where it is never printed. You can find it in the firmware file:

| Build tag | Meaning |
|---|---|
| `+stat` `+ctl` | Status output, serial commands |
| `+hl41` | Learned heater limit, and its revision. `+hl32` is the limit you set yourself. The flashing tool looks for `+hl4` to know that learned limits must be kept |
| `+wl1` | Update command, and its revision (`TAG` in `update_command.py`). Raise it when `update_command.c` changes |

If you change the name, change it in `dryer_control.py`, `make_update.py`, `updater_core.cpp` and `x4l-dryer.yaml` together.

Before 22 December 2026 it began with `FauxPi V8.8(b)`. The ESP32 still accepts that, so an older dryer can be updated over Wi-Fi. The short codes `FP`, `FPUP` and `.fpup` also date from then. They stay, because the updater already in a dryer can't be changed over Wi-Fi.

## Check your build

These cover only our code, so they match on any dryer with a 100 °C build. Hash the bytes of the image from the first offset up to, not including, the second.

| Part | Offsets | SHA-256 starts |
|---|---|---|
| Status output | `0x7C00`–`0x7D80` | `816ebb59c4f1f495` |
| Preset hours | `0x7D80`–`0x7E00` | `41ebe189f609c7bf` |
| Serial commands, no limit | `0x8000`–`0x88A0` | `519ee1d3ca0aeffb` |
| Serial commands with learned limit | `0x8000`–`0x9A70` | `4cae0e17decd7ca0` |
| Fan fix | `0x9A80`–`0x9AC0` | `23236284447770a3` |
| Update command | `0x9B00`–`0x9EE8` | `530b9181479a44e2` |
| Updater | `0x18000`–`0x18D8C` | `4313ad24fa9c5b82` |

The last two are compiled from C, so another clang version may give different bytes. Run their tests instead.

## Tests

They run the whole firmware in an emulator, without a dryer. Each accepts test names, so slow ones can run side by side. All of them one after another take many hours.

| Command | Covers |
|---|---|
| `python tests/test_dryer.py` | `dryer.py` from backup to restore, and every way it must refuse. Uses a fake ST-Link |
| `python tests/test_flashing.py` | What the flashing tool keeps, and that the backup step recognizes every build |
| `python tests/test_oscal.py` | On-screen calibration |
| `python tests/test_alwayson.py`, `test_concurrent.py` | Always On, and both chambers at once |
| `python tests/test_status.py` | Status output |
| `python tests/test_commands.py` | Serial commands |
| `python tests/test_fan.py` | A restarted chamber keeps its fan |
| `python tests/test_heater_limit.py` | Heater limit |
| `python tests/test_model.py` | The plain Python version of the heater limit against the real code. 15 seconds |
| `python tests/test_learn.py` | Learned limit, including 26 cutouts recorded on a real dryer. The slowest |
| `python tests/test_updater.py` | Updater, with sampled power cuts. Add `full` for every power cut |
| `python tests/test_update_command.py` | Update and version commands |
| `python tests/test_esp32.py` | ESP32 code against the real updater. Needs ESPHome installed |
| `python tests/test_emulator.py` | The updater tests' own emulator |

`python tests/draw_screens.py` redraws the screen pictures from the running firmware. Run it after changing anything on the screen.

After any assembly change, also run `verify_asm.check()` in `base/` on the new code.

**The emulator checks code, not real heaters.** It never showed a temperature swing that the dryer did, and an early cutout rule passed there but missed all 26 real cutouts. Confirm anything about heat on a dryer.

## Rules

1. **Only ever lower heater power.** The heater gets the lowest of the firmware's request, the controller's ceiling and the backstop.
2. **Leave the firmware's own request alone**, at heater state +0x50 (left) and +0x54 (right). Storing the lowered value there starved the chamber of heat.
3. **Don't change the E1, E2 or other fault checks.**
4. **Check the original bytes before patching,** and that new code space is blank. Stop on any mismatch.
5. **Never commit firmware**, backups, board IDs, `.fpup` files or `secrets.yaml`.
6. **A person does everything physical:** wiring, flashing and starting a heater.

## Traps

| Trap | What to do |
|---|---|
| Heater readings change every 2 seconds and lag by 10 to 13 seconds | Judge a cutout over 24 seconds |
| The screen and the `t` field show the sensor's air reading plus 2 °C | Use that value in the limit formula. It was fitted to it |
| The firmware cuts its own power near the set point, which looks like a cutout | Check the firmware's request, not the limited output |
| A key press stays set until the next 100 ms tick | Clear it once used, or it acts twice |
| The factory `printf` has no `%c` | Use `%s` |
| `dryer_control.py` keeps the learn setting in globals | Build through `apply()`, and set `set_learn(False)` after using `True` |
| Faux Pi says flash `0x1DDD0`–`0x1DDF3` may hold data on some dryers, and our update record uses that page | `build.py` blanks those 36 bytes in the `full` build and refuses anything else there. Ours were blank. [Verhogladov's 90 °C mod](https://github.com/verhogladov/creality-dryer-flasher) and its factory image write zeros there, which [crashed 1.1's `flash`](https://github.com/SK360/x4l-dry-harder/issues/1) |

## Still open

- Wireless updates: holding ⚙ at power-up, losing power during an update, and recovering from firmware that ignores the ESP32 have never been tried on a real dryer.
- The heater limit on a second dryer, with both chambers on, and at 90 or 95 °C.
- Building the heater limit without the serial commands.
- A cooler 5 V supply for the ESP32.

## Prompt for an AI agent

```
You are working on X4L: Dry Harder, custom firmware for the Creality SpacePi X4L dryer.
Read README.md, docs/developing.md and docs/how-it-was-made.md, then the comments at the top
of firmware/dryer_status.py and firmware/dryer_control.py.

Before editing, run setup, build the existing firmware and match the checksums in
docs/developing.md. Work on one feature at a time. Say what you ran and what it printed.
Treat emulator results as evidence about code, not about real heaters.

Never flash a dryer, connect to one or start a heater yourself. Prepare the file and the
steps, then stop and ask me. Follow every rule under "Rules" in docs/developing.md.

The task is: <describe it here>
```

## Make a release

1. Set the version in `dryer_control.py` (`VERSION`) and `x4l-dryer.yaml` (`project:`), and add it to `CHANGELOG.md`. If neither the dryer's firmware nor the ESP32's changed, leave both versions alone and raise only the release's last number, as in 1.1.1.
2. Run all the tests, install it on a real dryer and heat each side.
3. Tag it `v` plus the version, and publish it on GitHub with notes: what changed, whether the ESP32 goes first, whether a heater must learn again, and what hasn't been tested.

**Never attach firmware or a compiled ESP32 file.** The first is Creality's code, made for one dryer. The second holds Wi-Fi passwords. GitHub adds the source zip by itself.
