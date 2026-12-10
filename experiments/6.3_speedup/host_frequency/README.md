# GPT-3 decode matmul speedup by host frequency

OpenBLAS and `pim.gemv` each execute one GPT-3 2.7B decode layer on the default
O3CPU with four SIMD units and VLEN 256. The sweep changes the existing
`system.clk_domain.clock`. Both L1 caches, L2, the L2 bus and the memory bus
share this clock with the CPU. The 1, 2 and nominal 3 GHz periods recorded by
gem5 are 1,000, 500 and 333 ticks at one picosecond per tick.

The 3 GHz controls are the saved `gpt3_blas_scrub_o3` and `gpt3_scr64_o3` runs in
`gem5/m5out/csr_reglat/lat0/`. They include the same zero register-response
latency parameter as the current simulator. Their section times and CPU cycle
counts reproduce the thesis runs. The parser compares every effective
`config.ini` parameter against the matching 3 GHz control, allowing only the
shared clock period to differ.

## Results on the thesis simulator

| Shared host clock | OpenBLAS (µs) | `pim.gemv` (µs) | Speedup | PIM CPU awake (µs) | PIM CPU asleep (µs) |
|---:|---:|---:|---:|---:|---:|
| 1 GHz | 17,219.86 | 911.16 | 18.90× | 593.28 | 317.88 |
| 2 GHz | 10,553.69 | 623.24 | 16.93× | 303.14 | 320.09 |
| 3 GHz | 8,406.17 | 527.48 | 15.94× | 207.81 | 319.67 |

From 3 to 1 GHz, OpenBLAS time increased by 105% and PIM time increased by
73%, raising the measured speedup by 18.6%. At every frequency the host
slept for about 320 µs. Almost all the extra PIM-run time was spent awake.
Each backend retired identical instruction and micro-op counts in each timed
section across all three frequencies. Each PIM run recorded 9, 3, 3 and 10
waits in those sections.

The original O3/OpenBLAS run produces a different output checksum at each
clock. This limits the result to timing on this simulator version. The
[totals and checksums](summary.csv) and [per-section timings](sections.csv)
retain full precision.

## Timing

Sum the elapsed simulation ticks in stats blocks 1, 3, 5 and 7 (first layer
normalization plus QKV, output projection, W1 and W2). Divide by the recorded
`simFreq` and multiply by a million for microseconds. Speedup is total OpenBLAS time divided by total PIM
time. On the PIM run, multiply `system.cpu.numCycles` by that run's host period
to obtain awake ticks. The remaining elapsed ticks are sleeping time. The parser
cross-checks this remainder against `system.cpu.quiesceCycles` for every section.

The summary also records the OpenBLAS output checksum. This version of gem5's
O3CPU can compute an incorrect partial sum in the unordered RVV reduction
used by the OpenBLAS GEMV kernel. Identical matmul instruction counts can
therefore yield different numeric outputs as host timing changes. The sweep
measures the original thesis simulator. The in-order and corrected O3 builds
give a layer checksum of 1,872,047.599792. The separate corrected 3 GHz control
gives 15.61×. The [GEMV diagnostics](../../../gem5/configs/scratch/progs/gpt3/w1_compare/RESULTS.md)
and the local `gem5-defects/README.md` investigation describe the issue.

The original thesis analysis used 333 ticks per CPU cycle. The shared
`matmul()` helper now reads the period from each run. Historical scripts that
import `PERIOD` directly and the standalone PIMony figure's conversion to
3 GHz CPU-equivalent cycles still use the published reference clock.

## Memory and sequencer clock

The unchanged [LPDDR5X configuration](../../../gem5/ext/dramsim3/PIMony/PIMSim/configs/LPDDR5X_12Gb_x16_8533_pimony.ini)
sets `tCK = 0.9376465 ns` (about 1.067 GHz). PIMony reads this value in
`MemorySystem`, and the [gem5 wrapper](../../../gem5/src/mem/pimony_wrapper.cc)
uses `GetTCK()` as its period. At startup the first event is scheduled on a
clock edge. Each [subsequent event](../../../gem5/src/mem/pimony.cc) adds the
wrapper period to the current tick. Gem5 represents this interval as 937 whole
picoseconds. Inside [MemorySystem::ClockTick](../../../gem5/ext/dramsim3/PIMony/src/memory_system.cc),
`IssuePendingGemv()` runs once and `dram->cycle()` advances once. Changing the
host clock can shift when jobs arrive and when the CPU wakes. The sequencer's
issue opportunity remains once per DRAM tick. The
[PIM controller](../../../gem5/ext/dramsim3/PIMony/PIMSim/src/pim_controller.cc)
also computes MAC completion from its DRAM cycle counter, `tCCD_L = 4`,
the MAC count and the six-stage MAC pipeline.

Separate 10 ns startup traces of the PIM configuration at all three host
frequencies recorded eleven memory-controller tick events at the same times,
from 0 to 9,370 ps in steps of 937 ps. The event logs are under
`gem5/m5out/host_frequency/clock_check/{1,2,3}GHz/events.log`.

## Reproduce

From the repository root, with the archived 3 GHz controls in `gem5/m5out`:

```sh
bash experiments/6.3_speedup/host_frequency/run.sh m5out
python3 experiments/6.3_speedup/host_frequency/parse.py m5out
```

The launcher skips existing output directories. A different output root runs
the four lower-frequency simulations afresh. The parser writes the totals to
`summary.csv` and the four projection measurements to `sections.csv`.
Each run has its own gem5 `stats.txt`. The PIMony library also refreshes
`gem5/dramsim3.json` and `gem5/dramsim3.txt` in the shared working directory.
The four measured 1 and 2 GHz runs retain their complete transaction traces
in `transactions.log.gz` alongside the compact `run.log` and stats.
