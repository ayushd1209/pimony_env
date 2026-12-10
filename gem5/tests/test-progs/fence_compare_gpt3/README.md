# pim.fence vs. standard Zicbom on the complete GPT-3 layer

Extends `../fence_compare` (thesis Table 6.4: cleaning 1, 16 or 64 lines in isolation) to the
whole GPT-3 2.7B decode layer that thesis §6.3 and §6.5 measure (`gpt3_scr64`), on O3CPU and
MinorCPU. Previous results are untouched: everything of this experiment is in this folder.
Numbers come from `results/gpt3_20261202` (main set) and `results/gpt3_pad_20261202`
(layout-matched set). All tables, including per-section instruction counts, are in
`results/gpt3_20261202/analysis/tables.md`.

## Result

**O3CPU: batched Zicbom is clearly the fastest.** All cache maintenance sits in the four matmul
sections (1, 3, 5, 7). There, Zicbom with one fence per buffer (v2) needs 15.6% fewer cycles
than pim.fence, and 8.3% fewer over the whole layer. With the code layout matched, the figures
are 17.2% and 7.7%. That removes about 90% of the cache-maintenance cost: 28k cycles above the
no-maintenance control instead of 275k. Zicbom with a fence after every line (v1) is the slowest.
In the matmul sections it takes 2.7% more cycles than pim.fence (1.0% layout-matched).

**MinorCPU: pim.fence and batched Zicbom tie.** In the matmul sections, v2 is 0.04% faster than
pim.fence. With the code layout matched, the two take exactly the same number of cycles over the
whole layer. v1 is 6.3% slower in the matmul sections (5.7% layout-matched).

**Does pim.fence win anywhere?** Against a fence per line, yes: in every matmul section, on both
CPUs. Against batched Zicbom, only at the end of each buffer on O3. There, pim.fence's own
barrier releases the next access 3 cycles earlier than a separate `fence` does:

- 8 instead of 11 cycles from the descriptor clean's answer to the launch;
- 3 instead of 6 cycles from the last invalidate's answer to the first result load.

Over the 35 buffer ends of a layer that saves about 100 cycles, while batching saves about
247,000 cycles in the matmul sections. On Minor, pim.fence wins nowhere. The main set does show
small per-section differences:

| | LN1+QKV | Wo | W1 | W2 |
|---|---:|---:|---:|---:|
| v2 vs pim.fence | +0.4% | +0.6% | −0.2% | −0.4% |

These are code layout. With identical addresses, v0 and v2 take the same number of cycles in
every section except LN1+QKV (v2 +62 cycles) and attention (v2 −62).

### Why

What decides the result is whether the core lets one pim.fence start before the previous one is
answered.

| | O3CPU | MinorCPU |
|---|---|---|
| **v0** pim.fence | A barrier store: every younger memory access, including the next pim.fence, waits for its cache response. **1 line in flight**, 59 cycles per line (a 52 to 54-cycle round trip to the point of coherence, plus issue). | Minor remembers only its newest barrier and holds the accesses younger than that one. Each pim.fence *is* the newest barrier, so it does not wait for the previous one. **2 in flight** (`executeMaxAccessesInMemory`), 28 cycles per line. |
| **v1** cbo + fence per line | As v0, and the fence must first reach the head of the ROB with no store left to write back before it releases the next cbo. **1 in flight**, 62 cycles per line. | The next cbo is younger than the fence. It waits until the fence leaves the store buffer, i.e. until the previous cbo is answered. **1 in flight**, 54 cycles per line. |
| **v2** cbo, fence per buffer | cbo is a plain store, and the store queue hands the cbo's to the L1D back to back. **16 in flight**, the L1D MSHR count: all 16 MSHRs are busy for 16.7k cycles. Each clean takes longer (92 instead of 54 cycles) but they overlap: 5.9 cycles per input line, 3.5 per result line. | Plain stores. **2 in flight**, 28 cycles per line, the same as pim.fence. |

O3 gives pim.fence the ordering its barrier flags ask for, so the lines go one at a time. Minor's
single barrier register does not order one pim.fence against the next. On Minor, pim.fence is
therefore batched for free, and batched Zicbom has nothing left to gain.

