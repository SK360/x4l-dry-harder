# Install

You connect the dryer's board to a computer with an ST-Link, save its factory firmware, then install ours. Allow an hour the first time.

## ⚠️ Two rules

1. **Never connect the ST-Link's 5V pin.** The dryer's chip runs on 3.3 V, and 5 V destroys it at once.
2. **Keep the dryer unplugged from the wall** whenever the case is open or the ST-Link is connected. Part of the board carries mains voltage. The ST-Link powers the chip.

## What you need

- A Creality SpacePi X4L (label: model **DB-06**, 45–75 °C)
- An ST-Link V2 and 4 female-to-female jumper wires
- 5 male header pins, 2.54 mm. They can be pressed in instead of soldered
- A multimeter
- A Phillips screwdriver, and a hair dryer to loosen the rubber feet
- A computer with Python 3.8 or newer

## 1. Set up the computer

Download the [latest release](https://github.com/SK360/x4l-dry-harder/releases/latest): under **Assets**, choose **Source code (zip)**. Unzip it somewhere you'll keep it, because your dryer's backup is saved in this folder. Open a terminal in it and run:

```bash
python3 dryer.py setup
```

It installs what it needs into this folder and checks itself. On Windows, type `py` instead of `python3` in every command here.

- **Windows** may need an ST-Link driver, if the test in step 4 can't find it. Get [Zadig](https://zadig.akeo.ie), choose **Options → List All Devices**, pick **STM32 STLink** and nothing else, and install **WinUSB**.
- **Linux** needs a USB rule. Setup prints the commands.

## 2. Open the dryer

Unplug it from the wall and take the filament out. Warm the two rubber feet with the hair dryer, peel them off, and remove the 4 screws underneath.

| Feet | Screws |
|---|---|
| ![Bottom of the dryer with its two rubber feet](photos/rubber-feet.jpg) | ![The four case screws under the feet](photos/case-screws.jpg) |

The board should say **Dryer_Pro_V14**. Leave its cables plugged in.

![The control board, marked Dryer_Pro_V14](photos/board-closeup.jpg)

## 3. Wire the ST-Link

**Measure it before it touches the dryer.** Some clones put out too much voltage on the pin marked 3.3V. Plug the ST-Link into the computer, set the multimeter to DC volts, and put black on GND and red on 3.3V. Between 3.0 and 3.6 V is fine. **Above 3.6 V, don't use it.**

Unplug the ST-Link again. Find **J25**, the row of 5 holes near FAN1 (not J26, the 3 holes beside it), and press the header pins into it at a slight tilt so they touch the sides.

![J25, with its square VCC hole on the right](photos/j25-header.jpg)

| ST-Link | J25 |
|---|---|
| 3.3V | VCC, the square hole |
| SWDIO | DIO |
| SWCLK | CLK |
| GND | GND |
| **5V** | **Nothing, ever** |
| RST | Nothing |

Go by the labels printed on your ST-Link, because pin positions differ.

| On the board | On the ST-Link |
|---|---|
| ![Four wires on J25](photos/wires-on-board.jpg) | ![Four wires on the ST-Link](photos/wires-on-stlink.jpg) |

*In these photos: red is 3.3V, white DIO, green CLK, black GND.*

Check every wire, then plug the ST-Link into the computer. The dryer's screen stays dark.

## 4. Test, back up and flash

```bash
python3 dryer.py test
```

```bash
python3 dryer.py backup
```

`backup` saves the dryer's firmware in `backups/` and checks that it's a version we know. **If it says stop, don't flash.** Copy the dryer's folder somewhere safe: it's your way back to the factory firmware.

```bash
python3 dryer.py flash
```

`flash` builds the firmware from your backup, asks you to confirm, installs it and checks every byte. It keeps your settings. Don't touch the wires while it runs, about 30 seconds.

A loose wire does no harm. Press the pins in again and repeat the command.

## 5. Close up

Unplug the ST-Link, remove the wires and header pins, and **count them** so nothing metal is left inside. Close the case, refit the feet and plug the dryer in.

If you're adding an ESP32, fit it before you close the case: see [Home Assistant](home-assistant.md).

## 6. First runs

1. **Match the temperature** to a thermometer, because yours can be a few degrees off.
2. **Teach it each heater's limit.** Until then it runs with no limit.

   Both are in [Calibrate your dryer](../README.md#calibrate-your-dryer), with pictures.
3. **Stay nearby.** Unplug the dryer if you smell burning, see any warping or get an E code.

## Go back to the factory firmware

Wire the ST-Link as before, then run:

```bash
python3 dryer.py restore
```

## If something goes wrong

| Problem | What to do |
|---|---|
| No ST-Link found | Try another USB port. On Windows or Linux, see step 1 |
| The chip doesn't answer | Press the pins in again. Check that DIO and CLK aren't swapped and 3.3V is on the square hole |
| It says it's trying again slower | Normal with long or loose wires |
| Writing or checking failed | Press the pins in and run the same command again. A half-written dryer can always be flashed again |
| The dryer's program is a version we don't know | Don't flash it. Nothing was changed, and what was read is in `backups/` |

## Coming from Faux Pi

`backup` recognizes a dryer that runs Faux Pi or the original 90 °C mod, and rebuilds the factory firmware from it. If you have a Faux Pi `backups` folder, you can copy your dryer's `B-...` folder into ours.

Don't run Faux Pi's own Flash step on this firmware. It would remove everything we add.

## Move to a newer release

1. Read the [release notes](https://github.com/SK360/x4l-dry-harder/releases/latest). They say whether the ESP32 must be updated first, and whether a heater must learn its limit again.
2. Download and unzip the new release into its own folder.
3. Copy the `backups` folder from the old folder into the new one. **It holds your factory firmware, so keep a second copy somewhere safe.**
4. In the new folder, run `python3 dryer.py setup`.
5. If you have the ESP32, copy the new `x4l-dryer.yaml` and `components/` into ESPHome and install them. Keep your own changes to the settings file.
6. Install the firmware [over Wi-Fi](wireless-updates.md), or with the ST-Link and `python3 dryer.py flash`. Both keep your calibration, learned limits and settings.
