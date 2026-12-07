# Does sharing the O3 load queue with PIM launches block conventional loads?

A resident launch occupied one of 32 load-queue (LQ) entries for **14,764 of 3,738,011 decode-layer cycles (0.395%)**. Peak occupancy was one launch. **Zero conventional loads failed LQ admission at rename or IEW during those intervals.** The trace has zero raw denial records even before filtering out completion-handler loads. The simulator still recorded 997,534 rename LQ-full events across QKV and attention. Ordinary queue pressure was substantial elsewhere in the execution.

## Workload and reference

The reference is the post-fence-fix `gpt3_att_o3_f2` run. The instrumented run used gem5 revision `ed427c0e093e86da759ce1e3276ba27039dec89e` with the observation patch, the same `gpt3_att` bare-metal ELF, and the same PIMony library. The workload initializes its weights from power-on and runs a complete GPT-3 2.7B decode **layer**. Block 1 contains LN1, QKV and early attention scores. Block 2 contains the remaining attention. The other six blocks cover output projection, residuals, layer normalization, the two feed-forward projections, and GELU.

The machine is a single-thread RISC-V O3CPU with 32 LQ and 32 SQ entries, a 333-tick CPU clock and one cycle of IEW-to-rename feedback. PIMony uses MEM_FIRST, ASYNC and DPSA. GEMV launches allocate existing LQ entries. Ordinary stores use the separate SQ. The PIM job can outlive its launch instruction's LQ residence. Input hashes and the exact simulator command are in [provenance.txt](evidence/provenance.txt). The [source patch](evidence/pim-lq-f2.patch) is the delta applied to the historical gem5 revision.

## Instrumentation and counter definitions

| Observation | Measurement |
|---|---|
| Physical PIM residence | With `PimLQ` enabled from tick zero, `LSQUnit::insertLoad` increments a per-thread resident count and emits `enter` with the dynamic sequence number. The decoder mnemonics `pim_gemv` and `pim_dispatch`, with op class `MemReadOp`, identify launches in this revision. Retirement removes the LQ head and emits `retire`. Squash emits `squash` for each discarded resident launch and decrements the same count, including launches that never issued or obtained a token. |
| Occupancy and residency | One slot-cycle is one launch occupying one entry for one elapsed CPU clock period. The reducer intersects each insertion-to-removal interval with each stats interval, sums slot-cycles, and divides by elapsed cycles for average entries. The maximum is the largest simultaneous resident count. Each individual residency is `(remove_tick − insert_tick) / 333`. Latency samples and removal counts belong to the section of removal. Quiescent cycles are included in elapsed time. |
| Conventional loads | An admission candidate is a live demand-load micro-op, excluding launches, atomics and instruction/data prefetches. The reducer excludes the two completion MMIO load PCs in this ELF's `trap_handler` (`0x800002a0` and `0x800002b4`). A wrong-path load can make a genuine admission attempt before its squash. The reducer reports those attempts and separately counts victims subsequently observed at LQ retirement. |
| Rename admission | The hook sits inside the failed per-load `calcFreeLQEntries(tid) <= 0` branch after the ROB/IQ checks. Rename credits equal the last advertised free entries minus loads in progress awaiting dispatch acknowledgement. Each record contains effective credits, physical free entries, sequence number, PC, and register/serialization information. The earlier joint LQ/SQ-full guard emits `both_full` and, when there is an eligible front load, `rename_both`. A propagated IEW block generates no additional denial. |
| IEW admission | In `IEW::dispatchInsts`, the hook runs when the actual LSQ-full test rejects a live demand load after the IQ check and a PIM launch is resident. It records the victim and physical free slots. Store/SQ-full rejections are excluded. Both stages observe existing decisions. The instrumentation adds no reservation, queue entry, retry or timing event. |
| Locally avoidable failure | At IEW, add the current resident PIM count back to the physical free count. At rename, add back only resident launches included in the most recent advertised occupancy. The reducer reconstructs their IDs from the `publish` and lifecycle records, using this configuration's stage order and one-cycle feedback. A failure clears if the resulting count is positive. Published launches that have since departed and launches that have yet to enter the LQ are excluded. Physical fullness and exhausted credits are reported separately. |
| Double-counting | Stage observations are retained for audit. Combined attempts count distinct `(tick, dynamic sequence number)` pairs. Distinct cycles and distinct victim sequence numbers are also reported. A load retried on two cycles contributes two attempts and one victim. The `both_full` marker describes a guard evaluation and adds no attempt on its own. |

In the summary CSV, `blocked_*` includes qualifying denials at either stage, `physical_full_*` requires zero physical slots, and `lq_test_clears_*` requires a positive adjusted free count. `otherwise_ready_*` additionally checks the recorded register/serialization conditions. All four sets are empty here. The underlying collection points are in [lsq_unit.cc](../../gem5/src/cpu/o3/lsq_unit.cc), [rename.cc](../../gem5/src/cpu/o3/rename.cc), [iew.cc](../../gem5/src/cpu/o3/iew.cc) and [dyn_inst.hh](../../gem5/src/cpu/o3/dyn_inst.hh). The offline calculations are in [pim_lq.py](pim_lq.py).

## Results

