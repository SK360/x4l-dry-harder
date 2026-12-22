# Wireless updates

**Experimental.** Two updates have worked on a real dryer, 77 seconds each. Recovery from a failed update has only been tested in the emulator, so keep an ST-Link ready.

New firmware goes to the ESP32 over Wi-Fi, then over the serial wires into the dryer. The first install of the updater needs an ST-Link. Exact formats are in [update-format.md](update-format.md).

## Make an update file

```bash
python build.py full.bin --backup MY_FACTORY_BACKUP.bin
python wireless/make_update.py full.bin update.fpup --board-id-file board_id.bin --factory MY_FACTORY_BACKUP.bin
```

The Faux Pi kit's Back up step saves `board_id.bin` next to the backup. A file works on that one board only, because it contains the board's own calibration. Add `--relearn left`, `right` or `both` if a heater must learn again.

## Send it

1. Turn both chambers off and let both heaters cool below 50 °C. Disconnect the ST-Link.
2. Open `http://<ESP32 address>/dryer` and sign in with the ESP32's web login.
3. Choose the `.fpup` file. This only checks it.
4. Press **Install**, then confirm. Leave the dryer plugged in and don't touch its keys. The screen may go blank.
5. Wait for "Installed".

Settings, learned heater limits and calibration points aren't touched.

## How it stays safe

The updater is small, sits in its own part of flash and is never replaced by an update.

1. The main firmware refuses unless both chambers are off and both heaters are below 50 °C.
2. The updater turns both heater outputs off before anything else, and never turns one on.
3. The new firmware goes into a holding area and is checked there. Until then the old firmware is untouched.
4. The updater records "install pending", copies the firmware into place and checks it again. A power cut here restarts the copy.
5. The new firmware is on trial until it has run 60 seconds and answered the ESP32.

| Address | Size | Use | Changed by an update |
|---|---|---|---|
| `0x08000000` | 2 KB | First page. Starts the updater | Never |
| `0x08000800` | 46 KB | Main firmware | Yes |
| `0x0800C000` | 48 KB | Holding area | Yes |
| `0x08018000` | 8 KB | Updater | Never |
| `0x0801A000` | 14 KB | Spare | No |
| `0x0801D800` | 4 KB | Update record | Yes |
| `0x0801E800` | 2 KB | Learned heater limits | Never |
| `0x0801F000` | 2 KB | On-screen calibration points | Never |
| `0x0801F800` | 2 KB | Dryer settings | Never |

A build that needs a different first page can't be sent wirelessly. `make_update.py` refuses it.

## If something goes wrong

| Problem | What to do |
|---|---|
| The update failed and the dryer runs | The old firmware is still there. Read the message and send the file again |
| The new firmware misbehaves | Send an earlier `.fpup` |
| The new firmware won't start, or never passes its trial | After 3 starts, the updater waits 60 seconds at each power-up. Open `/dryer` and send a file |
| You want the updater by hand | Hold SET for the first full second of power-up. **Not tried on a real dryer** |
| Nothing works | Unplug the dryer, then flash `full.bin` with the ST-Link |

## Still to test on a real dryer

- Holding SET at power-up
- Losing power while sending, and while installing
- Recovering from firmware that ignores the ESP32

The update page uses plain HTTP with a login, so use it only on a network you trust.
