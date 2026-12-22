# What we learned about the dryer

From one SpacePi X4L: board Dryer_Pro_V14, chip GD32F303CBT6, factory firmware V0.1.2 of Nov 14 2025.

## The heaters cut themselves out at 100 °C

While the firmware was still asking for full heat, a power meter showed the dryer drop from about 175 W to 5.5 W for 35 to 40 seconds, then recover by itself. No E code appears.

- In 45 minutes without a limit, the left heater cut out 24 times and the right 14.
- The left cut out near 116 °C and the right near 128.6 °C. Over 32 left cutouts, the point followed about 95.5 + 0.244 × air temperature.
- We think each heater has a self-resetting thermal cutoff. We haven't opened one to see.

Faux Pi's guides say its developer's dryer has not tripped in over 120 hours at 100 °C. Dryers may differ, or the cutouts may have gone unseen, because nothing on the screen shows them. A power-metering plug does.

## Faults in the factory firmware

**We fixed none of these.** We found them by reading the firmware. Only the first was also reproduced in the emulator.

| Behavior | Effect |
|---|---|
| Restarting within about 5 seconds of a stop leaves the fan off with the heater on (the countdown at `0x0800144E` isn't cancelled) | Heat without airflow. **Wait 10 seconds before restarting** |
| The fan is never checked | A dead fan isn't reported |
| An air sensor reply with a bad checksum is ignored | The heater keeps using the last good temperature |
| One missed sensor reply raises E4 | Both chambers stop and don't resume |
| The lid check (E3) runs only after 5 minutes, and only below 40 °C air | A lid opened when hot isn't noticed |

E1 (heater over 140 °C) also stops both chambers, not only the one that got too hot.

## Display quirks

- Near the set point the screen reads about 1 °C high: it shows 100 from 99.0 °C.
- On the 100 °C build in Fahrenheit, 200 to 203 °F shows as 100 to 103.

## Notes for Faux Pi

- Its Back up step stops on a dryer running our firmware, and with no backup saved yet it can store our firmware as the factory backup. [Our patch](../kit-changes/README.md) fixes that.
- Its known issues say E1 stops only the affected chamber.
- Its Setup step refuses Python 3.14. pyOCD 0.46.1 installed and passed its self-test there, but we didn't flash with it.

## Our ESP32

- Every ESP32 restart used to send "stop" to the dryer, because ESPHome switches send their default state when they start. `restore_mode: DISABLED` fixed it.
- It fell into a restart loop on the evening of 11 December 2026. The cause is unproven. Heat from the U7 regulator and an ST-Link left connected are suspects.
