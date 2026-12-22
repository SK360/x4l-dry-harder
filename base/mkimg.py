# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Base images from a factory backup: 90 C, per-chamber calibration, on-screen calibration."""
import os
import factory, percal
import oscal_build as ob
_fac = os.environ.get('DRYER_BACKUP')
if not _fac or not os.path.isfile(_fac):
    raise SystemExit("Set DRYER_BACKUP to your factory backup, e.g. backups/B-.../MY_FACTORY_BACKUP.bin")
with open(_fac, 'rb') as f: FAC = f.read()

def base_90c():
    r = factory.build_mod_from(FAC)
    if r is None: raise SystemExit(f"{_fac} isn't firmware this project knows.")
    return bytes(r[2])

def with_percal(vals=None):
    img = bytearray(base_90c()); percal.apply(img, vals or percal.read_values()); return bytes(img)

def base_from_percal(vals):
    """percal values (scale, offset per chamber) -> (C1_L, k_L, C1_R, k_R) for the on-screen build."""
    return (vals['left_offset'], vals['left_scale'], vals['right_offset'], vals['right_scale'])

def oscal(base=ob.IDENTITY):
    img, labels, n = ob.build(base_90c(), base); return img