## Measurements

Cycles = simTicks / 333 (1 tick = 1 ps, 333 ps clock), over the thesis' stats sections. The controls are the thesis
programs, unchanged: `nf` has no cache maintenance, and `nfd` keeps only the descriptor cleans,
which Minor needs.

### Cycles per section

O3CPU:

| section | v0 pim.fence | v1 cbo+fence/line | v2 cbo, fence/buffer | v1 vs v0 | v2 vs v0 | control nf | control nfd |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 LN1+QKV | 372,847 | 388,324 | 327,255 | +4.15% | −12.23% | 316,824 | 320,119 |
| 2 attention | 1,895,018 | 1,850,507 | 1,848,448 | −2.35% | −2.46% | 1,850,398 | 1,887,526 |
| 3 Wo | 154,229 | 165,167 | 131,710 | +7.09% | −14.60% | 127,343 | 125,707 |
| 4 res1+LN2 | 7,658 | 10,005 | 7,719 | +30.65% | +0.80% | 8,472 | 10,108 |
| 5 W1 | 488,177 | 491,911 | 424,690 | +0.76% | −13.00% | 416,738 | 418,808 |
| 6 GELU | 30,732 | 30,624 | 32,727 | −0.35% | +6.49% | 33,215 | 33,242 |
| 7 W2 | 568,784 | 581,269 | 453,439 | +2.20% | −20.28% | 448,003 | 449,121 |
| 8 res2 | 1,989 | 1,887 | 2,123 | −5.13% | +6.74% | 2,843 | 3,062 |
| **layer** | **3,519,434** | **3,519,694** | **3,228,111** | +0.01% | −8.28% | 3,203,836 | 3,247,693 |
| matmul 1+3+5+7 | 1,584,037 | 1,626,671 | 1,337,094 | +2.69% | −15.59% | 1,308,908 | 1,313,755 |
| no CMO 2+4+6+8 | 1,935,397 | 1,893,023 | 1,891,017 | −2.19% | −2.29% | 1,894,928 | 1,933,938 |

MinorCPU:

| section | v0 pim.fence | v1 cbo+fence/line | v2 cbo, fence/buffer | v1 vs v0 | v2 vs v0 | control nfd |
|---|---:|---:|---:|---:|---:|---:|
| 1 LN1+QKV | 542,850 | 573,477 | 545,070 | +5.64% | +0.41% | 524,058 |
| 2 attention | 2,917,500 | 2,910,321 | 2,915,281 | −0.25% | −0.08% | 2,917,551 |
| 3 Wo | 230,976 | 247,915 | 232,332 | +7.33% | +0.59% | 220,313 |
| 4 res1+LN2 | 23,868 | 25,165 | 23,707 | +5.43% | −0.67% | 25,787 |
| 5 W1 | 683,626 | 726,097 | 682,430 | +6.21% | −0.17% | 649,760 |
| 6 GELU | 291,652 | 291,296 | 291,837 | −0.12% | +0.06% | 291,446 |
| 7 W2 | 828,151 | 881,675 | 824,798 | +6.46% | −0.40% | 768,078 |
| 8 res2 | 7,277 | 6,151 | 6,833 | −15.47% | −6.10% | 7,144 |
| **layer** | **5,525,900** | **5,662,097** | **5,522,288** | +2.46% | −0.07% | 5,404,137 |
| matmul 1+3+5+7 | 2,285,603 | 2,429,164 | 2,284,630 | +6.28% | −0.04% | 2,162,209 |
| no CMO 2+4+6+8 | 3,240,297 | 3,232,933 | 3,237,658 | −0.23% | −0.08% | 3,241,928 |

v0 and the controls reproduce the thesis runs (`m5out/gpt3_scr64*`) cycle for cycle in every
section.

Sections 2, 4, 6 and 8 contain no cache maintenance, yet on O3 attention alone moves by 47k
cycles (2.5%). That movement is code layout, not fencing (see *Limitations*). The layout-matched
set gives every variant the same code addresses and the same ROI start tick:

