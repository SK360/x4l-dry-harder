# Serial output and commands

Header J26 on the dryer's board, 115200 baud, 8N1. For wiring, see [Home Assistant](home-assistant.md#wiring).

Temperatures marked "0.1 °C" are whole numbers: `874` is 87.4 °C.

## What the dryer sends

| Line | When | Contents |
|---|---|---|
| `X4L Dry Harder …` | Start-up | [Firmware version](developing.md#the-version-text) |
| `FP` | Every 2 s, one per side | Readings |
| `FPX` | Every 2 s | Settings and heater limit tuning |
| `FPL` | Every 2 s, learned builds | Learned limits |
| `FPT` | On a cutout, and after saving | What was counted or saved |
| `FPR` | After a command | The answer |
| `FPV` | After `!LV0` | Firmware version |

```
FP L run=1 pwm=100 t=874 rh=12 set=100 htr=1286 rem=171234 ao=0
FPX mat=<L>,<R> tset=<L>,<R> unit=<0|1> hl=<L>,<R> ht=<O>,<K>,<I>,<D>,<W> hc=<L>,<R>
FPL lim=<L>,<R> line=<L>,<R> trips=<L>,<R> st=<L>,<R> res=<L>,<R>
FPT <L|R> trip=<n> peak=<t> air=<t> line=<t> was=<t> mode=<0 normal, 1 learning, 2 checking>
FPT saved=<0 = ok> line=<L>,<R> trips=<L>,<R> st=<L>,<R>
```

| Field | Meaning |
|---|---|
| `run` | 1 while drying |
| `pwm` | Heater power, % |
| `t`, `htr` | Displayed air and heater temperature, 0.1 °C |
| `rh` | Humidity, % |
| `set` | Set temperature, °C |
| `rem` | Seconds left |
| `ao` | 1 while Always On is active |
| `mat` | Material, 1 to 9 |
| `tset` | Set drying time, in half hours |
| `unit` | Temperature unit on the screen |
| `hl` | Fixed heater limits, °C, 0 = none |
| `ht` | Limit tuning, in the order of the commands below |
| `hc` | Heater power ceiling, % |
| `lim`, `line` | Limit in force and learned line, 0.1 °C |
| `trips` | Cutouts counted |
| `st` | 0 not calibrated, 1 learning, 2 learned but not checked, 3 checking, 4 verified, 5 no limit needed, 6 failed |
| `res` | 1 `donE`, 2 `nonE`, 3 `FAIL` (no result), 4 `PASS`, 5 `rEdo`, 6 `FAIL` (three checks) |

## Commands

```
!<side><letter><number>*<checksum>\n        !LT85*15  sets the left side to 85 °C
```

The side is `L` or `R`. The checksum is the XOR of every character between `!` and `*`, as two uppercase hex digits. Lines with a wrong checksum are ignored without an answer. `dryer_control.frame('L', 'T', 85)` makes one.

| Letter | Number | Does |
|---|---|---|
| `T` | 40 to the image's maximum | Temperature, °C |
| `H` | 1 to 96 | Drying time in half hours |
| `M` | 1 to 9 | PLA, ABS, PETG, PET, PC, ASA, PA, PA-CF, TPU. A change sets the [preset's temperature and time](using.md#presets), so send it before `T` and `H` |
| `A` | 0, 1 | Always On |
| `S` | 0, 1 | Stop, start |
| `C` | 0, 95 to 135 | Fixed heater limit, °C. 0 = none |
| `O` | 0 to 100 | Aim this far below the limit, 0.1 °C (default 20) |
| `K` | 0 to 50 | Gain, % per °C (2) |
| `I` | 0 to 255 | Integral time, s (60) |
| `D` | 0 to 30 | Lead time, s (5) |
| `W` | 0 to 100 | Starting power, % (20) |
| `Y` | 0, 1, 2 | Cancel, learn, check |
| `Z` | 0, 95 to 135 | Clear, or set, the learned line, °C at 100 °C air |
| `U` | 0, 1 | `L` only: update status, start an update |
| `V` | 0 | `L` only: firmware version |

`C` applies to one side. `O K I D W` apply to both. All six are lost at power-off; a `Y` result or `Z` is saved.

The answer is `FPR <side><letter><number> <result> <value>`:

| Result | Meaning |
|---|---|
| `OK` | Done |
| `BUSY` | Someone is in a menu, or the chamber can't do it now |
| `RANGE` | Number not allowed |
| `CAP` | Always On needs 90 °C or less |
| `LIMIT` | The panel's own limit stopped short. The value is where it stopped |
| `NOLINE` | Nothing learned yet, so nothing to check |
| `WARM` | Too warm for a check; needs air under 40 °C |
| `FAIL` | Didn't work |
| `CMD` | Unknown command |

Settings go through the panel's own routines, so the panel's limits apply. The dryer handles one command every 100 ms. Updates have their own messages: [update-format.md](update-format.md).
