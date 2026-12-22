# Changelog

Every version so far has run on one dryer only. The version is in the [dryer's start-up text](docs/developing.md#the-version-text). Before 1.0, versions were known only by the build tags at the end of it.

| Date (2026) | Version | What changed |
|---|---|---|
| 22 December | **1.0** | Reports itself as `X4L Dry Harder 1.0` instead of `FauxPi V8.8(b) ...`. Nothing else changed. **Not on a real dryer yet** |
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