| | O3 v0 | O3 v1 | O3 v2 | Minor v0 | Minor v1 | Minor v2 |
|---|---:|---:|---:|---:|---:|---:|
| layer | 3,464,207 | 3,502,990 (+1.12%) | 3,196,880 (−7.72%) | 5,521,349 | 5,660,275 (+2.52%) | 5,521,349 (±0) |
| matmul 1+3+5+7 | 1,583,996 | 1,599,524 (+0.98%) | 1,311,224 (−17.22%) | 2,285,910 | 2,415,109 (+5.65%) | 2,285,972 (+62 cycles) |
| no CMO 2+4+6+8 | 1,880,211 | 1,903,466 (+1.24%) | 1,885,656 (+0.29%) | 3,235,439 | 3,245,166 (+0.30%) | 3,235,377 (−62 cycles) |

### Cache-maintenance overhead

Variant minus control, over the matmul sections (cycles). The v0 column is the thesis' fence cost
(`experiments/6.5_fence`), reproduced exactly.

| | v0 pim.fence | v1 cbo+fence/line | v2 cbo, fence/buffer |
|---|---:|---:|---:|
| O3, vs nf | 275,129 | 317,763 | 28,186 |
| O3, vs nfd | 270,282 | 312,916 | 23,339 |
| Minor, vs nfd | 123,394 | 266,955 | 122,421 |

### Retired instructions (whole layer)

| | v0 | v1 | v2 |
|---|---:|---:|---:|
| O3 | 1,977,037 | 1,982,027 | 1,977,069 |
| Minor | 1,977,026 | 1,982,011 | 1,977,061 |

v1 adds one fence per line (4,985 per layer) and v2 one per buffer (35). On Minor the
differences are exactly that. On O3 two timing effects move the count by a few instructions
either way:

- `pim.wait` commits 56 to 62 times for the 25 jobs, against 50 every time on Minor;
- the attention section can retire up to 8 instructions more or fewer (see *Limitations*).

### Maximum outstanding cache-maintenance requests

Measured at the L1D from the trace. The value is the same in every matmul section.

| | v0 | v1 | v2 |
|---|---:|---:|---:|
| O3 | 1 | 1 | 16 |
| Minor | 2 | 1 | 2 |

### Where the time goes

Cycles, from the trace. "Answered" is the cache's response to the clean or invalidate request.

| | O3 v0 | O3 v1 | O3 v2 | Minor v0 | Minor v1 | Minor v2 |
|---|---:|---:|---:|---:|---:|---:|
| input-vector clean, per line (4 flushes, 2,240 lines) | 59.5 | 62.5 | 5.9 | 28.1 | 54.7 | 28.2 |
| result invalidate, per line (6 buffers, 2,720 lines) | 59.0 | 62.0 | 3.5 | 27.6 | 54.0 | 27.5 |
| descriptor clean answered to `pim.gemv` at the L1D, every launch | 8 | 11 | 11 | 2 | 2 | 2 |
| last vector clean answered to descriptor store | 7 | 10 | 10 | 3 to 5 | 3 to 5 | 3 to 5 |
| last invalidate answered to first result load | 3 | 6 | 6 | −121 to −113 | −92 to −89 | 2 |
| PIM jobs, sum of 25 | 961,045 | 967,207 | 959,501 | 955,252 | 967,340 | 957,322 |

- **Negative values:** the first result load left before the last invalidate of its buffer was
  answered. This is the Minor defect described under *Ordering and visibility*.
- **PIM jobs:** every variant does the same PIM work. Their ±1% spread is DRAM timing (refresh
  and bank state), and it follows the code layout: with identical addresses, Minor v0 and v2
  match to the cycle.

## The three variants

The layer does cache maintenance on three kinds of buffer. Per layer:

- 4 input-vector flushes: 320, 320, 320 and 1,280 lines;
- 25 one-line descriptors, one per `pim.gemv`;
- 6 result slabs: 240, 240, 240, 240, 960 and 800 lines.

That is 2,265 cleans and 2,720 invalidates.

