# Heater limit

## Why

At a 100 °C setting, each heater on our dryer kept losing power on its own. There was no error, and the screen looked normal. We think each heater has a self-resetting thermal cutoff, but haven't opened one to see.

![Heater temperature over 40 minutes: without a limit it drops 20 °C again and again, with the limit it stays level](images/cutouts-and-limit.png)

*Both chambers from cold at 100 °C. Red dots are cutouts. v3.2 is the limiter used now.*

The factory firmware aims the heater at the setting + 30 °C while warming up. At 100 °C that is 130 °C, above the point where both our heaters cut out. The point differs per heater and rises about 1 °C for every 4 °C of chamber air.

## Use it

No ESP32 is needed. The same choices are buttons in [Home Assistant](home-assistant.md).

1. Hold **▲** and **▼** for about 2 seconds, until CAL blinks.
2. Press **⚙** three times. (Twice is the [temperature calibration](../README.md#1-match-the-temperature).)
3. Pick with **▲** and **▼**, then press **⚙**. **L/R**, or 10 seconds without a key, leaves.

| Choice | What happens | Result |
|---|---|---|
| `LEArn` | Heats to 100 °C with no limit until the heater cuts out, then saves the limit | `donE`, or `nonE` if 10 minutes at 98 °C or more pass with no cutout |
| `CHEc` | From cold (air under 40 °C), runs with the learned limit. Passes after 10 minutes at 98 °C or more with no cutout | `PASS`, or `rEdo` if it cut out and the limit was lowered. `FAIL` after three failed checks |
| `CLEAr` | Removes that side's limit | |

Do one chamber at a time: `LEArn`, let it cool, then `CHEc`. Either run shows `FAIL` after 2 hours without a result. Other messages are `noLin` (nothing learned yet), `HOt` (let it cool) and `bUSY`.

Until a side has learned, it has no limit and behaves as before.

## How it works

The dryer learns one number per side: the **line**, which is the cutoff temperature at 100 °C air.

**Limit, worked out every second:**

```
air    = chamber air, held between 85 and 100 °C (85 if the reading is missing)
target = line − (100 − air) / 4 − margin       margin: 2.0 °C at 85 °C air, 0 at 100 °C
limit  = target + 2.0 °C
```

A slow controller holds the heater at the target. The heater gets the lowest of the firmware's own request, the controller's ceiling and a backstop just below the limit, so **this firmware can only lower heater power, never raise it**. The factory's fault checks aren't changed.

**Line, worked out from a cutout in a learning run:**

```
line = peak + (100 − air) / 4 − gap            gap: 0 at 85 °C air, 2.0 °C at 100 °C
```

It is never below 110 °C. A second cutout in the same run, or a failed check, lowers it at least 1 °C.

**A cutout is counted when all of these are true:**

- Heater power has been 15 % or more for 20 seconds while drying.
- The heater reads 5.0 °C below its highest of the last 24 seconds, and that peak was 100 °C or more.
- The air isn't falling as well, which would suggest an open lid.
- The firmware didn't cut its own power just before the peak.
- At least 60 seconds have passed since the last cutout.

The 24 seconds matter: with 16, the rule missed all 26 recorded cutouts.

**Normal runs never change the saved line.** From the second cutout in one run, the limit is lowered for that run only.

## Results on our dryer

| Side | Learning run | Line | Check from cold |
|---|---|---|---|
| Left | Cutout at 118.0 °C after 13 min | 122.5 °C | Passed 21 December. 100 °C air in 35 min |
| Right | Cutout at 130.1 °C after 25 min | 128.2 °C | Passed 21 and 22 December. 100 °C air in 26 and 29 min |

![Left chamber warm-ups: one cutout in the learning run, none in the check](images/left-learned-limit.png)

*Left chamber. "Today" is 21 December 2026, "yesterday" the day before, when the limit was raised by hand.*

**Warm-up isn't faster.** The left side reached 99.8 °C in about 28 minutes without a limit and 100 °C in about 35 minutes with one, though the first run had both chambers on, so it isn't a fair test. The gain is steady heat with no cutouts.

## Known limits

- One dryer, one chamber at a time, on the 100 °C build. Lower heat levels are untested, and a learning run always heats to 100 °C.
- The right side's margin is small: its check peaked about 1 °C below the learning cutout.
- The air overshoots, up to 103 °C on the right, before the factory thermostat takes over.
- A cutout isn't counted if the limiter had already cut power below 15 %.

## If learning doesn't suit a heater

Set the line by hand, with the command `Z` or from Home Assistant. Or install with `python3 dryer.py flash --build limit` and set a fixed limit with the command `C` or [from Home Assistant](home-assistant.md#what-you-get). On our dryer a fixed target of 122 °C worked on the right. The left needed to rise with the air, from 114 °C below 87 °C air to 120 °C near 100 °C.
