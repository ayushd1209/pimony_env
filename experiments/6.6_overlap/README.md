# 6.6 Filling the wait: overlap and interference (Figure 6.5)

One GPT-3 decode layer on the default O3CPU, all runs from `gpt3/gpt3.c` with only the
compile flags differing (build lines: `gem5/configs/scratch/progs/gpt3/gpt3_lab_notes.md`,
"attention-head split, rerun with the GELU fix", 2026-10-20):

| Run | Program (`progs/gpt3/`) | Flag | What it does |
|---|---|---|---|
| `gpt3_hs2_n0_o3` | `gpt3_hs2_n0` | `-DPIM_ATT_N=0` | reference: no overlap, all heads on the CPU |
| `gpt3_hs2_mm_o3` | `gpt3_hs2_mm` | `-DPIM_OV_MM=1` | 1st overlap: read Q's results while PIM computes K, K's while it computes V |
| `gpt3_hs2_att_o3` | `gpt3_hs2_att` | `-DPIM_OV_ATT=1` | 2nd overlap: scores and softmax while PIM computes V |
| `gpt3_hs2_n28_o3` | `gpt3_hs2_n28` | `-DPIM_ATT_N=28` | 28 attention heads on PIM |
| `gpt3_hs2_n32_o3` | `gpt3_hs2_n32` | `-DPIM_ATT_N=32` | all 32 attention heads on PIM |

Sections are the layer's eight stats blocks: 1 LN1 + QKV, 2 attention, 3 Wo,
4 residual 1 + LN2, 5 W1, 6 GELU, 7 W2, 8 residual 2. Cycles = simTicks / 333,
CPU asleep = cycles - numCycles. These runs are compared with each other, not with
the CPU-only baseline. Figure 6.6 (one attention head on PIM) is a drawing, not data,
and stays in `docs/diagrams/`.

## Steps

Run from the repo root.

1. **Run** the 5 simulations (1 to 2.5 hours each) in the background inside
   `gem5-container`. Existing run folders are skipped, so give a new output folder
   for a fresh copy (`DRY=1` prints only):
   ```
   experiments/6.6_overlap/run.sh m5out/rerun
   ```
2. **Numbers**: prints them and writes `runs.csv`, `overlap.csv` and `fig6_5.csv`.
   ```
   python3 experiments/6.6_overlap/parse.py m5out/rerun
   ```
   Without an argument it reads the thesis runs in `gem5/m5out`.
3. **Figure**: draws `fig6_5.svg`, `.pdf` and `.png` from `fig6_5.csv` (`--svg-only`
   skips the PDF and PNG, which need Microsoft Edge from Windows).
   ```
   python3 experiments/6.6_overlap/plot.py
   ```

## Expected result

What `parse.py` prints for the thesis runs. The SVG that `plot.py` draws from these
numbers is byte-identical to the thesis Figure 6.5. The L2 miss latency is the
average over sections 1 + 2 (`demandMissLatency / demandMisses`), relative to the
no-overlap run.

```
run                   layer  attention    asleep attn asleep CPU L2 misses
gpt3_hs2_n0_o3    3,594,981  1,934,445   966,387           0        11,109
gpt3_hs2_mm_o3    3,546,063  1,951,539   902,837           0        11,035
gpt3_hs2_att_o3   3,535,938    572,340   859,225           0        11,059
gpt3_hs2_n28_o3   2,875,654  1,222,930 1,043,665      83,161         4,856
gpt3_hs2_n32_o3   2,724,040  1,073,518 1,055,479      95,467         2,310

Reference run (no overlap, all heads on the CPU)
CPU asleep: 26.9% of the layer; Wo + W1 + W2 hold 75.6% of it, QKV 24.4%
Attention: 53.8% of the layer, 2.00x the CPU's total sleep (the PIM is idle in it)

Overlap (sections 1 + 2, N=0)
no overlap                    2,324,677 (+0.0% vs the row above)  L2 miss latency +0.0% (CPU loads +0.0%)
1st overlap: Q, K read-back   2,285,387 (-1.7% vs the row above)  L2 miss latency +0.5% (CPU loads +0.8%)
2nd overlap: scores early     2,263,927 (-0.9% vs the row above)  L2 miss latency +1.9% (CPU loads +3.3%)

Attention heads on PIM (vs N=0)
n28  attention -36.8%, layer -20.0%
n32  attention -44.5%, layer -24.2%
All 32 on PIM: CPU asleep 8.9% of attention; CPU L2 misses x0.21; CPU time per head x0.51 of a CPU head
```