| Region | Elapsed cycles | Retired / squashed launches | Slot-cycles | Mean / peak PIM entries | Mean residency, cycles | Denials at rename / IEW | Locally avoidable |
|---|---:|---:|---:|---:|---:|---:|---:|
| QKV and early scores | 1,915,555 | 9 / 1 | 4,627 | 0.002415 / 1 | 462.7 | 0 / 0 | 0 |
| Remaining attention | 571,289 | 0 / 0 | 0 | 0 / 0 | — | 0 / 0 | 0 |
| QKV and attention combined | 2,486,844 | 9 / 1 | 4,627 | 0.001861 / 1 | 462.7 | 0 / 0 | 0 |
| Full decode layer | 3,738,011 | 25 / 4 | 14,764 | 0.003950 / 1 | 509.1 | 0 / 0 | 0 |
| Full process including initialization | 532,086,699 | 25 / 4 | 14,764 | 0.00002775 / 1 | 509.1 | 0 / 0 | 0 |

Retired launches used 14,737 slot-cycles (589.48 cycles on average). Squashed launches used 27 (6.75 on average). Individual lifetimes ranged from 1 to 2,292 cycles. Across the layer, launches occupied **0.0123% of all 32-slot capacity**. The numerator is the same in both percentages above. The total-capacity denominator is 32 times the layer duration.

The complete [event log](evidence/instrumented/pim-lq.trace) contains 29 insertions, 859 occupancy publications, 25 retirements, four squashes, and zero `rename`, `rename_both`, `both_full` or `iew` events. A reviewer can count the third whitespace-separated field directly. The per-region and per-launch measurements are in [pim-lq-summary.csv](pim-lq-summary.csv) and [pim-lq-residencies.csv](pim-lq-residencies.csv).

The original and instrumented layers both retired **1,972,447 instructions and 2,485,191 micro-ops** over **3,738,011 elapsed cycles** (2,878,141 active). Both exited normally at tick **177,184,870,767**. The configurations are byte-identical. Every non-host statistic matched in each of the ten dumps. Dumps 1–8 are the layer. The five excluded host fields measure wall time, execution rates and host memory. [Per-dump verification](verification.log) · [Original stats](evidence/original/stats.txt) · [Instrumented stats](evidence/instrumented/stats.txt) · [Original config](evidence/original/config.ini) · [Instrumented config](evidence/instrumented/config.ini)

## Interpretation and limitations

A resident launch leaves at most 31 slots for other loads. On this run no conventional load reached a failing LQ gate during that loss of capacity. This establishes zero **directly observed admission failures attributable to physical launch residence** under the specified definition. The experiment keeps the actual instruction stream and timing. It does not measure hypothetical speedup from a dedicated queue, stalls before physical insertion, indirect effects on later arrivals, or the end-to-end delay of an individual read or write. The positive-control test exercises the reducer on synthetic nonzero denials. This measured workload supplies no positive-denial example for the C++ hooks.

Across QKV and attention, the saved no-overlap and attention-overlap runs had mean L2 demand miss latencies of 75,296 and 79,110 ticks under MEM_FIRST (+5.1%), and 75,211 and 81,754 under PIM_FIRST (+8.7%). L2 measures requests that reached the cache. LQ admission is upstream. This experiment supplies no evidence that losing a resident launch slot caused either latency increase. The policy comparison is sensitive to downstream scheduling, but these counters cannot apportion latency between the memory controller and DRAM. Only the MEM_FIRST attention-overlap run has launch-residence instrumentation. Higher-rate dispatch runs and CPU-only BLAS change the instruction mix, work and completion behavior. Their aggregate counters cannot establish a resident-launch effect.

## Verify the published evidence offline

From a clone containing the historical commit, run the following command. It needs Python 3, Bash, Git, GNU patch and tar. It finishes without building or invoking gem5.

```sh
experiments/6.7_lsq_contention/run.sh verify
```

The script reapplies the archived patch to the historical O3 sources in a temporary directory, compares each instrumented file with the published source, runs a [synthetic positive control](test_pim_lq.py), and regenerates both launch CSVs and the verification log. It also reproduces [lsq_comparison.csv](lsq_comparison.csv) byte-for-byte, using the original reference plus the untouched stats and configs for eleven additional runs in [comparison-inputs.tar.gz](evidence/comparison-inputs.tar.gz). The comparison spans 12 runs and 2,240 metric rows. Each row gives the source counter or formula, comparator, units and percentage change. The two comparison scripts are [lsq_pimony_stats.py](lsq_pimony_stats.py) and [lsq_pimony_table.py](lsq_pimony_table.py).

## Reproduce the full simulator run

Use the repository's [build environment](../../README.md) with the Git history, submodule access, Conan 1.x, CMake and SCons. Choose a new writable directory visible inside that environment. For example, from the repository root inside the container:

```sh
experiments/6.7_lsq_contention/run.sh replay /tmp/gpt3-lsq-replay
```

Replay checks out the pinned fence-fix revision in a new worktree, applies the measured patch, initializes the pinned PIMony dependencies, builds the memory library and gem5, then runs the full workload from power-on with `--debug-flags=PimLQ`. The measured run reused the library identified in the provenance file. If that library is available, set `PIMONY_LIBRARY` to its absolute path to reuse it with a hash check. A source rebuild can produce a different library hash. Both paths verify configuration, execution, the event reduction and CSVs against the archived evidence. Outputs are under the replay worktree's `gem5/m5out/gpt3_att_o3_f2_lq/`. The standalone sources, archived data and offline verification are sufficient to audit the reported numbers.
