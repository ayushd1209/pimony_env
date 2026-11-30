# Llama cache-conflict A/B (after the thesis)

In the Llama PIM runs of 2026-11-29 (`../llama`), the CPU adds up W1's and W3's results from
three partial-result slabs of 8192 FP16 = 16 KB each, stored back to back. The L1 data cache
(16 KB, 2-way, 64 B lines) has 128 sets of 2 lines, and addresses a multiple of 8 KB apart
share a set. So the three slabs share their sets, and each output needs 3 lines in a set
that holds 2: every load evicts a line that the next one needs.

This A/B tests that cause with one variable: a 64 B gap between the slabs, which puts the
three lines of each output in three different sets.

| Program | Gap between the slabs |
|---|---|
| `llama_pim_gap` | 64 B |
| `llama_pim_gap0` | none, as on 2026-11-29 |

The gap is a data word (`pim_gap`), not code, so the two programs run the same instructions
and their loaded images differ in one byte. Sources, build commands and the one-byte check:
`gem5/configs/scratch/progs/llama/gap/README.md`. Hosts as in `../llama/README.md`; the
speedups use the same baselines (`llama_blas_v2_<host>`).

## Steps

Run from the repo root, after building the two programs.

1. **Run** the 6 simulations (gap and gap0 on minor, o3, o3v61). They take 3 to 7 hours each,
   depending on how many run at once. A run folder that already exists is skipped:
   ```
   experiments/llama_gap/run.sh
   ```

2. **Numbers**: prints two tables, and writes `ab.csv` next to this file once all six runs
   and the three baselines have finished (10 stats blocks each).
   ```
   python3 experiments/llama_gap/parse.py
   ```

   Both default to `gem5/m5out`, where the baselines are. A fresh copy in another folder
   (`run.sh m5out/rerun`, `parse.py m5out/rerun`) needs the three `llama_blas_v2_<host>`
   runs in that folder too.

   The two tables:
   - Matmul sections 1, 3, 5, 7: cycles and speedup, gap0 against gap. "same instructions"
     checks the premise: the instruction counts of every matmul section are equal.
   - Section 5 (W1 + W3): L1D line fetches for loads and cycles. The minimum, 1,536, is every
     result line fetched once (2 matrices x 3 slabs x 16 KB / 64 B).

Why gap0 and not the 2026-11-29 runs as the "before": making the gap a data word changed the
code a little, and that alone moved the O3 matmul by 0.8% (`llama_pim_o3` 2,156,458 cycles,
`llama_pim_gap0_o3` 2,139,535). gap and gap0 share the code, so their difference is the gap's.