## PIM launch occupancy in the O3 load queue

The instrumented experiment uses the fence-fix `gpt3_att_o3_f2` reference at
`ed427c0e`, with MEM_FIRST, 32 LQ entries, and 32 SQ entries. The binary
runs one full GPT-3 decode layer from power-on. Block 1 includes scores moved
into the QKV phase. Block 2 contains the remaining attention work.

The `PimLQ` trace follows each dynamic `pim.gemv` or `pim.dispatch` from
physical LQ insertion to removal. A squashed launch contributes its actual
residence time, even if it never issued. A slot-cycle is one launch occupying
one entry for one elapsed CPU clock period. The average includes quiescent
time. It is measured in entries out of 32. Launch residency ends at LQ removal.
The downstream PIM job can continue after that point.

For each rejected conventional load, the trace records its sequence number
at the rename credit check or at IEW dispatch. The reducer distinguishes a
physically full LQ from exhausted rename credits, including reservations for
incoming loads. At rename it adds back only currently resident launches included
in the stage's advertised occupancy. At IEW it uses physical free entries.
One (cycle, sequence number) pair counts as one attempt across both stages.
The reducer also reports distinct cycles and distinct victim loads, including
how many subsequently retired. It excludes prefetches, atomics, launches, and
the two completion-MMIO load PCs in this ELF. A cleared LQ test measures an
admission opportunity at the observed machine state. Translating these events
into an end-to-end speedup would require a timing-changing comparison.

The run directory holds the exact patch against the historical revision, binary
and configuration hashes, raw trace, and simulator statistics. From the project
root, regenerate the per-section and per-launch CSVs with
`python3 experiments/6.6_overlap/pim_lq.py`. The reducer checks the original
configuration, all ten stats dumps, and the normal simulator exit before writing
the results.

The verified layer took 3,738,011 elapsed cycles and committed 1,972,447
instructions and 2,485,191 micro-ops, identical to the reference. The 25 retired
and 4 squashed launches occupied 14,764 slot-cycles. Peak occupancy was one
entry and mean occupancy was 0.003950 entries (0.0123% of the 32-entry LQ).
Retired launches averaged 589.48 cycles of residence. Squashed launches averaged
6.75. No conventional load failed LQ admission at rename or IEW while a launch
was resident, so there were zero locally avoidable failures.

| Region | Retired / squashed launches | Slot-cycles | Mean / peak PIM entries | Mean residency (cycles) |
|---|---:|---:|---:|---:|
| QKV and early scores | 9 / 1 | 4,627 | 0.002415 / 1 | 462.7 |
| Remaining attention | 0 / 0 | 0 | 0 / 0 | — |
| Full decode layer | 25 / 4 | 14,764 | 0.003950 / 1 | 509.1 |

## Existing fence-fix comparisons

Each percentage in parentheses is relative to the control in the same section and memory policy. The CPU clock period is 333 ticks in all five runs. The attention-overlap binary moves scores from block 2 into block 1. Blocks 1 and 2 combined cover comparable work. The queue occupancies are approximate because the historical stats print fractions to two decimal places.

### QKV and attention combined

