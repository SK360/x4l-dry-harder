# Wireless updates: file, messages and record

Version 1, 2026-12-21, matches `updater.c` and `update_command.c`. The one reference for the updater, the main firmware, the ESP32 component, `make_update.py` and the tests. How updates work: [wireless-updates.md](wireless-updates.md). Change this file first, then the code on both sides.

All numbers are little-endian. **CRC** always means the firmware's own CRC-32: polynomial `0x04C11DB7`, start `0xFFFFFFFF`, most significant bit first, no final XOR (also called CRC-32/MPEG-2). Check value for the text `123456789`: `0x0376E6E7`.

## Update file

64-byte header, then the main firmware from `0x08000800` to its end.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `FPUP` |
| 4 | 2 | Header version, 1 |
| 6 | 2 | Header length, 64 |
| 8 | 12 | Board ID, as read from `0x1FFFF7E8` |
| 20 | 4 | Firmware length: a multiple of 4, 4 to 47104 (46 KB) |
| 24 | 4 | CRC of the firmware |
| 28 | 4 | CRC of the first page (2048 bytes) **with the factory start address `0x08000241` at offset 4** |
| 32 | 24 | Version text, ASCII, padded with zeros, at least one zero |
| 56 | 1 | Learned-line record version |
| 57 | 1 | Bit 0: left needs a new learning run. Bit 1: right. Others 0 |
| 58 | 2 | 0 |
| 60 | 4 | CRC of bytes 0-59 |

File length must be exactly 64 + firmware length.

## Asking the main firmware to update

Uses the existing command format: `!LU1*<checksum>\n` (the side letter is always L and covers the whole dryer).

| Reply | Meaning |
|---|---|
| `FPR LU1 OK 1` | Restarting into the updater. Sent completely before the restart |
| `FPR LU1 BUSY 0` | A chamber is on or about to start, a heater reads 50 °C or more, a heater sensor is faulty, someone is in a menu, or the dryer started less than about 8 s ago |
| `FPR LU1 FAIL 0` | There is no updater on this dryer |

`!LU0*29\n` changes nothing. Its answer is `FPR LU0 OK n`: 0 no updater, 1 updater there, 2 updater there and this firmware is on trial. After an install, 2 and later 1 means it passed; 1 straight away means the install never happened. Firmware without the update command answers `CMD 0`, or `BUSY 0` with a menu open. The ESP32 sends it after every dryer start, which also gives new firmware on trial the answered command it needs.

`!LV0*2A\n` changes nothing and works at any time, also while drying. The answer is the startup line's text without `FauxPi `, then a normal reply:

```
FPV V8.8(b) Extra Crispy 100C +ctl+hl41+wl1
FPR LV0 OK 0
```

It has its own prefix because `FauxPi ` means "the dryer just started" to the ESP32. The ESP32 asks when it doesn't know the version (only the ESP32 restarted) or when the button is pressed, never during an update. Firmware without this command answers `CMD 0` or `BUSY 0`. `+wl1` at the end of the version is the version of the update command (`TAG` in `update_command.py`); `+stat` was dropped to make room.

The request is passed in RAM at `0x20002000`: `0x55504446`, then its bitwise inverse `0xAAAFBBB9`. The updater accepts it after any kind of restart, and always clears it before acting on it. The updater uses the same place for a note to itself (`0x4F474F47` and its inverse): "skip the wait and start the firmware", after LEAVE or a timeout.

## Messages (ESP32 and updater)

115200 baud, 8N1. The ESP32 always speaks first; the updater answers each valid message once.

| Offset | Size | Field |
|---|---|---|
| 0 | 2 | `A5 5A` |
| 2 | 1 | Type |
| 3 | 1 | Number, 0-255, chosen by the ESP32. The answer repeats it |
| 4 | 2 | Payload length, 0-260 |
| 6 | n | Payload |
| 6+n | 4 | CRC of bytes 2 to 5+n |

A message with a bad CRC or length is dropped silently, and the search for `A5 5A` resumes at the byte after the failed start. A gap of more than 50 ms inside a message drops it. The ESP32 resends the same message, with the same number, after 1000 ms without an answer, up to 8 times.

| Type | Name | Payload | Answer |
|---|---|---|---|
| `01` | HELLO | none | INFO |
| `02` | BEGIN | the 64-byte file header | ACK(0) or NAK |
| `03` | DATA | offset (4), then 256 bytes (the last may be shorter, a multiple of 4) | ACK(next offset) or NAK |
| `04` | FINISH | none | ACK(length) once the whole holding area matches the CRC, or NAK |
| `05` | INSTALL | CRC of the firmware (4) | ACK(length) once "install pending" is recorded, then the install starts |
| `06` | LEAVE | none | ACK(0), then the current firmware starts |
| `81` | INFO | see below | |
| `82` | ACK | value (4) | |
| `83` | NAK | reason (1), 3 zero bytes, expected offset (4) | |

