# Home Assistant

An ESP32 inside the dryer reads the status lines, sends commands and serves the update page. The dryer works the same without it.

It was built on a Seeed XIAO ESP32C3 with ESPHome 2026.12.2. Another ESP32 needs its own `board:` and pins in `x4l-dryer.yaml`.

## Parts

- An ESP32-C3 board. Ours is a Seeed XIAO ESP32C3
- Two 1 kΩ resistors
- One 100 to 220 µF capacitor
- Thin wire, and a soldering iron

## Wiring

**Unplug the dryer from the wall first.** Work only on the low-voltage side of the board.

![Wiring between the dryer board and the ESP32](../esp32/wiring.svg)

| Dryer | ESP32 |
|---|---|
| J26 TX, through 1 kΩ | GPIO20 (D7), receive |
| J26 RX, through 1 kΩ | GPIO21 (D6), send |
| J26 GND | GND |
| U7 tab, 5 V | 5V |

- Fit a 100 to 220 µF capacitor between 5V and GND at the ESP32.
- U7's left leg is 12 V. Never connect it to the ESP32.
- Never plug in USB-C while the dryer's 5 V is connected.
- U7 runs hot. With both chambers at 100 °C, our ESP32's chip reached 90 °C after 36 minutes; with one it stays between 65 and 76 °C. A small 12 V to 5 V buck converter should help, but we haven't fitted one.

## Install

[Install the dryer's firmware](install.md) first. Take the files below from the same release.

1. Copy the lines from `esp32/secrets.example.yaml` into ESPHome's `secrets.yaml` and fill in your own values.
2. Copy `x4l-dryer.yaml` and `components/`, both in `esp32/`, into the ESPHome folder, side by side. In Home Assistant it looks like this:

   ```
   /config/esphome/secrets.yaml
   /config/esphome/x4l-dryer.yaml
   /config/esphome/components/dryer_update/
   ```
3. Compile before you install. The first time takes several minutes.
4. Install, by USB before the ESP32 is wired in, or over Wi-Fi after that.
5. Add the device in Home Assistant. If the temperatures show in °F, change each sensor's unit there.

Compile again before you move to a new ESPHome version, because one can break the component.

## What you get

- **Readings:** air and heater temperature, humidity, heater power, time left, material.
- **Controls:** temperature, drying time, material, drying on or off, Always On.
- **Heater limit:** Learn, Check and Cancel for each side, the calibration status, the learned line and the dryer's own cutout count.
- **Updates:** state, progress and last result. The page is at `http://<ESP32 address>/dryer`.
- **Remote control switch:** turn it off to block every command.

Seven more start hidden, because you rarely need them: Clear for each side, the heater limit in force on each side, the last dryer message, the ESP32's uptime and its last restart reason. To use one, enable it on the device's page in Home Assistant.

There is no heater limit to set, because [the dryer learns it](heater-limit.md). If you built the firmware [without learning](heater-limit.md#if-learning-doesnt-suit-a-heater), set a fixed one with the action `esphome.x4l_dryer_set_heater_limit`: `side` is `L` or `R`, `value` is 95 to 135 °C, or 0 for none. With a learned limit it is only a cap, and the calibration status says so.

### Coming from 1.0

24 old entities are gone, mostly heater targets, tuning and duplicate counts. Home Assistant removed them by itself when ours reconnected. The seven hidden ones stay visible if you already had them, so disable them yourself. A fixed limit or tuning set in 1.0 isn't carried over.

Restarting the ESP32 doesn't stop the dryer.
