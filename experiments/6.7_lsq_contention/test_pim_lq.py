"""Positive controls for the reducer. These are synthetic events, not gem5 results."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pim_lq import read_trace, summarize


class AdmissionTests(unittest.TestCase):
    def test_capacity_credit_and_deduplication(self):
        # Deliberately duplicate a (tick, SN) across stage labels to test the union.
        lines = [
            "0: lsq: enter 3",
            "0: iew: publish 1",
            "333: rename: rename 5 0x1234 -1 0 1 0 0",  # -1 + 1 still blocks
            "333: iew: iew 8 0x4560 0",
            "333: rename: rename 8 0x4560 0 0 1 0 0",
            "666: rename: both_full",
            "666: rename: rename_both 5 0x1234 0 2 1 0 0",  # credit-only failure
            "666: iew: iew 10 0x800002a0 0",  # completion MMIO
            "999: lsq: squash 3",
            "999: lsq: enter 4",  # outside the most recent credit publication
            "1332: rename: rename 11 0x9876 0 1 1 0 0",
            "1665: lsq: retire 4",
            "1665: lsq: victim_retire 5",
        ]
        with TemporaryDirectory() as tmp:
            trace = Path(tmp) / "pim-lq.trace"
            trace.write_text("\n".join(lines) + "\n")
            events = read_trace(trace)
        row = summarize("test", 0, 1998, 333, events)
        for key, value in {
            "pim_slot_cycles": 5, "retired_launches": 1, "squashed_launches": 1,
            "max_pim_entries": 1, "blocked_attempts": 4, "blocked_cycles": 3,
            "blocked_loads": 3, "blocked_retired_loads": 1, "both_full_guard_ticks": 1,
            "physical_full_attempts": 2, "lq_test_clears_attempts": 2,
            "physical_full_lq_test_clears_attempts": 1,
        }.items():
            with self.subTest(key=key):
                self.assertEqual(row[key], value)
        self.assertEqual(summarize("partial", 333, 999, 333, events)["pim_slot_cycles"], 2)


if __name__ == "__main__":
    unittest.main()
