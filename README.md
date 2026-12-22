# X4L: Dry Harder

Custom firmware features for the **Creality SpacePi X4L** (Space Pi X4 Lite, model DB-06) filament dryer.

| Feature | What it does | State |
|---|---|---|
| [Heater limit](docs/heater-limit.md) | Learns the temperature at which each heater cuts itself out, then holds it just below | Works on one dryer |
| [Higher temperatures](docs/using.md) | Up to 100 °C instead of 75, with calibration on the dryer and an Always On timer. From Faux Pi | Works on one dryer |
| [Home Assistant](docs/home-assistant.md) | Shows and controls the dryer through a small ESP32 inside it | Works on one dryer |
| [Serial commands](docs/serial-commands.md) | Lets any device read the dryer and change its settings | Works on one dryer |
| [Wireless updates](docs/wireless-updates.md) | Installs new firmware over Wi-Fi | **Experimental** |

![Heater temperature over 40 minutes: without a limit it drops 20 °C again and again, with the limit it stays level](docs/images/cutouts-and-limit.png)

*Why it exists: at 100 °C, both heaters on our dryer kept cutting out with no error on the screen. Red dots are cutouts.*

**This is development work, tested on one dryer.** It changes the firmware of a mains-powered heater and voids the warranty. Use it at your own risk, and stay nearby for the first runs.

## Install

You need the dryer, an ST-Link V2, four jumper wires, a multimeter and a computer with Python. Home Assistant and wireless updates also need an ESP32-C3 and [a few parts](docs/home-assistant.md#parts).

**Follow the [install guide](docs/install.md).** It covers opening the dryer, wiring and safety. In short:

```bash
python3 dryer.py setup      # once
python3 dryer.py test       # check the ST-Link and the wires
python3 dryer.py backup     # save the factory firmware
python3 dryer.py flash      # build and install
```

`python3 dryer.py restore` puts the factory firmware back.

No firmware is included. Yours is made from your own dryer's backup, and it is still Creality's firmware with our changes on top.

## Guides

| Guide | For |
|---|---|
| [Install](docs/install.md) | Opening, wiring, flashing and going back |
| [Using the dryer](docs/using.md) | New temperatures, presets, Always On and calibration |
| [Heater limit](docs/heater-limit.md) | Teaching the dryer each heater's limit |
| [Home Assistant](docs/home-assistant.md) | Fitting the ESP32 |
| [Wireless updates](docs/wireless-updates.md) | Updating over Wi-Fi |
| [Serial commands](docs/serial-commands.md) | Controlling the dryer from your own device |
| [Developing](docs/developing.md) | The code, tests, rules and an AI agent prompt |
| [For the Faux Pi developer](docs/for-faux-pi.md) | Taking any of these features into Faux Pi |
| [Findings](docs/findings.md) | What we learned about the dryer and its factory firmware |

| Folder | Contents |
|---|---|
| `base/` | Higher temperatures, calibration and Always On |
| `firmware/` | Status output, serial commands and heater limit |
| `wireless/` | The updater and the update file maker |
| `esp32/` | ESPHome config and component |
| `flash/` | Talking to the ST-Link safely |
| `tests/` | Emulator, tests, and heater runs recorded on a real dryer |

## Credits and license

Based on **Faux Pi by OzarkVigilanceCommittee**, which found out how to raise the dryer's maximum to 100 °C. The code in `base/`, the emulator, much of `flash/` and the photos come from it. This is a separate project, not made, checked or endorsed by them. Faux Pi credits the original 90 °C mod by [Alexey Verhogladov](https://github.com/verhogladov/creality-dryer-flasher).

Not affiliated with or endorsed by Creality. [MIT license](LICENSE), except the photos, which are [CC BY 4.0](docs/photos/README.md).
