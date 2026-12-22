# Using the dryer

What changes on the dryer itself. For steady high heat see [Heater limit](heater-limit.md), and for phone and PC control see [Home Assistant](home-assistant.md).

| | Factory | Now |
|---|---|---|
| Temperature | 45 to 75 °C | 40 to 100 °C |
| Longest drying time | 48 hours | 48 hours, or Always On |
| Calibration | None | On the dryer, for each chamber |

These, and the presets below, come from [Faux Pi](https://github.com/OzarkVigilanceCommittee/Faux-Pi). The maximum can also be 90 or 95 °C: `python3 dryer.py flash --max 90`. The heater limit has only been tried on a real dryer at 100 °C.

**Check your spool before going above 70 °C.** Some plastic spools soften there.

## Presets

A preset sets the temperature. Change it afterwards as usual.

| | PLA | ABS | PETG | PET | PC | ASA | PA | PA-CF | TPU |
|---|---|---|---|---|---|---|---|---|---|
| Factory | 50 | 75 | 65 | 75 | 75 | 75 | 75 | 75 | 60 |
| Now, °C | 50 | **70** | **60** | 75 | 75 | 75 | 75 | **85** | **65** |

If the filament's own label says something else, follow the label.

## Always On

When setting the time, press **UP** past 48 hours or **DOWN** past 0. The time blinks `--:On:--` and drying runs until you stop it.

It only works at 90 °C or below. Raising the temperature further, or losing power, puts the timer back to 48 hours.

## Calibrate the temperature

You need a thermocouple. Feed it in through the filament hole and hold its tip in open air where the filament sits, halfway between the hub and the edge of the spool.

1. Set the chamber's temperature and wait until the thermocouple is steady, 12 to 20 minutes.
2. Select that chamber, then hold **UP** and **DOWN** for about 2 seconds until `CAL` blinks.
3. Press **SET** twice. The screen shows `CAL  L` or `CAL  r`.
4. Press **UP** or **DOWN** until the screen matches the thermocouple.
5. Press **SET** to save.

Repeat at a few temperatures at least 3 °C apart, for example 45, 60, 75, 90 and 100 °C. The dryer blends between them. This screen always shows Celsius.

- **To clear a chamber's points,** hold **UP** and **DOWN** for 3 seconds in calibration mode until `CLEAr` shows, then press **SET**.
- **Flashing keeps your points.** Restoring the factory firmware erases them.
- **To change the starting values,** edit `base/per_chamber_calibration.txt` before you flash. That clears saved points, because they were corrections to the old values.

If calibrating moves a chamber by more than a few degrees after its heater limit was learned, learn that side again. The limit follows the air reading.
