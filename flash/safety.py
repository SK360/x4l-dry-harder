# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""The 5V warning and the 3.3V pin check, shown before every command that connects to the dryer.

go(first=True), used by "test", also asks for a multimeter reading of the ST-Link's 3.3V pin before
it is wired to the dryer. Above 3.6 V it stops: that ST-Link must not be used.

Why: 5 V on the dryer's 3.3 V pin destroys its chip, at once and for good. On most ST-Links the 3.3V
and 5V pins sit side by side, and some clones put out far more than 3.3 V on the pin marked 3.3V (one
measured 4.7 V). Software can't catch either in time: the damage happens the moment the ST-Link powers
the board. Q at any prompt stops, with nothing touched."""
import re
import ui      # noqa: F401  (turns on color codes in the Windows console)

ON = "\033[1;97;41m"      # bold white on red
GO = "\033[1;30;42m"      # bold black on green
OFF = "\033[0m"
W = 70
VMIN, VMAX = 3.0, 3.6     # GD32F303 supply range tops out at 3.6 V

BIG = [
    "##    ##   ######         #######  ##     ##",
    "###   ##  ##    ##        ##       ##     ##",
    "####  ##  ##    ##        ######   ##     ##",
    "## ## ##  ##    ##             ##   ##   ## ",
    "##  ####  ##    ##             ##    ## ##  ",
    "##   ###   ######         ######      ###   ",
]

BOX = [
    "",
    "!!!  STOP - READ THIS BEFORE YOU CONNECT  !!!",
    "",
    *BIG,
    "",
    "NEVER CONNECT THE ST-LINK'S 5V PIN.",
    "",
    "5 V on the dryer's 3.3 V pin DESTROYS THE DRYER'S CHIP,",
    "instantly and for good. A dead chip can't be restored.",
    "",
    "On most ST-Links the 3.3V and 5V pins sit SIDE BY SIDE,",
    "and some clones put out too much on the 3.3V pin itself.",
    "",
]

MEASURE = f"""
  FIRST, MEASURE THE ST-LINK'S 3.3V PIN (with a multimeter):

    1. The ST-Link is plugged into the computer, and NOT wired to the dryer
       (no wires on J25 yet - or at least not the VCC wire).
    2. Set the multimeter to DC volts (V with a straight line, 20 V range).
    3. Black probe on the ST-Link's GND pin, red probe on its 3.3V pin.
    4. It should read about 3.3 V. Anything from {VMIN:.1f} to {VMAX:.1f} V is fine.
       ABOVE {VMAX:.1f} V: that ST-Link is faulty and would destroy the dryer's
       chip. Don't use it. (One clone read 4.7 V on its "3.3V" pin.)
"""

CHECK = """
  Check your wires against the label printed on the ST-Link:

     ST-Link 3.3V   ->  VCC  (square pad)
     ST-Link SWDIO  ->  DIO
     ST-Link SWCLK  ->  CLK
     ST-Link GND    ->  GND
     ST-Link 5V     ->  NOTHING.  NEVER.
     ST-Link RST    ->  nothing

  And the dryer's power cord is UNPLUGGED from the wall.
"""

REMIND = (f"  This ST-Link's 3.3V pin must have measured {VMIN:.1f}-{VMAX:.1f} V in the test step."
          "\n  New or different ST-Link? Stop (Q) and run  dryer.py test  first.\n")

OK_ANSWERS = {"3.3", "3,3", "3v3", "3.3v", "3.3 v"}
QUIT = {"q", "quit", "stop"}


def red(text):
    print(f"\n  {ON} {text} {OFF}")


def ask(prompt):
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return "q"


def volts(answer):
    """'3.29', '3,3', '3.3v', '3.3 V' -> 3.29 / 3.3; None if it isn't a number."""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*v?\s*", answer)
    return float(m.group(1).replace(",", ".")) if m else None


def measure():
    """Get a reading of the ST-Link's 3.3V pin. True = in range."""
    print(MEASURE)
    while True:
        ans = ask("  Type the voltage your meter shows on the ST-Link's 3.3V pin\n"
                  "  (for example 3.29), or Q to stop: ")
        if ans in QUIT:
            return False
        v = volts(ans)
        if v is None:
            print("\n  Type the number the meter shows, like 3.29.\n")
            continue
        if v > VMAX:
            red(f"{v:.2f} V IS TOO HIGH. DON'T CONNECT THIS ST-LINK TO THE DRYER.")
            print(f"""
  Its "3.3V" pin is putting out {v:.2f} V. The dryer's chip is made for
  {VMIN:.1f}-{VMAX:.1f} V: this ST-Link would destroy it. Check the red probe
  really is on the pin marked 3.3V (not 5V) and measure again. If it still
  reads above {VMAX:.1f} V, the ST-Link is faulty: use a different one, and
  measure that one too. Nothing was touched.
""")
            return False
        if v < VMIN:
            print(f"""
  {v:.2f} V is too low. Check: the ST-Link is plugged into the computer, the
  meter is on DC volts, black probe on GND, red probe on the pin marked 3.3V.
  Then measure again.
""")
            continue
        print(f"\n  {GO} {v:.2f} V - good. {OFF}\n")
        return True


def confirm():
    while True:
        ans = ask("  Type 3.3 and press Enter when VCC is on the ST-Link's 3.3V pin\n"
                  "  and NOTHING is on 5V (or Q to stop): ")
        if ans in OK_ANSWERS:
            print("  OK.\n")
            return True
        if ans in QUIT:
            return False
        red("Not yet: type 3.3 once VCC is on 3.3V and 5V is EMPTY.")
        print()


def go(first=False):
    """Show the warning and wait. True = go on, False = stopped."""
    print("\a", end="")                      # one beep
    print()
    for line in BOX:
        print("  " + ON + line.center(W) + OFF)
    if first:
        if not measure():
            print("\n  Stopped. Nothing was touched.\n")
            return False
        print("  Now connect the 4 wires to J25.")
    print(CHECK)
    if not first:
        print(REMIND)
    if not confirm():
        print("\n  Stopped. Nothing was touched.\n")
        return False
    return True
