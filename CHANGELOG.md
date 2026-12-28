# Changelog

Every version so far has been tested on one dryer only. Someone else [installed 1.1](https://github.com/SK360/x4l-dry-harder/issues/1), without wireless updates, and reports that it heats at 100 °C. The version is in the [dryer's start-up text](docs/developing.md#the-version-text). Before 1.0, versions were known only by the build tags at the end of it.

| Date (2026) | Version | What changed |
|---|---|---|
| 28 December | **1.1.1** | Fixes to the install tool and guides only. The dryer and ESP32 software is the same as in 1.1, and still reports 1.1. `flash` and `update-file` no longer crash on a dryer that has had Verhogladov's 90 °C mod, which leaves zeros at `0x1DDD0`. The harmless coresight warning is hidden. Clearer ESP32 setup: an API key command for Windows, and where `components` goes |
| 23 December | **1.1** | Presets: PETG 65, PC 80, PA 85, PA-CF 90, TPU 70 °C. Before this: 60, 75, 75, 85, 65. Presets also set the drying time, unless the chamber is drying. A chamber restarted within 5 seconds of a stop keeps its fan; the factory firmware switched it off with the heater on. Home Assistant shows 44 entities instead of 75; [what to do](docs/home-assistant.md#coming-from-10). Run on a real dryer at 100 °C: the right side for 4 hours, before the fan fix was added, and the left side for 4 hours with it. No cutouts |
| 22 December | **1.0** | Reports itself as `X4L Dry Harder 1.0` instead of `FauxPi V8.8(b) ...`. Nothing else changed. Installed over Wi-Fi |
| 21 December | `+hl41+wl1` | Reports its version on request. Installed over Wi-Fi |
| 21 December | `+hl41`, with updater | Wireless updates |
| 21 December | `+hl41` | Learning leaves a gap below the cutoff, and each repeat cutout lowers the limit by at least 1 °C. Before this, the right heater cut out five times in 11 minutes |
| 21 December | `+hl4` | Heater limit learned by the dryer, with choices on its panel |
| 11 December | `+hl32` | Steady from a cold start |
| 11 December | `+hl31` | Tuned values built in |
| 11 December | `+hl3` | Predictive controller, replacing a simple taper that swung between 107 and 115 °C |
| 10 December | `+hl2` | Keeps the firmware's own request separate. Before this, power could only fall |
| 10 December | `+hl` | First heater limit |
| 10 December | `+ctl` | Serial commands |
| 10 December | `+stat` | Status output |
| 9 December | | Starting point: Faux Pi V8.8(b) at 100 °C |

## Project

| Date (2026) | What changed |
|---|---|
| 22 December | Stands alone: `dryer.py` sets up, backs up, flashes and restores without the Faux Pi kit |
| 22 December | The ESP32 accepts the new name and the old one. Update the ESP32 before the dryer |
