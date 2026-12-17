"""Screens that read a knob's raw count: one step per wheel notch there too.

A window sends each wheel notch or drag detent as several wire counts
([panel] encoder_counts, 4 on the mk1 Digitakt and Digitone), because the
firmware's encoder driver has a dead zone and at one count most knobs felt
dead. Some screens do not use the driver: they read the event's count
straight, so at four counts a notch they move four steps a notch. The
Digitakt 1.53 name editor (NameView, the PROJECT NAME screen) is one: a notch
of LEVEL/DATA moved four letters.

The device file names, per firmware, the instruction just after each of
those raw reads ([[raw_knob]] sites, where d0 holds the count, already
multiplied for a pushed knob). A code hook there divides d0 by
encoder_counts, rounding away from zero, so the screen sees one step a
notch while the driver's screens keep their four counts.
"""
from unicorn import UC_HOOK_CODE
from unicorn.m68k_const import UC_M68K_REG_D0


def config_for(device, sha256):
    """-> the [[raw_knob]] entry for the firmware with `sha256`, or None."""
    for cfg in getattr(device, 'raw_knob', None) or ():
        if cfg.get('sha256') == sha256:
            return cfg
    return None


def scale(value, counts):
    """-> `value` (a signed 32-bit count) divided by `counts`, rounding away
    from zero, so a lone count still moves one step."""
    if value & 0x80000000:
        value -= 1 << 32
    if counts <= 1 or value == 0:
        return value
    out = -(-abs(value) // counts)
    return out if value > 0 else -out


def install(uc, sites, counts):
    """Hook each site: d0 /= counts. -> the number of hooks added."""
    if counts <= 1:
        return 0

    def divide(uc, address, size, data):
        d0 = uc.reg_read(UC_M68K_REG_D0)
        uc.reg_write(UC_M68K_REG_D0, scale(d0, counts) & 0xffffffff)

    for site in sites:
        uc.hook_add(UC_HOOK_CODE, divide, begin=site, end=site)
    return len(sites)