| | per cache line | at the end of each buffer | static words | per layer: CMOs / fences |
|---|---|---|---|---:|
| **v0** `pim.fence` (thesis) | `pim.fence.cl` / `pim.fence.inv` | nothing | 39 CMO, 0 fence | 4,985 / 0 |
| **v1** Zicbom, per line | `cbo.clean` / `cbo.inval`, then `fence iorw,iorw` | nothing | 39 CMO, 39 fence | 4,985 / 4,985 |
| **v2** Zicbom, batched | `cbo.clean` / `cbo.inval` | `fence iorw,iorw` | 39 CMO, 35 fence | 4,985 / 35 |

The v2 fences come in three places, one per buffer, so that each buffer is complete at the
point of coherence before anything later uses it:

- after the input-vector flush loop;
- after the descriptor clean, just before `pim.gemv`;
- after the result-invalidate loop.

In gem5 the cache packets are the same in all three variants:

- `pim.fence.cl` and `cbo.clean` both send `CleanSharedReq` with `CLEAN|DST_POC`;
- `pim.fence.inv` and `cbo.inval` both send `InvalidateReq` with `INVALIDATE|DST_POC`
  (`src/arch/riscv/isa/decoder.isa`, CBMOp).

The only difference is that the `pim.fence` instructions also carry
`IsReadBarrier|IsWriteBarrier`. Their ordering therefore comes with every line instead of from a
separate `fence`.

## What is identical

