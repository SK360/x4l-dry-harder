# Using the dryer

Presets, Always On and more about calibration. For all the differences from the stock firmware, see the [README](../README.md#whats-different-from-the-stock-firmware). For steady high heat see [Heater limit](heater-limit.md), and for phone and PC control see [Home Assistant](home-assistant.md).

The maximum can also be 90 or 95 °C: `python3 dryer.py flash --max 90`. The heater limit has only been tried on a real dryer at 100 °C.

**Check your spool before going above 70 °C.** Some plastic spools soften there.

## Presets

A preset sets the temperature. Change it afterwards as usual.

| | PLA | ABS | PETG | PET | PC | ASA | PA | PA-CF | TPU |
|---|---|---|---|---|---|---|---|---|---|
| Factory | 50 | 75 | 65 | 75 | 75 | 75 | 75 | 75 | 60 |
| Now, °C | 50 | **70** | **60** | 75 | 75 | 75 | 75 | **85** | **65** |

If the filament's own label says something else, follow the label.

## Always On

When setting the time, press **▲** past 48 hours or **▼** past 0. The time blinks `--:On:--` and drying runs until you stop it.

<img src="images/screens/always-on.svg" width="330" alt="The time field shows --:On:--">

It only works at 90 °C or below. Raising the temperature further, or losing power, puts the timer back to 48 hours.

## More about calibration

The steps, with pictures, are in the [README](../README.md#1-match-the-temperature).

- **Points** can be as close as 2.5 °C. Closer than that, the new one replaces the old. Each chamber holds 12.
- **Outside your points,** the dryer uses the correction from the nearest one.
- **Each correction** can be from −8 to +15 °C.
- **The calibration screen always shows Celsius.**
- **It saves by itself** after 15 seconds without a key.
- **To clear a chamber's points,** hold **▲** and **▼** for 3 seconds in calibration mode until `CLEAr` shows, then press **⚙**.
- **Flashing keeps your points.** Restoring the factory firmware erases them.
- **To change the starting values,** edit `base/per_chamber_calibration.txt` before you flash. That clears saved points, because they were corrections to the old values.

If calibrating moves a chamber by more than a few degrees after its heater limit was learned, learn that side again. The limit follows the air reading.
