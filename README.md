# X4L: Dry Harder

Custom firmware features for the **Creality SpacePi X4L** (Space Pi X4 Lite, model DB-06) filament dryer.

**[Download the latest release](https://github.com/SK360/x4l-dry-harder/releases/latest)** · [What changed](CHANGELOG.md)

It dries hotter, reads the temperature more accurately, and stops the heaters from silently cutting out. You can also run it from Home Assistant.

**This is development work, tested on one dryer.** It changes the firmware of a mains-powered heater and voids the warranty. Use it at your own risk, and stay nearby for the first runs.

## What's different from the stock firmware

| Stock: 75 °C at most | This firmware: up to 100 °C |
|---|---|
| ![Stock screen set to 75 °C](docs/images/screens/stock-maximum.svg) | ![The same screen set to 100 °C](docs/images/screens/new-maximum.svg) |

| | Stock firmware | This firmware |
|---|---|---|
| **Temperature range** | 45 to 75 °C | 40 to 100 °C |
| **Calibration** | None. Both chambers share one fixed formula | [You calibrate each chamber](#calibrate-your-dryer) on the dryer's own screen |
| **Heater cutouts** | Nothing prevents or reports them | [Learns each heater's limit](#2-teach-it-each-heaters-limit) and stays just below it |
| **Drying time** | Up to 48 hours | Up to 48 hours, or [Always On](docs/using.md#always-on) |
| **Presets** | ABS, PC, PA and PA-CF 75, TPU 60 °C | ABS 70, PC 80, PA 85, PA-CF 90, TPU 70 °C. The other four are the same. They also [set the hours](docs/using.md#presets) |
| **Home Assistant** | No | [Yes](docs/home-assistant.md), with a small ESP32 you fit inside |
| **Updates** | | [Over Wi-Fi](docs/wireless-updates.md), **experimental**. Needs the ESP32 |

**What stays the same:** the screen, the keys, separate chambers, drying by humidity (AUTO), and the error codes. One error check changed: E2, "heater too cold", now triggers below 35 °C instead of 45 °C, so that 40 °C can be used.

The higher temperatures, presets, Always On and on-screen calibration come from [Faux Pi](https://github.com/OzarkVigilanceCommittee/Faux-Pi).

### Why the heater limit matters

![Heater temperature over 40 minutes: without a limit it drops 20 °C again and again, with the limit it stays level](docs/images/cutouts-and-limit.png)

*At 100 °C, both heaters on our dryer kept cutting out, and the screen showed no error. Each red dot is a cutout. With the limit, the heat stays level. "v3.1" and "v3.2" are two versions of the limit; this firmware uses the newer one.*

## Install

You need the dryer, an ST-Link V2, four jumper wires, a multimeter and a computer with Python. Home Assistant and wireless updates also need an ESP32-C3 and [a few parts](docs/home-assistant.md#parts).

**[Download the latest release](https://github.com/SK360/x4l-dry-harder/releases/latest)**: under **Assets**, choose **Source code (zip)**, and unzip it. Use a release, not the green **Code** button, which can hold unfinished work.

Then **follow the [install guide](docs/install.md).** It covers opening the dryer, wiring and safety. In short:

```bash
python3 dryer.py setup      # once
python3 dryer.py test       # check the ST-Link and the wires
python3 dryer.py backup     # save the factory firmware
python3 dryer.py flash      # build and install
```

`python3 dryer.py restore` puts the factory firmware back. Already installed? See [Move to a newer release](docs/install.md#move-to-a-newer-release).

No firmware is included. Yours is made from your own dryer's backup, and it is still Creality's firmware with our changes on top.

## Calibrate your dryer

There are two parts. Do them in this order, for each chamber:

1. **Match the temperature**, so the screen shows what the filament really gets.
2. **Teach it each heater's limit**, so it holds high heat without cutting out.

The keys are the four at the bottom of the screen: **⚙**, **▲**, **▼** and **L/R**. In the pictures, green marks the key to press.

### 1. Match the temperature

The starting values were measured on another dryer, so yours can be a few degrees off. You need a thermocouple thermometer.

**Get ready:** feed the probe in through the filament hole. Hold its tip in open air where the filament sits, halfway between the hub and the edge of the spool, touching nothing. Close the lid.

| | On the screen | What to do |
|---|---|---|
| **1** | <img src="docs/images/screens/calibrate-1.svg" width="330" alt="Left chamber set to 60 °C and reading 60 °C"> | Press **L/R** to pick a chamber. Set it to 60 °C and start it by holding **L/R**. Wait until your thermometer is steady, 12 to 20 minutes.<br><br>In this example the dryer shows 60 °C, but the thermometer reads **63 °C**. |
| **2** | <img src="docs/images/screens/calibrate-2.svg" width="330" alt="CAL blinking at the bottom right"> | Hold **▲** and **▼** together for about 2 seconds, until **CAL** blinks. Let go. |
| **3** | <img src="docs/images/screens/calibrate-3.svg" width="330" alt="CAL L at the bottom right"> | Within 5 seconds, press **⚙** twice. You'll see **CAL L** for the left chamber or **CAL r** for the right.<br><br>The big number can change by a degree here. That's normal. |
| **4** | <img src="docs/images/screens/calibrate-4.svg" width="330" alt="The big number raised to 63 °C"> | Press **▲** or **▼** until the big number matches your thermometer. |
| **5** | <img src="docs/images/screens/calibrate-5.svg" width="330" alt="Normal screen again, showing 63 °C"> | Press **⚙** to save. The dryer now knows it's really 63 °C, and cools to the 60 °C you asked for. |

**Repeat at 45 and 75 °C.** The dryer fills in the temperatures between your points. Then calibrate the other chamber. If you dry hotter than that, add 90 and 100 °C after part 2, when the heat is steady.

Made a mistake? Calibrate again at the same temperature and it replaces that point. [More about calibration](docs/using.md#more-about-calibration), including how to clear it.

### 2. Teach it each heater's limit

You only need this if you dry at high heat. **Take the filament out first,** because the chamber heats to 100 °C. Stay nearby, and do one chamber at a time.

Pick the chamber with **L/R**. Hold **▲** and **▼** until **CAL** blinks, then press **⚙** **three** times. Choose with **▲** and **▼**, and press **⚙** to start.

| Learn | Check | Clear |
|---|---|---|
| <img src="docs/images/screens/limit-learn.svg" width="250" alt="LEArn on the screen"> | <img src="docs/images/screens/limit-check.svg" width="250" alt="CHEc on the screen"> | <img src="docs/images/screens/limit-clear.svg" width="250" alt="CLEAr on the screen"> |
| **Do this first.** Heats until the heater cuts out once, then saves a limit just below that | **Do this second,** after it has cooled below 40 °C. Runs with the new limit to prove it holds | Removes that chamber's limit |

| The screen says | Meaning |
|---|---|
| `donE` | Learned. Let it cool, then run the check |
| `PASS` | The check held 100 °C with no cutout. You're finished |
| `nonE` | The heater never cut out, so it needs no limit |
| `rEdo` | It cut out again, so the limit was lowered. Let it cool and check again |
| `FAIL` | It didn't work out. See [Heater limit](docs/heater-limit.md) |

On our dryer, learning took 13 minutes on the left and 25 on the right. Each check took about 35 to 45 minutes, including the warm-up.

## Guides

| Guide | For |
|---|---|
| [Install](docs/install.md) | Opening, wiring, flashing and going back |
| [Using the dryer](docs/using.md) | Presets, Always On, and more about calibration |
| [Heater limit](docs/heater-limit.md) | How the limit works, and our results |
| [Home Assistant](docs/home-assistant.md) | Fitting the ESP32 |
| [Wireless updates](docs/wireless-updates.md) | Updating over Wi-Fi |
| [Serial commands](docs/serial-commands.md) | Controlling the dryer from your own device |
| [How it was made](docs/how-it-was-made.md) | A technical breakdown of every feature, for adding one to your own firmware |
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

The screen pictures are drawings, made from what the firmware sends to the screen.

Not affiliated with or endorsed by Creality. [MIT license](LICENSE), except the photos, which are [CC BY 4.0](docs/photos/README.md).
