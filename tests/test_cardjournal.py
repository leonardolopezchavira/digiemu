"""The card file gets all of a flush or none of it (emu/cardjournal.py)."""
import os
import tempfile
import unittest

from emu import cardjournal
from emu.esdhc import Card


class CardJournalTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'plusdrive.img')
        with open(self.path, 'wb') as f:
            f.write(b'\x11' * 8192)

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def _read(self):
        with open(self.path, 'rb') as f:
            return f.read()

    def test_runs(self):
        self.assertEqual(cardjournal.runs({5: 1, 3: 9, 4: 8, 10: 7}),
                         [(3, bytes([9, 8, 1])), (10, bytes([7]))])

    def test_a_flush_writes_and_leaves_no_journal(self):
        card = Card(path=self.path)
        card.write_data(25, 2, b'\xaa' * 512)
        card.erase(0, 512)
        card.flush()
        card.close()
        data = self._read()
        self.assertEqual(data[:512], bytes(512))
        self.assertEqual(data[1024:1536], b'\xaa' * 512)
        self.assertEqual(data[512:1024], b'\x11' * 512)
        self.assertFalse(os.path.exists(cardjournal.journal_path(self.path)))

    def test_a_flush_empties_the_overlay_and_reads_stay_the_same(self):
        card = Card(path=self.path)
        card.write_data(25, 2, b'\xaa' * 512)
        card.erase(0, 4096)
        card.write_data(25, 0, b'\xcc' * 512)
        before = card.data_for(18, 0, 8192)
        card.flush()
        self.assertEqual((card.overlay, card.erased), ({}, []))
        self.assertEqual(card.data_for(18, 0, 8192), before)
        card.close()
        self.assertEqual(self._read(), before)

    def test_part_sector_writes_and_erases_read_back(self):
        card = Card(path=self.path)
        card._put(700, b'\x01' * 10)            # inside sector 1
        card.erase(704, 1100)                    # part of sectors 1 and 2
        card.write_data(25, 3, b'\x02' * 600)   # sector 3 and part of 4
        got = card.data_for(18, 0, 4096)
        want = bytearray(b'\x11' * 4096)
        want[700:710] = b'\x01' * 10
        want[704:1100] = bytes(396)
        want[1536:2136] = b'\x02' * 600
        self.assertEqual(got, bytes(want))
        self.assertEqual(card.overlay[700], 1)
        card.flush()
        card.close()
        self.assertEqual(self._read()[:4096], bytes(want))

    def test_a_flush_stopped_after_its_journal_is_finished_at_open(self):
        # As if the process stopped after the journal, before the card.
        cardjournal.write(self.path, [(0, 512)], [(1024, b'\xaa' * 512),
                                                  (9000, b'\xbb' * 4)])
        card = Card(path=self.path)
        got = card.data_for(18, 0, 9004)
        card.close()
        self.assertEqual(got[:512], bytes(512))
        self.assertEqual(got[1024:1536], b'\xaa' * 512)
        self.assertEqual(got[9000:9004], b'\xbb' * 4)
        self.assertFalse(os.path.exists(cardjournal.journal_path(self.path)))

    def test_an_unfinished_journal_is_dropped(self):
        jp = cardjournal.write(self.path, [], [(0, b'\xaa' * 512)])
        with open(jp, 'r+b') as f:
            f.truncate(os.path.getsize(jp) - 2)
        self.assertEqual(cardjournal.recover(self.path), 'dropped')
        self.assertEqual(self._read(), b'\x11' * 8192)
        self.assertFalse(os.path.exists(jp))


if __name__ == '__main__':
    unittest.main()
