# For the Faux Pi developer

Thank you for Faux Pi. This project started from it. Everything here is MIT licensed like your code, so take any part, with or without the rest. You don't need to ask.

This page is written for you and for an AI agent working in your repo. It was checked against Faux Pi V8.8(b), commit `501946c`, on 22 December 2026.

**Two ways to use it.** This page covers copying our code into your kit. To understand a feature or write your own version, read [How it was made](how-it-was-made.md): the hooks, the factory addresses, the formulas, the reasons and our mistakes.

## What might be useful

| Feature | Needs | Effort | Tested on a real dryer |
|---|---|---|---|
| [Backup and flashing fixes](#backup-and-flashing-fixes) | Nothing | A patch | Not this version. Tested with a fake ST-Link |
| [Status output](#status-output) | Nothing | Small | Yes, one |
| [Serial commands](#serial-commands) | Status output | Small | Yes, one |
| [Learned heater limit](#learned-heater-limit) | Status output and serial commands | Small to add, more to support | Yes, one |
| [Wireless updates](#wireless-updates) | All of the above and an ESP32 | Large | Updates yes, recovery no |

**If you only look at one thing, look at the heater cutouts.** At 100 °C both heaters on our dryer kept switching themselves off, with no error on the screen. Your guides say yours hasn't tripped, but the screen gives no sign when it happens. A power-metering plug shows it: a drop from about 175 W to 5.5 W for 35 to 40 seconds. [What we measured](findings.md#the-heaters-cut-themselves-out-at-100-c)

## Try it without changing your kit

`build.py --onto` adds our parts to an image your kit made, such as `MY_MOD_100C.bin`. It keeps your calibration and heat level.

```bash
python3 dryer.py setup
.venv/bin/python build.py test.bin --build learned --onto /path/to/MY_MOD_100C.bin
```

`--build` can be `status`, `commands`, `limit`, `learned` or `full`. The image must be your on-screen calibration build, which your Flash step makes by default.

## Add a feature to your kit

These steps gave exactly the same image as our own build. Run them in your kit's folder, with this project next to it.

1. Apply the [backup and flashing fixes](#backup-and-flashing-fixes). Without them, your Back up step stops on the new firmware.
2. Copy the code. `compiled.json` holds it already assembled, so your users still don't need an assembler.

   ```bash
   X=../x4l-dry-harder
   cp $X/firmware/dryer_status.py $X/firmware/dryer_control.py $X/firmware/preset_hours.py $X/firmware/fan_fix.py tools/
   cp $X/base/compiled.py $X/base/compiled.json $X/base/oscal_build.py tools/
   ```

3. In those files in `tools/`, delete the lines that start with `sys.path.insert` and `import build`. They only find our folders.
4. After your Flash step sets the maximum temperature, add the parts you want:

   ```python
   import dryer_status, dryer_control

   img = dryer_status.apply(img)                             # status output
   img = dryer_control.apply(img)                            # + serial commands
   img = dryer_control.apply(img, hl=True, learn=True)       # or: + commands and learned heater limit
   ```

   Set `NAME` and `VERSION` in `dryer_control.py` to your own first. They are what the dryer prints at start-up. If you use our ESP32 code, [change the name there too](developing.md#the-version-text).

   Use one of the two `dryer_control` lines, not both. Each checks the original bytes first and stops if anything is unexpected.

5. Compare your result with the [checksums](developing.md#check-your-build).

`oscal_build.py` is your file with the assembler calls replaced. Keep one copy of it, so the two can't drift apart. If you change it, or any of our assembly, `compiled.json` no longer matches and keystone is used instead. [Developing](developing.md#change-the-firmware) shows how to refresh the file.

## Feature by feature

### Backup and flashing fixes

[for-faux-pi.patch](for-faux-pi.patch) applies to your repo as it is:

```bash
git apply ../x4l-dry-harder/docs/for-faux-pi.patch
```

| Your file | Change |
|---|---|
| `tools/fauxpi.py` | `write` keeps the dryer's settings and learned heater limits, and keeps calibration points on builds with our parts |
| `tools/check_backup.py` | The backup step recognizes our builds. Without this it stops, and with no backup saved yet it stores the modified firmware as the factory backup |
| `tools/dry_harder.py` (new) | Takes our changes off an image in memory, so the rest of the kit sees your build underneath |
| `dev/harness.py` | The emulated heater can be read in 0.1 °C steps, like the real one |
| `dev/verify_asm.py` | The branch checker skips `blx`, which has no fixed target |

**One part helps you even if you take nothing else.** On an unknown firmware (`DIFFERENT`), your backup step saves what it read as `MY_FACTORY_BACKUP.bin`. If that was a modified dryer, Restore would later put the mod back. Ours only keeps it under a dated name.

If you add a hook or use more flash, update `OUR_SITES` and `OUR_SPACE` in `dry_harder.py`.

### Status output

- **What it does:** prints temperatures, humidity, heater power and time left on J26 every 2 seconds.
- **How it was made:** [Status output](how-it-was-made.md#status-output)
- **Files:** `firmware/dryer_status.py`. [Format](serial-commands.md)
- **Why take it:** it makes test reports much easier. A tester can log a whole run with a USB serial adapter.
- **Uses:** the 1-second tick at `0x08004726`, flash `0x08007C00`–`7D7F`, and it replaces the start-up text.

### Serial commands

- **What it does:** changes settings and starts or stops drying from J26.
- **How it was made:** [Serial commands](how-it-was-made.md#serial-commands)
- **Files:** `firmware/dryer_control.py`, `firmware/preset_hours.py` and `firmware/fan_fix.py`. [Commands](serial-commands.md)
- **Watch out for:** it can switch a heater on without anyone at the dryer. The firmware's own limits and fault checks still apply.

### Learned heater limit

- **What it does:** finds the temperature where each heater cuts out, then holds it just below. It can only lower heater power.
- **How it was made:** [Heater limit](how-it-was-made.md#heater-limit), [learning](how-it-was-made.md#learning-the-limit) and the [screen menu](how-it-was-made.md#screen-menu). There is a [plain Python version](../tests/heater_limit_model.py) to port from
- **Files:** the same `firmware/dryer_control.py`. [How to use it](heater-limit.md)
- **On the dryer:** SET a third time in your `CAL` screen opens a menu. Pressing it twice is still your calibration.
- **Before you ship it:** confirm the cutouts on your own dryer with a power meter, then do a learning run and a check on each side. Ours are the only two heaters it has seen.
- **The serial code comes with it,** because they share a timer, memory and the start and stop code. It works with nothing connected to J26. Get both working before you try to separate them. [What separating them takes](how-it-was-made.md#the-heater-limit-without-the-serial-commands)

If your heaters never cut out, learning ends with `nonE`, no limit is set and the dryer behaves as it does now.

### Wireless updates

- **What it does:** installs new firmware over Wi-Fi through an ESP32.
- **How it was made:** [Wireless updates](how-it-was-made.md#wireless-updates) and the [ESP32](how-it-was-made.md#esp32)
- **Files:** `wireless/` and `esp32/`. [How to use it](wireless-updates.md)
- **We'd hold this one back.** Recovery from a failed update has only been tested in the emulator.

## Things we noticed in your kit

- Your known issues say E1 stops only the affected chamber. In the firmware it stops both.
- Setup refuses Python 3.14. pyOCD installs and starts there, but we haven't flashed with it.
- We also found [faults in the factory firmware](findings.md#faults-in-the-factory-firmware). The one to know: restarting within about 5 seconds of a stop can leave the heater on with the fan off. `firmware/fan_fix.py` fixes it, and comes with the serial commands. The others aren't fixed in either project.

## Your own rules

From your `CONTRIBUTING.md`: no Creality firmware in the repo, every patch checked before it's written, a matching test in `dev/` for firmware changes, and a rebuilt `SHA256SUMS.txt`. Our emulator tests in `tests/` started from yours. To run one in `dev/`, replace its `import build` with your own way of making the image.

## Prompt for an AI agent

```
You are adding one feature from X4L: Dry Harder to the Faux Pi kit.
Faux Pi is in this folder. X4L: Dry Harder is in ../x4l-dry-harder.

Read these in ../x4l-dry-harder/docs first: for-faux-pi.md, the feature's section in
how-it-was-made.md, then "Rules" and "Traps" in developing.md.

1. Run build.py --onto on an image this kit made, and check the checksums in developing.md.
2. Apply docs/for-faux-pi.patch, then follow "Add a feature to your kit".
3. Confirm the kit's own image is byte-identical to the one from step 1.
4. Port the matching tests to dev/. Run them and the kit's own dev/ci/run_tests.py.
5. Update the kit's documents and SHA256SUMS.txt.

Show me what you ran and what it printed. Don't weaken a check to make something pass.
Emulator results are evidence about code, not about real heaters.
Never flash a dryer or start a heater. Prepare the file and the steps, then stop and ask me.
Never commit firmware, backups or board IDs.

The feature is: <name one>
```
