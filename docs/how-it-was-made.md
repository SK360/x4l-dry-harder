# How it was made

How each feature works inside: where it hooks in, what the code does, why, and what we got wrong on the way. It's for anyone adding one to their own firmware, by copying our code or writing their own.

- To copy our code into Faux Pi, start with [For the Faux Pi developer](for-faux-pi.md).
- For build steps, checksums and rules, see [Developing](developing.md).

**Contents:** [The method](#the-method) · [Factory firmware reference](#factory-firmware-reference) · [Status output](#status-output) · [Serial commands](#serial-commands) · [Heater limit](#heater-limit) · [Learning the limit](#learning-the-limit) · [Screen menu](#screen-menu) · [Wireless updates](#wireless-updates) · [ESP32](#esp32) · [Backup and flashing](#backup-and-flashing)

## The method

Same as Faux Pi: redirect a few instructions in the factory firmware, and put new code in blank flash.

1. **Find the place.** Read the disassembly, then confirm it by watching the address in the emulator.
2. **Hook it.** Replace 4 bytes with a branch to our code. Where we replace a call, our code makes the original call first.
3. **Check before patching.** Each script compares the original bytes and confirms the new space is blank, or stops.
4. **Test the whole firmware in the emulator,** then on the dryer with a 2-second log.

New code runs from three places, and adds no interrupts:

```mermaid
flowchart LR
  A["Every 1 s<br>0x08004726"] --> B["Status lines"]
  C["Every 100 ms<br>0x08004752"] --> D["Factory key and menu work"]
  D --> E["Screen menu"] --> F["Read one serial command"] --> G["Heater limit"]
  H["Whenever the firmware<br>sets heater power<br>0x08000D88, 0x08000E1C"] --> I["Send the lower of<br>request and limit"]
```

**New RAM isn't cleared at start-up.** It sits above the factory's stack, so the factory start-up code never touches it. Each block begins with a marker value and is set up when the marker is missing. The marker survives a restart, so the serial code also checks that receiving is still on, because a restart always turns it off.

## Factory firmware reference

Factory firmware V0.1.2. These are the parts our features use. Side 0 is left, 1 is right.

**RAM**

| Address | Contents |
|---|---|
| `0x200001CE` | Heater temperatures, 2 × int16, 0.1 °C. New value every 2 s. −32768 = sensor fault |
| `0x2000002C`, `0x200000B4` | Air sensor blocks, left and right. `+0x2B` fault, `+0x60` air as int32, 0.1 °C. The screen shows this + 2 °C |
| `0x2000013C` | Two pointers to the readings: `+0x2C` air, `+0x30` humidity, both floats |
| `0x200001BC` | Pointer to the heater state. `+0x50` and `+0x54` power asked for (0 to 800), `+0x5C` + side: drying |
| `0x20000550` | Per side: set temperature while drying, 0 = stopped |
| `0x20000540` | Seconds left, 2 × uint32 |
| `0x2000055E` | Set temperature, 2 bytes per side: °C, °F |
| `0x20000748` | Saved settings. `+0` unit. Left from `+3`, right from `+8`: temperature, material, time in half hours |
| `0x20000534` | Menu screen, 6 = none |
| `0x200004CC` | Side shown on the screen |
| `0x20000553` | Key pressed: 1 L/R, 2 up, 4 down, 8 SET. Stays set until the next 100 ms tick |

**Code**

| Address | Does |
|---|---|
| `0x08000D88`, `0x08000E1C` | Store left or right heater power, then send it to the timer |
| `0x0800596C` | Send power to the timer: `(0x40012C00, side + 1, value)` |
| `0x08005B94` | Read the keys |
| `0x08005300`, `0x08005504`, `0x0800498C` | Menu screens for temperature, time and material. Each changes its setting by one step per key press |
| `0x08004DE4` | Save the settings to flash |
| `0x08001118` | Tell the rest of the firmware that a run stopped: `(0x81, 0x2000054C)` |
| `0x08000284` | `printf` to J26. It has no `%c` |
| `0x080039A4` | CRC-32 `(address, length)`: polynomial `0x04C11DB7`, starts at `0xFFFFFFFF`, not reflected, no final XOR |
| `0x08003E6C`, `0x08003DAC` | Flash: unlock, lock |
| `0x08003D90`, `0x08003DD4`, `0x08003EA8` | Flash: clear flags `(0x1307)`, erase page, write word |
| `0x08002F6E` | Send 20 bytes to the screen. The last 6 are the material text |

## Status output

Source: `firmware/dryer_status.py`, about 220 bytes. Format: [Serial commands](serial-commands.md#what-the-dryer-sends).

- **Hook:** the call at `0x08004726`, made once a second. We make that call first, because it feeds the watchdog, then print every second time.
- **What it reads:** only the RAM above, plus the timer's `0x40012C38` and `3C`, for the power really sent. That is 0 to 800, so divide by 8 for percent.
- **`t` is the reading + 2 °C,** to match the screen and include your calibration.
- **Each line starts and ends with CR LF.** The factory's own debug messages have no line ends and would run into ours.

**To write your own:** this is the easiest feature to start with, and it makes every other one easier to test.

## Serial commands

Source: `firmware/dryer_control.py`, from `asm_text`. Format: [Serial commands](serial-commands.md#commands).

### Receiving

The factory firmware turns on the serial receiver but sets up nothing to read it. We point DMA0 channel 4 at a 256-byte ring in RAM, so bytes arrive with no interrupt and nothing is lost while the firmware is busy.

| Register | Value |
|---|---|
| `0x40021014` | Set bit 0 (DMA0 clock) |
| `0x40013814` | Set bit 6 (serial receive uses DMA) |
| `0x40020060` | `0x40013804` (serial data) |
| `0x40020064` | The ring's address |
| `0x4002005C` | 256. Counts down, so the write position is 256 minus this |
| `0x40020058` | `0xA1`: on, circular, memory address counts up |

Every 100 ms we read up to one full line. It must have the right length, side and checksum, or it's ignored without an answer. That matters because an ESP32 prints its own start-up text on the same wire.

### Changing a setting

**We press the panel's buttons in software** instead of writing the settings directly. Every limit, rounding rule and Always On rule then stays the panel's.

1. Refuse with `BUSY` if a menu is open or a calibration is running.
2. Remember which side is on the screen, and select ours.
3. Call the menu screen's routine with an "up" or "down" key, again and again, until the setting matches. Stop if it no longer changes.
4. Put the selected side back.

Two more hooks make this work:

| Hook | Why |
|---|---|
| `0x08005B94`, key reading | Returns our pretend key while a command runs, else the real keys |
| `0x08004DE4`, saving | The panel saves to flash on every press. We hold that back and save once, so 40 → 100 °C costs one flash write, not 60 |

**Start and stop** copy what the panel does for a long press at `0x080046A6`–`0x08004716`: reset the time left, set or clear the running temperature and, for a stop, call `0x08001118`.

## Heater limit

Source: `firmware/dryer_control.py`, from `hl_text`. **Plain Python version: [`tests/heater_limit_model.py`](../tests/heater_limit_model.py).** It's about 60 lines, and `tests/test_model.py` proves it gives the same numbers as the dryer's code. Port from that.

### The hook

Every heater power change goes through `0x08000D88` (left) or `0x08000E1C` (right). We replace both:

```
store the request at +0x50 / +0x54, exactly as the factory does
send  min(request, ceiling, backstop)  to the timer
```

**The request must stay as the firmware left it.** Our first version stored the lowered value. While warming up, the firmware holds its last value instead of working out a new one, so every cut became permanent and the chamber starved.

While a limit is set, we also work out the timer value again every 100 ms, so the limit doesn't wait for the firmware's next change.

### The controller

Once a second, for each heater:

| Step | Rule | Why |
|---|---|---|
| Predict | Reading + 5 s of its slope over the last 4 s | The reading lags the heater by 10 to 13 s. It changes every 2 s, so 4 s always spans two changes |
| Aim | 2.0 °C below the limit | Leaves room for the backstop |
| Start controlling | Prediction within 8 °C of the aim. The integral starts at 20 % | Close to what the heater needs to hold |
| Stop controlling | Prediction 30 °C below the aim | With the same 8 °C both ways, each dip gave full power again |
| Ceiling | PI: gain 2 % per °C, integral 60 s | Slow, to suit the lag |
| Integral up | Only while the firmware asks for more than the ceiling | Otherwise it winds up during a pause, then overshoots |
| Integral down | At once, to the backstop's value, if the backstop was what held the power | Without it, the backstop alone made the heater swing ±2.5 °C |

The **backstop** is separate and simple: power falls in a straight line to zero over the last 3.2 °C below the limit, using the higher of the reading and the prediction. It works even if the controller is wrong.

### What we tried

| Version | What it did | On the dryer |
|---|---|---|
| 1 | Backstop only, storing the lowered power | Chamber starved of heat |
| 2 | Backstop only, request kept apart | Heater swung between 107 and 115 °C |
| 3 | Added prediction and PI | ±2.5 °C until we tuned it live |
| 3.1 | Tuned values built in | Still ±2.5 °C from a cold start |
| 3.2 | Integral follows the backstop | Left 113.6 to 115.1 °C, right 122.2 to 122.6 °C, no cutouts |

**The emulator never showed the 3.1 swing.** Tune this on a real heater, with a log.

## Learning the limit

Same file, `hl4_text` and `cal_text`. The formulas are also in the Python model.

### Why one number is enough

Each heater cuts out at a different temperature, and later when the air is warmer. Over 32 cutouts, our left heater followed `95.5 + 0.244 × air`. So we fix the slope at 1/4 and learn one number per side: the **line**, the cutoff at 100 °C air. [The formulas](heater-limit.md#how-it-works)

Air is held between 85 and 100 °C in the formula. If the reading is missing we use 85, which gives the lowest limit.

### Spotting a cutout

The heater has no signal for this. We keep the last 24 readings, one a second, and count a cutout when every test passes:

| Test | What it rules out |
|---|---|
| Drying at 15 % power or more for 20 s | Normal cooling |
| Now 5.0 °C below the highest of the 24 readings | Normal wobble. Held runs fell 2.8 °C at most, 45 recorded cutouts 7.3 to 10.7 °C |
| That highest isn't the oldest reading | A fall that began earlier |
| It's no lower than a slowly falling record of recent peaks (0.1 °C a second) | A point part-way down a longer fall |
| It was 100 °C or more | Warm-up effects |
| Air no more than 2.0 °C below its recent highest | An open lid |
| The firmware's own request wasn't halved in the 20 s before the peak | The firmware easing off, which looks just like a cutout |
| 60 s since the last one | Counting twice |

- **The window has to be long.** Real cutouts take 15 to 20 s to fall 5 °C. With 16 readings, the peak was always the oldest one, and the rule missed all 26 recorded cutouts. It had passed on our simulated heater.
- **Test the request, not the power sent.** Otherwise the limit's own cuts look like the firmware's.
- **Order matters for the request.** In a real cutout the heater peaks first. When the firmware eases off, the request drops first and the heater follows about 10 s later.

### Saving the line

```
line = peak + (100 − air) / 4 − gap         gap: 0 at 85 °C air, up to 2.0 °C at 100 °C
```

The line is never set below 110 °C.

**The gap is there because we first left it out.** At 100 °C air the limit landed exactly on the cutoff. The right heater cut out five times in 11 minutes, lowering the line by less each time. Now there is a gap, and every repeat lowers the line by at least 1 °C.

Saved as 20 bytes in a flash page of its own, `0x0801E800`, with interrupts off while writing:

| Offset | Contents |
|---|---|
| 0 | `0x4C4C4835` |
| 4, 6 | Line, left and right, 0.1 °C. 0 = none |
| 8, 10 | Cutouts counted |
| 12, 13 | Status: 0 none, 2 learned, 4 verified, 5 no limit needed, 6 failed |
| 14, 15 | Failed checks in a row |
| 16 | CRC-32 of the first 16 bytes |

### The runs

| Run | Starts | Ends |
|---|---|---|
| Learn | Sets 100 °C and starts, with no limit until the first cutout | Cutout: line saved. Or 10 min at 98 °C with none: no limit needed |
| Check | Air under 40 °C, using the line | 10 min at 98 °C: verified. Cutout: line lowered. Three failures: failed |
| Normal | Any other start | Never changes the saved line. From the second cutout, the limit is lowered for that run only |

Either run gives up after 2 hours. Stopping early cancels it. An earlier design learned from every run; we dropped that so one odd run can't change a good limit.

## Screen menu

Same file, `cal_text`.

- **Opening it:** the third SET. We compare the calibration's state before and after the factory's 100 ms work. If calibration opened and closed again within 1.5 s, that was a quick third press. Nothing was adjusted, so no point is saved, and Faux Pi's own code needs no change.
- **Keys:** the key hook handles them while the menu is open, then clears the key at `0x20000553`. Without that, one press acts twice.
- **Text:** the calibration's screen hook ends with a jump to `0x08002F6E`, at `0x080076D8`. We point that at our code, which copies the 20 bytes and replaces the last 6. Bit 0 of each is an icon, so it's kept.
- **Starting a run:** it queues the same `T100` and `S1` as the serial commands, one per 100 ms, then checks that drying started.

### The heater limit without the serial commands

We haven't built this, but here is what it would take.

| For | Keep | Drop |
|---|---|---|
| A fixed limit | `0x08000D88`, `0x08000E1C`, and the 100 ms hook calling only `hl_tick` | All serial code, the key and save hooks |
| Learning too | Also the screen menu, the key and save hooks, and the `T` and `S` commands, which start the runs | Receiving, the status lines, the other commands |

In both, call `hl_defaults` yourself at start-up. `ctl_init` does it now, next to the serial set-up. The learning part sets itself up on its first tick.

## Wireless updates

Source: `wireless/`. Message and file formats: [update-format.md](update-format.md). Flash layout: [Wireless updates](wireless-updates.md#how-it-stays-safe).

There are two parts, both in C.

**`updater.c`** has 8 KB of its own at `0x08018000`. The start address in the first page points to it, so it runs first at every power-up:

1. Turn both heater outputs off.
2. Read the newest entry in the update record.
3. If an install is pending, copy it over the main firmware, check it, record "on trial" and restart.
4. If the main firmware asked for an update, or SET is held, wait for the ESP32.
5. If on trial, add one to the start count. After three, wait 60 s for a replacement.
6. Otherwise start the main firmware.

**`update_command.c`** goes into the main firmware. `!LU1` checks that the dryer is idle and cool, leaves a note in RAM and restarts. It also records "passed" after 60 s, once the firmware has answered a command.

| Choice | Why |
|---|---|
| Receive into a holding area, install later | A lost connection can't harm the running firmware |
| The install always runs from start-up | A power cut during the copy just starts it again |
| Record entries are only added, each with a number and a CRC. The page with the newest one is never erased | A power cut can lose the last entry, never the one before |
| Every erase and write goes through one check | It can't touch the first page, itself or the dryer's saved data |
| No interrupts, and nothing used outside its 8 KB | Everything else may be half replaced |
| Never replaced by an update | There is always something to recover with |
| Files carry the chip's ID and a checksum of the first page | A file for another dryer is refused |

**What went into proving it:** the emulator cut the power at 6,936 points during updates. Recovery on a real dryer is still untested.

`build_updater.py` places the compiled code itself, so only clang is needed, not a full ARM toolchain. It refuses global variables, since nothing would set them up.

## ESP32

Source: `esp32/`. Fitting it: [Home Assistant](home-assistant.md).

- **The config** reads the status lines and sends commands. It keeps no rules of its own: the dryer decides, and the reply is what gets shown.
- **`updater_core.cpp`** is the update protocol in plain C++, with no ESPHome in it. That's how `test_esp32.py` can run it against the real updater in the emulator.
- **While an update runs, everything else is blocked from sending.** One function, `commands_paused()`, decides.

| Problem | Fix |
|---|---|
| Every ESP32 restart stopped the dryer, because ESPHome switches send their state at start | `restore_mode: DISABLED` on the switches |
| Switches flicked back after a press | Hold the new state for 6 s, until the status lines catch up |
| Broken lines gave false readings | A line counts only if every field is there |
| Moving the limit automatically from the ESP32 fought the settings | Removed. Learning now happens in the dryer |

## Backup and flashing

Source: `base/undo.py` and `flash/flasher.py`. As a patch for Faux Pi: [for-faux-pi.patch](for-faux-pi.patch).

Faux Pi's tools recognize a dryer by comparing bytes, and our hooks change some of them. We didn't teach each check about every build. **We take our changes off a copy in memory, then run the original check on what's left.** That needs only the original bytes of each hook and the ranges our code uses. An altered factory byte is still caught.

Before writing, the flashing tool reads three things from the dryer and puts them into the new image, if they're valid and still fit:

| Data | Kept if |
|---|---|
| Learned lines, `0x0801E800` | CRC is right and the new build can use them |
| Settings, `0x0801F800` | Valid, and the temperatures are within the new maximum |
| Calibration points, `0x0801F000` | Both builds have the same starting calibration |