- **Workload.** `gpt3_cmo.c` is `configs/scratch/progs/gpt3/gpt3_scrub64.c` plus one switch,
  `-DCMO_VARIANT=0|1|2` (diff in every run's `source/gpt3_cmo_vs_gpt3_scrub64.patch`). It uses the
  same build recipe as `gpt3_scr64` (lab notes, 2026-10-28).
  - v0 builds to the same loaded image as the thesis program `gpt3_scr64`. The controls build to
    the same images as `gpt3_scr64_nf` and `gpt3_scr64_nfd`.
  - PIM instructions, matrix sizes, scrub and stats markers are unchanged.
- **Data.** Every data symbol is at the same address in all builds (nm).
- **Code.**
  - Up to the first cache-maintenance instruction after `m5_reset_stats`, all variants run the
    same instruction sequence at the same addresses. About 10 instructions differ, only in the
    offset to the 120-byte `.rodata`, which moves with `.text`.
  - After that point, v1 grows by 156 bytes and v2 by 140, so the later code, `.rodata` and the
    attention kernels `sgemv_n/t` move.
  - Before the ROI, only the `.rodata` position differs. On O3 that alone shifts the ROI start,
    by 10.5M ticks for v1 and 24.6M for v2. On Minor the ROI starts at the same tick in all
    builds.
  - The layout-matched set removes both differences. It pads every variant to 2 words per line and
    1 per buffer with `nop`; the only differing words are CMO, fence and nop.
- **Machine.** `configs/pimony/fs_bert.py` with `o3` or `minor`, unchanged.
  - Within a CPU, the CPU, cache, bus and memory settings hash the same in every run.
  - Against the thesis runs, `config.ini` differs only in `bootloader` and in `pim_reg_latency`, a
    parameter added on 2026-11-04 and set to 0.
- **Simulator.** One pinned copy of `build/RISCV/gem5.opt` and `libdramsim3.so` per result folder
  (`sim/`, sha256 in `sim/*sha256.txt`). A rebuild elsewhere therefore cannot split a run set. No
  simulator source was changed. Tracing does not change timing: traced and untraced v0 give
  identical stats on both CPUs.

## Ordering and visibility

The program needs two guarantees:

1. Before a `pim.gemv` reaches the PIM, the descriptor and every input line written since the
   last launch must be clean to the point of coherence. The PIM reads DRAM.
2. After the job, no result line may be read from a stale cached copy.

The table shows how each variant provides this in the simulator. The code was read at HEAD; it is
unchanged since the binaries were built.

| | O3CPU | MinorCPU |
|---|---|---|
| v0 `pim.fence` | A store that enters both barrier sets of the memory-dependence unit. Every younger load, store or launch, including the next `pim.fence`, waits for its cache response (`lsq_unit.cc` `completeStore`, ed427c0). | A store that is also a full barrier. Younger memory references are held at commit until it is complete at the head of the store buffer, i.e. after all older entries. The next `pim.fence` is itself the newest barrier, so it may go while the previous one is in flight. |
| v1, v2 `cbo.*` | A plain store: no dependencies, written back in order after commit, up to the 16 L1D MSHRs in flight. | A plain store through the store buffer. |
| v1, v2 `fence` | Dispatched like a non-speculative instruction. At the head of the ROB it waits until `hasStoresToWB()` is false (`commit.cc` `commitHead`). That count drops only in `completeStore`, on the cache response, so the fence waits for every older CMO to finish. Younger accesses wait for the fence. | Needs a store-buffer slot to commit and becomes a barrier entry there. Younger memory references wait until it reaches the head, i.e. until every older CMO has its response. |
| launch | `pim.gemv` is a strictly ordered load: it too waits at the ROB head for `hasStoresToWB()` to be false. | `pim.gemv` is never issued early (`IsPimLaunch`). |

In the code, all three variants therefore order "every clean answered before the launch" and
"every invalidate answered before the first result load". What differs is how much gets ordered.
v0 and v1 order every line against everything after it. v2 orders only at the buffer boundary,
so the lines of one buffer may complete in any order, which this program does not depend on.

The traces check every launch (25) and every result window (6) in the ROI:

| check | O3 v0 | O3 v1 | O3 v2 | Minor v0 | Minor v1 | Minor v2 |
|---|---|---|---|---|---|---|
| cleans since the previous launch == program | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| no CMO outstanding when the launch reaches the L1D | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| every input WriteClean accepted by memory before PIMony sees the launch | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| every input WriteClean written to DRAM before the descriptor fetch completes | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| fetched descriptor == expected addresses | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| invalidates per result window == program | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| no result line read before its own invalidate is answered | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| no result-line prefetch before its invalidate is answered | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| first result load waits for the window's last invalidate answer | 6/6 | 6/6 | 6/6 | **0/6** | **0/6** | 6/6 |

**One guarantee is not enforced on Minor for v0 and v1.** The cause is a known defect: discarding
a wrong-path barrier clears Minor's only barrier register (`lastMemBarrier`) even while an older
live barrier is in flight (`../fence_compare/e2e/results/repro_20261108/INVESTIGATION.md`).

- **What happens.** In v0 and v1 every loop iteration holds a barrier, so each result-loop exit
  fetches one down the wrong path. All 6 result windows lose the register this way. The first
  result load then leaves 89 to 121 cycles before the last invalidates are answered.
- **Why no stale data was read.** The loads go in address order and the invalidates finish
  first, so no line was read before its own invalidate was answered.
- **The effect.** Nothing in the model holds those loads, yet the early start buys no
  measurable time. The early load takes one of Minor's two memory slots, so the buffer's last
  invalidates go one at a time behind it instead of two at a time. With identical addresses, v0
  and v2 take the same number of cycles in Wo, W1 and W2.
- **v2 is not affected.** Its loop bodies hold no barrier, so the tracker is lost 0 times.
- **The thesis runs show it too.** The thesis' Minor pim.fence run (`gpt3_scr64_minor`) is
  identical to v0, so it includes the same effect.

## Limitations affecting fairness

1. **Code layout and start state (main set).**
   - On O3, code layout alone moves attention, a section without cache maintenance, by 47k
     cycles (1.85M against 1.90M). That is more than the whole v1-to-v0 difference in the matmul
     sections (43k).
   - The layout-matched set removes this, but it executes one extra `nop` per line in every
     variant.
   - Even with identical addresses, O3 sections without cache maintenance differ by up to 24k
     cycles (attention, 1.3%). The cause is start state: caches, predictors and DRAM refresh
     phase.
   - Compare cache-maintenance cost over the matmul sections, and treat about ±1% on a single O3
     section as noise. Minor is far less sensitive.
2. **One deterministic run per variant.** gem5 has no run-to-run noise, so the main and
   layout-matched sets are the only repetition. DRAM timing moves the 25 PIM jobs by ±1%. A
   descriptor read can stall in DRAM with no other request outstanding, most likely on a
   refresh. That costs the launch 1,000 to 1,300 cycles more (O3 v2, launches 0 and 15), so
   per-launch figures use medians.
3. **Controls.**
   - `nf` and `nfd` are not correct programs: the PIM reads stale data. They also have their own
     code layout.
   - There is no Minor `nf`: without descriptor cleans the PIM reads a stale descriptor and aborts.
     The Minor overhead therefore excludes the 25 descriptor cleans.
4. **The Minor barrier defect** (above). It leaves one ordering guarantee unenforced in v0 and
   v1, but it does not measurably change their timing. It touches neither the launches nor any
   data read in this run.
5. **FENCE in the model.**
   - gem5 executes every FENCE as a full barrier (`decoder.isa`: `IsReadBarrier, IsWriteBarrier`;
     the pred and succ bits are ignored). A narrower fence cannot be cheaper here.
   - On O3 a fence costs 3 cycles more than pim.fence's own barrier at each ordering point. On
     real hardware that number belongs to the core.
6. **v2 fences slightly more than it must.**
   - On O3, `pim.gemv` is strictly ordered and already waits for every older store, including the
     cbo's. The descriptor-boundary fence is therefore redundant in this model. It is kept because
     the ISA does not promise that ordering.
   - The fence after each input-vector flush is also covered by the descriptor fence.
   - That makes 29 of the 35 v2 fences optional in this program. Dropping them could only make v2
     faster; this was not measured.
7. **One machine configuration.** The batching gain is set by queue sizes that were not varied:
   the L1D's 16 MSHRs on O3, and `executeMaxAccessesInMemory` = 2 on Minor.
8. **Values are placeholders.**
   - PIMony computes no results, so visibility is checked from the order of events in the trace,
     not from data.
   - On O3 the host's vector reduction `vfredusum` returns timing-dependent values: some
     micro-ops give NaN for finite inputs (`results/gpt3_20261202/analysis/o3_vfredusum_timing_dependent.txt`).
     The attention scores, and with them the softmax's data-dependent branch, then differ by up
     to 8 instructions between variants.
   - This is not a cache-maintenance effect. On Minor, attention retires the same instructions in
     every variant.
9. **Attention runs on the host** (`PIM_ATT_HEADS=0`, as in `gpt3_scr64`). Section 2 has no cache
   maintenance in any variant. The PIM attention path is excluded because it would need its own
   buffer fences (the build stops with `#error`).

## Reproduce

From this folder (`gem5/tests/test-progs/fence_compare_gpt3`), with `gem5-container` running:

```bash
./build.sh results/NAME                       # 5 binaries + identity/layout checks
DBG_START_O3=175191064568 DBG_START_MINOR=722780162000 ./run.sh results/NAME \
  o3_v0:o3:v0:1 o3_v1:o3:v1:1 o3_v2:o3:v2:1 minor_v0:minor:v0:1 minor_v1:minor:v1:1 minor_v2:minor:v2:1 \
  o3_nf:o3:nf:0 o3_nfd:o3:nfd:0 minor_nfd:minor:nfd:0 o3_v0_untraced:o3:v0:0 minor_v0_untraced:minor:v0:0
PAD=1 ./build.sh results/NAME_pad && ./run.sh results/NAME_pad \
  o3_v0:o3:v0:0 o3_v1:o3:v1:0 o3_v2:o3:v2:0 minor_v0:minor:v0:0 minor_v1:minor:v1:0 minor_v2:minor:v2:0
python3 analyze.py results/NAME && python3 analyze.py results/NAME_pad --no-trace
python3 report.py results/NAME results/NAME_pad > results/NAME/analysis/tables.md
```

`NAME:CPU:VARIANT:TRACE`.

- `TRACE=1` writes a gzipped trace (`Exec,Cache,PseudoInst,DRAMsim3`, plus `MinorMem` on Minor),
  starting 1e9 ticks before the thesis runs' ROI start.
- With all 17 runs sharing 14 cores, the O3 runs took 4.5 hours and the Minor runs 6, at about
  0.45 GB of memory each.
- `run.sh` never overwrites a case folder, and the analysis of all traces takes about 2 minutes.