**INFO, 24 bytes:** format version 1 (1), updater version (1), reason it is waiting (1), last result (1), board ID (12), first-page CRC as in the file (4), next offset wanted (4).

- Waiting because: 1 asked by the main firmware, 2 SET held, 3 new firmware failed its trial, 4 no working firmware.
- Last result: 0 none, 1 installed and on trial, 2 passed its trial, 3 failed its trial.

**NAK reasons:** 1 wrong order (BEGIN first, or not finished), 2 bad header (including a length that is 0 or not a multiple of 4, and version text without a final zero), 3 other board, 4 too long, 5 first page differs, 6 wrong offset, 7 flash write failed, 8 CRC mismatch, 9 unknown type.

**Rules**
- DATA must arrive in order. A repeat of an already stored piece gets the same ACK if its bytes match what is stored, otherwise NAK 6. A piece from further ahead gets NAK 6 with the offset wanted.
- A repeated BEGIN with the same header, before any DATA, is acknowledged again. Any other BEGIN starts over.
- After NAK 7, carry on from the offset in the answer: that page has to be sent again.
- After FINISH fails with NAK 7 or 8, start again with BEGIN.
- LEAVE gets NAK 1 when there is no working firmware (reason 4).
- INSTALL is accepted only after a successful FINISH, with a matching CRC.
- After 30 s without a valid message (60 s for the first one with reason 3) the updater starts the current firmware. **If there is no working firmware it keeps waiting instead.**
- The updater waits as long as the ESP32 keeps talking. So the ESP32 must send LEAVE when there is nothing to install, and must not send HELLO for ever.
- The updater answers before the next message is sent, and never expects bytes while it writes or erases flash.
- After INSTALL's answer the updater is silent until the new firmware starts. The ESP32 knows the result from the new firmware's boot line, or from INFO if the updater comes back.
- After a gap or a bad CRC, the bytes already received are searched again for a start, not thrown away.
- HELLO, FINISH and LEAVE ignore any payload. The ESP32 always sends them without one.
- Reserved header bits and bytes, and the record version, are not checked by the updater. The file script writes them as 0, and the ESP32 shows what it knows.
- With reason 4 the last install is still recorded as pending. If the same firmware is sent again and the power is lost after FINISH, it installs at the next start without a second INSTALL. That is wanted: the user already asked for that firmware, and there is nothing else to run.
- The ESP32 sends INSTALL only for a user's Install press, never for an upload alone.

## Holding area

`0x0800C000`: firmware, up to 46 KB. `0x08017800` (its last page): the 64-byte header, written when FINISH succeeds.

## Update record

Two pages, `0x0801D800` and `0x0801E000`. 128 entries of 16 bytes each.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | Sequence number, starting at 1, always rising |
| 4 | 1 | Kind |
| 5 | 1 | Start count (kind 3), otherwise 0 |
| 6 | 2 | 0 |
| 8 | 4 | CRC of the firmware concerned |
| 12 | 4 | CRC of bytes 0-11 |

| Kind | Name | Written by |
|---|---|---|
| 1 | Install pending | Updater, after INSTALL |
| 2 | On trial | Updater, after the installed copy has been checked |
| 3 | Trial start number n | Updater, before each start on trial |
| 4 | Passed | **Main firmware** |

- The valid entry with the highest sequence number is the state. No valid entry means normal (as after an ST-Link flash).
- Entries are only ever added to blank space. A damaged entry is skipped, not reused.
- When a page is full, the entry goes on the other page, which is erased first. That page only ever holds older entries.
- The main firmware never erases. Before each trial start the updater makes sure at least 4 blank entries follow the newest one.
- The main firmware writes "Passed" once, when the state is kind 3 and it has run for 60 s and answered a command from the ESP32. In any other state it writes nothing.

## Start-up order

1. Both heater outputs (PA9, PA10) driven low.
2. Read and clear the RAM request.
3. **Install pending:** check the holding area, then record "install pending" again, whole (an entry cut short while being written can read as good once and bad later), and install from the beginning. The rest of the main firmware's space, up to `0x0800BFFF`, is left blank. If the holding area is damaged, wait for the ESP32 with reason 4.
4. Update requested: wait, reason 1. SET held for the first second after the start: wait, reason 2.
5. On trial with 3 starts already: wait 60 s, reason 3, then start the firmware anyway.
6. On trial: add the next start entry (if it can't be written, wait as in step 5, so a trial can never go on uncounted), start the watchdog (8 s; the firmware then sets its own 3 s), start the firmware. The watchdog also runs for a start after a failed trial.
7. Otherwise start the firmware, with the chip as it is after a restart, except that PA9 and PA10 are still held low.
