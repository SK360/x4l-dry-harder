# Our changes to the Faux Pi kit

`get_kit.py` applies `kit.patch` to the kit it downloads. The patch fits Faux Pi V8.8(b), commit `501946c`.

| Kit file | Change |
|---|---|
| `tools/fauxpi.py` | `write` keeps the dryer's settings and learned heater limits, and keeps calibration points when our firmware is involved |
| `tools/check_backup.py` | The backup step recognizes a dryer running our firmware. Without this it stops, and can save our firmware as the "factory" backup |
| `tools/dry_harder.py` (new) | Takes our changes off an image in memory, so the kit can see what is underneath |
| `dev/harness.py` | The emulated heater can be read in 0.1 °C steps, like the real one |
| `dev/verify_asm.py` | The branch checker skips `blx`, which has no fixed target |

The kit's `SHA256SUMS.txt` describes the unpatched kit, so it won't match these files.

If you add a hook or use more flash, update `OUR_SITES` and `OUR_SPACE` in `dry_harder.py`. To remake the patch after editing files in `kit/`:

```bash
cd kit
git add -N tools/dry_harder.py
git diff --binary > ../kit-changes/kit.patch
```
