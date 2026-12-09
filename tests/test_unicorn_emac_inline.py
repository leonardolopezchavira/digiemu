# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-emac-inline.patch is exact.

The EMAC's fractional MAC/MSAC, MOVE/MOVCLR from an accumulator and MOVE to
an accumulator run as generated code instead of helper calls; with
DIGIEMU_EMAC_INLINE=0 the helpers run as before. The switch is read once per
process, so the same random programs (every MACSR mode: R/T, F/I, S/U, OMC,
sticky PAV bits; word and long operands, upper and lower halves, scale
factors, MAC and MSAC, all four accumulators) run in two processes and must
leave the same registers, accumulators and MACSR. A library without the
patch passes too: both runs take the helpers.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = r'''
import hashlib, random, struct, sys
from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_PROT_ALL, Uc
from unicorn import m68k_const as K
CODE = 0x10000
SPECIAL = [0, 1, 0xffffffff, 0x7fffffff, 0x80000000, 0x40000000, 0x00008000,
           0xffff8000, 0x7fff, 0x00800000, 0xff800000, 0x00000080]
r = random.Random(int(sys.argv[2]))
def val():
    return r.choice(SPECIAL) if r.random() < 0.4 else r.getrandbits(32)
uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
uc.ctl_set_cpu_model(K.UC_CPU_M68K_CFV4E)
uc.mem_map(CODE, 0x10000, UC_PROT_ALL)
h = hashlib.sha256()
for trial in range(int(sys.argv[1])):
    macsr = (r.getrandbits(4) << 4) | (r.getrandbits(4) << 8
                                       if r.random() < 0.2 else 0)
    acc = r.getrandbits(2)
    words = [0xA907, 0xA103 | (acc << 9)]      # MACSR <- D7, ACCacc <- D3
    for _ in range(r.randint(1, 4)):
        a = acc if r.random() < 0.8 else r.getrandbits(2)
        words += [0xA000 | (1 << 9) | ((a & 1) << 7) | 2,      # mac D1,D2
                  (r.getrandbits(1) << 11) | (r.getrandbits(2) << 9)
                  | (r.getrandbits(1) << 8) | (r.getrandbits(1) << 7)
                  | (r.getrandbits(1) << 6) | ((a >> 1) << 4)]
    words += [0xA184 | (r.getrandbits(2) << 9)
              | (0x40 if r.random() < 0.3 else 0),             # move/movclr
              0xA985, 0xAB86, 0xAF80,          # MACSR, ACCext01, ACCext23
              0xA000 | (1 << 9) | 2, 0x0800 | (r.getrandbits(1) << 8),
              0xA981]                          # mac.l, MACSR -> D1
    code = struct.pack('>%dH' % len(words), *words)
    uc.mem_write(CODE, code)
    for k in (0, 4, 5, 6):
        uc.reg_write(K.UC_M68K_REG_D0 + k, 0)
    uc.reg_write(K.UC_M68K_REG_D1, val())
    uc.reg_write(K.UC_M68K_REG_D2, val())
    uc.reg_write(K.UC_M68K_REG_D3, val())
    uc.reg_write(K.UC_M68K_REG_D7, macsr)
    uc.ctl_remove_cache(CODE, CODE + 0x1000)
    uc.emu_start(CODE, CODE + len(code))
    h.update(code)
    for k in (0, 1, 4, 5, 6):
        h.update(struct.pack('>I', uc.reg_read(K.UC_M68K_REG_D0 + k)
                             & 0xffffffff))
print(h.hexdigest())
'''


def _digest(inline, count, seed):
    env = dict(os.environ, DIGIEMU_EMAC_INLINE='1' if inline else '0')
    out = subprocess.run([sys.executable, '-c', PROGRAM, str(count),
                          str(seed)], cwd=ROOT, env=env, capture_output=True,
                         text=True, check=True)
    return out.stdout.strip()


class EmacInlineTest(unittest.TestCase):
    def test_inline_matches_the_helpers(self):
        for seed in (1, 2):
            self.assertEqual(_digest(True, 3000, seed),
                             _digest(False, 3000, seed))


if __name__ == '__main__':
    unittest.main()