| Metric | MEM_FIRST control | MEM_FIRST read-back | MEM_FIRST attention | PIM_FIRST control | PIM_FIRST attention |
|---|---:|---:|---:|---:|---:|
| LQ occupancy (% of 32) | 65.9 | 66.3 (+0.7%) | 68.5 (+4.0%) | 64.3 | 68.1 (+6.0%) |
| SQ occupancy (% of 32) | 15.2 | 15.8 (+3.5%) | 15.1 (-1.2%) | 14.2 | 14.8 (+4.4%) |
| Rename LQ-full events | 1,086,569 | 964,000 (-11.3%) | 997,534 (-8.2%) | 1,070,021 | 1,028,705 (-3.9%) |
| Rename SQ-full events | 44,630 | 47,410 (+6.2%) | 47,281 (+5.9%) | 44,029 | 54,665 (+24.2%) |
| IEW LSQ-full events | 410,315 | 465,071 (+13.3%) | 517,030 (+26.0%) | 412,685 | 498,313 (+20.7%) |
| Rescheduled loads | 29 | 30 (+3.4%) | 29 (+0.0%) | 29 | 29 (+0.0%) |
| Mean load-to-use (cycles) | 43.50 | 41.92 (-3.6%) | 43.06 (-1.0%) | 43.31 | 44.48 (+2.7%) |
| Outstanding L2 demand MSHR misses (CPU data) | 0.889 | 0.828 (-6.9%) | 0.845 (-4.9%) | 0.881 | 0.868 (-1.4%) |
| Ordinary loads / 1,000 elapsed cycles | 139.75 | 146.05 (+4.5%) | 143.92 (+3.0%) | 137.49 | 140.44 (+2.2%) |
| Ordinary stores / 1,000 elapsed cycles | 31.02 | 32.42 (+4.5%) | 31.97 (+3.0%) | 30.52 | 31.19 (+2.2%) |
| Mean L2 demand miss latency (ticks) | 75,296 | 76,653 (+1.8%) | 79,110 (+5.1%) | 75,211 | 81,754 (+8.7%) |

### Block 1, LN1 and QKV, including early scores when enabled

| Metric | MEM_FIRST control | MEM_FIRST read-back | MEM_FIRST attention | PIM_FIRST control | PIM_FIRST attention |
|---|---:|---:|---:|---:|---:|
| LQ occupancy (% of 32) | 10.0 | 10.0 (+0.0%) | 60.0 (+500.0%) | 8.0 | 60.0 (+650.0%) |
| SQ occupancy (% of 32) | 22.0 | 26.0 (+18.2%) | 10.0 (-54.5%) | 20.0 | 10.0 (-50.0%) |
| Rename LQ-full events | 11,500 | 14,040 (+22.1%) | 768,892 (+6586.0%) | 10,677 | 806,942 (+7457.8%) |
| Rename SQ-full events | 38,053 | 42,785 (+12.4%) | 47,270 (+24.2%) | 39,594 | 54,658 (+38.0%) |
| IEW LSQ-full events | 27,492 | 27,586 (+0.3%) | 252,836 (+819.7%) | 27,811 | 241,415 (+768.1%) |
| Rescheduled loads | 29 | 30 (+3.4%) | 29 (+0.0%) | 29 | 29 (+0.0%) |
| Mean load-to-use (cycles) | 9.58 | 9.59 (+0.1%) | 42.59 (+344.6%) | 8.76 | 44.64 (+409.7%) |
| Outstanding L2 demand MSHR misses (CPU data) | 0.095 | 0.110 (+16.7%) | 0.817 (+764.0%) | 0.073 | 0.832 (+1037.0%) |
| Ordinary loads / 1,000 elapsed cycles | 88.76 | 97.18 (+9.5%) | 117.96 (+32.9%) | 77.97 | 113.58 (+45.7%) |
| Ordinary stores / 1,000 elapsed cycles | 46.55 | 50.97 (+9.5%) | 19.67 (-57.8%) | 40.90 | 18.94 (-53.7%) |
| Mean L2 demand miss latency (ticks) | 81,303 | 93,303 (+14.8%) | 89,869 (+10.5%) | 80,204 | 95,253 (+18.8%) |

