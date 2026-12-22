# X4L: Dry Harder

Custom firmware features for the **Creality SpacePi X4L** (Space Pi X4 Lite, model DB-06) filament dryer.

| Feature | What it does | State |
|---|---|---|
| [Heater limit](docs/heater-limit.md) | Learns the temperature at which each heater cuts itself out, then holds it just below | Works on one dryer |
| [Home Assistant](docs/home-assistant.md) | Shows and controls the dryer through a small ESP32 inside it | Works on one dryer |
| [Serial commands](docs/serial-commands.md) | Lets any device read the dryer and change its settings | Works on one dryer |
| [Wireless updates](docs/wireless-updates.md) | Installs new firmware over Wi-Fi | **Experimental** |

![Heater temperature over 40 minutes: without a limit it drops 20 °C again and again, with the limit it stays level](docs/images/cutouts-and-limit.png)

*Why it exists: at 100 °C, both heaters on our dryer kept cutting out with no error on the screen. Red dots are cutouts.*

**This is development work, tested on one dryer.** It changes the firmware of a mains-powered heater and voids the warranty. Use it at your own risk, and stay nearby for the first runs.

## What you need

- The dryer, an ST-Link V2, jumper wires and a multimeter
- A computer with Python 3.8 to 3.13, git and clang
- For Home Assistant and wireless updates: an ESP32-C3 and a few parts ([list](docs/home-assistant.md#parts))

## Install

This project builds on the [Faux Pi](https://github.com/OzarkVigilanceCommittee/Faux-Pi) kit, which `get_kit.py` downloads for you. No firmware is included: every image is made from your own dryer's backup.

**Before connecting anything, read the safety and wiring parts of the kit's `GUIDE.html`.** The ST-Link's 5V pin destroys the dryer's chip, so it stays unconnected. The dryer stays unplugged from the wall whenever the case is open or the ST-Link is connected.

1. Get the kit and the Python packages:

   ```bash
   python3 get_kit.py
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

2. Run the kit's menu: `bash kit/fauxpi.sh`, or `kit\Faux Pi.bat` on Windows. Do **Setup**, **Test connection** and **Back up**.
3. Copy the new folder in `kit/backups/` somewhere safe. It holds your factory firmware, which is your way back.
4. Build your image:

   ```bash
   .venv/bin/python build.py full.bin --backup kit/backups/YOUR_BOARD/MY_FACTORY_BACKUP.bin
   ```

5. Flash it with the Python environment the kit's Setup made:

   ```bash
   kit/.venv-linux/bin/python kit/tools/fauxpi.py write full.bin
   ```

   On Windows, use `.venv\Scripts\` in place of `.venv/bin/` above, and `kit\.venv\Scripts\python` here.

6. Close the case, plug the dryer in and [teach it each heater's limit](docs/heater-limit.md#use-it).

**Don't use the kit's own Flash step afterwards.** It installs plain Faux Pi and removes everything here. To go back to the factory firmware, use the kit's Restore step.

## For developers

[docs/developing.md](docs/developing.md) covers the code, tests, rules and an AI agent prompt. [docs/findings.md](docs/findings.md) lists what we learned about the dryer and its factory firmware.

| Folder | Contents |
|---|---|
| `firmware/` | Status output, serial commands and heater limit |
| `wireless/` | The updater and the update file maker |
| `esp32/` | ESPHome config and component |
| `tests/` | Emulator tests, and heater runs recorded on a real dryer |
| `docs/` | Guides |
| `kit-changes/` | Our small fixes to the Faux Pi kit |

## Credits and license

Based on **Faux Pi by OzarkVigilanceCommittee**, which raises the dryer's maximum to 100 °C and provides the flashing tools and the emulator. This is a separate project, not made, checked or endorsed by them. Faux Pi credits the original 90 °C mod by [Alexey Verhogladov](https://github.com/verhogladov/creality-dryer-flasher).

Not affiliated with or endorsed by Creality. [MIT license](LICENSE).