### Block 2, remaining attention

| Metric | MEM_FIRST control | MEM_FIRST read-back | MEM_FIRST attention | PIM_FIRST control | PIM_FIRST attention |
|---|---:|---:|---:|---:|---:|
| LQ occupancy (% of 32) | 76.0 | 76.0 (+0.0%) | 97.0 (+27.6%) | 76.0 | 97.0 (+27.6%) |
| SQ occupancy (% of 32) | 14.0 | 14.0 (+0.0%) | 32.0 (+128.6%) | 13.0 | 32.0 (+146.2%) |
| Rename LQ-full events | 1,075,069 | 949,960 (-11.6%) | 228,642 (-78.7%) | 1,059,344 | 221,763 (-79.1%) |
| Rename SQ-full events | 6,577 | 4,625 (-29.7%) | 11 (-99.8%) | 4,435 | 7 (-99.8%) |
| IEW LSQ-full events | 382,823 | 437,485 (+14.3%) | 264,194 (-31.0%) | 384,874 | 256,898 (-33.3%) |
| Rescheduled loads | 0 | 0 (zero baseline) | 0 (zero baseline) | 0 | 0 (zero baseline) |
| Mean load-to-use (cycles) | 47.17 | 45.42 (-3.7%) | 43.86 (-7.0%) | 47.06 | 44.21 (-6.0%) |
| Outstanding L2 demand MSHR misses (CPU data) | 1.033 | 0.951 (-7.9%) | 0.941 (-9.0%) | 1.049 | 0.999 (-4.8%) |
| Ordinary loads / 1,000 elapsed cycles | 149.02 | 154.46 (+3.6%) | 230.95 (+55.0%) | 149.87 | 236.03 (+57.5%) |
| Ordinary stores / 1,000 elapsed cycles | 28.20 | 29.23 (+3.6%) | 73.21 (+159.6%) | 28.36 | 74.82 (+163.9%) |
| Mean L2 demand miss latency (ticks) | 75,167 | 76,258 (+1.5%) | 65,979 (-12.2%) | 75,103 | 65,420 (-12.9%) |

Rename counts failures of the per-instruction LQ/SQ credit checks. IEW counts a failed physical LSQ admission for a load, store, or atomic. Occupancy includes speculative entries. PIM launches count as loads in these mechanisms. At commit, eligible launches can also enter the load-to-use histogram, which measures first issue to the last dependent wakeup. Strict-order retries and partial store-forwarding retries can both increment the rescheduled-load counter. See [the O3 queue code](../../gem5/src/cpu/o3/lsq_unit.cc), [rename](../../gem5/src/cpu/o3/rename.cc), and [IEW](../../gem5/src/cpu/o3/iew.cc).

The MLP estimate divides L2 demand MSHR miss latency attributed to CPU data by elapsed ticks. It measures outstanding initial miss targets, averaged over the section. The ordinary throughput estimates subtract PIM launch and completion MMIO reads from committed load micro-ops, and completion writes and store-like cache-maintenance operations from committed store micro-ops. The CSV records each numerator and denominator, plus cacheable L1 data traffic as a separate measure. [Full comparisons and derivations](lsq_comparison.csv)

Over blocks 1 and 2, standalone GEMV launches 9 jobs, both dispatch variants issue 5,760 launches, and CPU-only BLAS issues zero. Their rename LQ-full counts are 1,101,901 (GEMV), 849,890 (dispatch window 32), 843,475 (dispatch window 1), and 1,249,627 (CPU-only). Their ordinary load rates are 138.80, 117.65, 34.02, and 337.86 micro-ops per 1,000 elapsed cycles, respectively. Launch granularity, host work, completion handling, and wait time differ across these implementations. They establish that a CPU-only workload can also fill this queue. They cannot isolate the cost of a launch occupying an entry.
