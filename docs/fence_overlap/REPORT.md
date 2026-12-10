# Why back-to-back `pim.fence.cl` overlap on MinorCPU but not on O3CPU

Analysis of gem5 at HEAD `b9180a24` (no CPU/ISA change since `7fa2ee9d`, the commit the
traces below were taken on). Upstream baseline = `258db28f` (vendored gem5 v25.1.0.1).
Nothing in the implementation was changed. Tags used below: **[upstream]** = unmodified gem5,
**[yours]** = your commit, **[V]** = verified in code or trace, **[A]** = assumption, not traced.

## 1. Answer

On O3, the second fence waits in the **memory-dependence unit** because O3 makes every store
wait for every older write-barrier, and `pim.fence` is both a store and a write-barrier
**[upstream]**. Your `ed427c0` moved the moment fence 1 lets go of its dependants from
"fence 1 has executed" to "fence 1's cache operation has been acknowledged" **[yours]**.
Together: fence 2 cannot even execute until fence 1's clean has returned from the
point of coherence, so the cleans run strictly one after another.

On Minor, the fence is held back by a **single barrier register** that the younger fence
overwrites when it issues, and the store buffer sends past an older fence whose clean is still
in flight **[upstream]**. Two fences end up in flight; two is Minor's cap on outstanding
memory accesses (`executeMaxAccessesInMemory=2`), not a property of the fence.

## 2. Evidence from existing traces [V]

Benchmark `tests/test-progs/fence_compare` (loop: `pim.fence.cl; addi; bne`, 64 dirty lines),
saved traces in `results/run_20261108_guarded_final/*/debug.log` (flags `Exec,Cache,...`).
Measured from L1D `access for CleanSharedReq` → `Handling response CleanSharedResp`:

| run | instruction | max cleans in flight at L1 | L1 round trip | spacing between cleans |
|---|---|---:|---:|---:|
| O3 mode 0 | `pim.fence.cl` | **1** | 57 cyc | **64.0 cyc** (= 57 + 7) |
| O3 mode 2 | `cbo.clean` (no barrier flags) | **16** (= L1D MSHRs) | 87 cyc | 6.2 cyc |
| Minor mode 0 | `pim.fence.cl` | **2** | 57 cyc | 29.6 cyc (≈ 57 / 2) |
| Minor mode 2 | `cbo.clean` | **2** | 57 cyc | 29.6 cyc |

- O3: the next fence reaches L1 exactly 7 cycles after the previous fence's response, every time.
  Zero overlap.
- O3 control: the *same* CMO packet without the barrier flags overlaps 16-deep. So the cache
  maintenance path is not what serializes; the barrier handling is.
- Minor: `pim.fence.cl` and `cbo.clean` cost the same, both capped at 2. The fence's barrier adds
  nothing between consecutive fences on Minor.
- End-to-end cycles agree (`measurements.tsv`): O3 64 lines 4122 cyc, marginal 64.0 cyc/line;
  Minor 1940 cyc, marginal 30.0 cyc/line.

Reproduce (reads saved traces only, no simulation):

```bash
cd ~/pimony_env/gem5/tests/test-progs/fence_compare/results/run_20261108_guarded_final
python3 ~/pimony_env/docs/fence_overlap/cl_overlap.py {o3,minor}_m{0,2}_n64/debug.log
```

## 3. O3: two consecutive `pim.fence.cl`, step by step

| step | what happens | where | tag |
|---|---|---|---|
| decode | CBMOp → `LoadStoreBase(..., 'Store', 'CacheBlockBasedStore')`; generated flags `IsStore, IsReadBarrier, IsWriteBarrier`, mem flags `CLEAN \| DST_POC`. Not `IsNonSpeculative`, not serializing. | `decoder.isa:6674-6682`, `formats/mem.isa:638-643`, `build/.../decoder-ns.cc.inc:60029-60033` | [yours] encoding on [upstream] CBMOp; [V] |
| dispatch | `isStore()` is tested before the barrier branch, so the fence takes the store path: `insertStore` + `add_to_iq`. The barrier branch (`insertBarrier`) is never reached. | `o3/iew.cc:1022-1043` (barrier branch `:1045`) | [upstream] [V] |
| IQ insert, fence 1 | `MemDepUnit::insert` → `insertBarrierSN` puts fence 1's seqNum into **both** `loadBarrierSNs` and `storeBarrierSNs`. | `o3/mem_dep_unit.cc:285`, `:164-167` | [upstream] [V] |
| IQ insert, fence 2 | Fence 2 is a store and a store-barrier is outstanding → it is made dependent on **every** SN in `storeBarrierSNs`, i.e. on fence 1. `memDeps=1`, `clearCanIssue()`. **This is the hold point.** | `o3/mem_dep_unit.cc:218-223`, `:257-275` | [upstream] [V] |
| fence 1 executes | address translated, SQ entry filled; `instToCommit`. | `o3/iew.cc:1228-1250` | [upstream] |
| fence 1 writeback | `IEW::writebackInsts` → `InstructionQueue::wakeDependents`. Upstream would call `memDepUnit.completeInst` here and release fence 2 one cycle after fence 1 executed. **Your gate skips it for a store that is a barrier.** | `o3/iew.cc:1407`, `o3/inst_queue.cc:1098-1103` | **[yours] `ed427c0`** [V] |
| fence 1 commit | `commitStores` marks it `canWB`. | `o3/lsq_unit.cc:776-798` | [upstream] |
| cache op | `writebackStores` sends the CleanSharedReq in program order; no TSO (`needsTSO=false`), so many stores may be in flight. | `o3/lsq_unit.cc:812-926` | [upstream] [V] |
| response | `completeDataAccess` → `completeStore` (store with no register writeback). | `o3/lsq_unit.cc:183-186` | [upstream] [V] |
| barrier release | `completeStore` → `completeStoreBarrier` → `MemDepUnit::completeInst` → `wakeDependents` wakes fence 2; fence 1's SN leaves both barrier sets. | `o3/lsq_unit.cc:1215-1220`, `o3/inst_queue.cc:1222-1225`, `o3/mem_dep_unit.cc:430-443`, `:461-491` | **[yours]** call site; [upstream] release logic [V] |
| fence 2 | only now: issue → execute → writeback → commit → `writebackStores` → L1. Trace: 7 cycles from fence 1's L1 response to fence 2's L1 access. | trace above | [V] for the 7 cycles; their split per stage [A] |

**What prevents fence 2 from issuing:** the MemDepUnit dependency at `mem_dep_unit.cc:218-223`
[upstream], held until fence 1's cache response because of `ed427c0` [yours].

## 4. Minor: why two are outstanding (all [upstream] [V])

1. **Issue.** A full barrier (`isFullMemBarrier()` = read + write barrier) is recorded at issue in
   **one** register per thread, `lastMemBarrier` (`minor/execute.cc:800-806` →
   `minor/lsq.cc:1723-1731`, comment: "We only have a notion of one barrier"). Fence 2's issue
   overwrites fence 1's entry.
2. **Wait for fence 1's *commit*, not its clean.** Fence 2's `instToWaitFor` = fence 1
   (`execute.cc:730-740`); early memory issue needs only `head_exec_seq_num > instToWaitFor`
   (`execute.cc:1248-1262`), i.e. fence 1 has committed and moved to the store buffer.
3. **The barrier check exempts fence 2.** "Not committing ... incomplete barriers in flight"
   blocks a memory ref only if `lastMemBarrier < its own seqNum` (`execute.cc:1348-1355`). For
   fence 2, `lastMemBarrier` == fence 2 → it passes. (Loads/stores/launches *after* fence 2 are
   blocked until fence 2 clears.)
4. **Store buffer.** The fence is a bufferable store (`lsq.cc` `tryToSendToTransfers`, "Moving store
   into transfers queue") → store buffer at commit (`execute.cc:393`, `lsq.cc:1543-1551`).
   `StoreBuffer::step` skips an entry that is sent but not complete and only stops at a
   *completed* barrier that is not at the head (`lsq.cc:869-905`, "Give up at barriers" `:888`).
   So fence 2's clean is sent while fence 1's is in flight.
5. **Cap.** `canSendToMemorySystem()` = `numAccessesInMemorySystem < executeMaxAccessesInMemory`
   (`lsq.cc:1289-1292`), default 2 (`BaseMinorCPU.py:398`, `validated/minor_config.ini:86`).
   `cbo.clean` hits the same cap (table above).

Your Minor changes (`7fa2ee9d` no early issue for `IsPimLaunch`; `pushRequest` payload) do not
touch this path [V].

## 5. Inherent to O3, or your implementation?

Neither alone. The *rule* "a store waits for every older write-barrier" is upstream O3
(`mem_dep_unit.cc:218-223`). Upstream O3 nonetheless overlapped fences, because it released the
barrier at execute (one cycle) — which was also why it let later loads pass an unfinished clean
(your `ed427c0` message: `fence_cbo` reload saw 1 / 2 DRAM accesses instead of 2 / 3). Your fix
moved the release to the cache response, which is correct for ordinary accesses but, through the
same upstream rule, also holds the next fence. Measured cost in `ed427c0`: O3 BERT PIM matmul
+24%, GPT-3 +20%. **It is not an O3 limitation**: O3 can track many barriers at once
(`loadBarrierSNs`/`storeBarrierSNs` are sets) and already overlaps 16 plain cleans.

## 6. How fences could overlap without weakening ordering (design only, not built)

**Change:** in `MemDepUnit::insert`, when the inserted instruction is itself a store-barrier
(`isStore() && (isReadBarrier() || isWriteBarrier())`), do not add dependencies on older SNs whose
instruction is also a store-barrier. Keep `insertBarrierSN(inst)` unchanged, so fence 2 still
enters both barrier sets. Keep the `ed427c0` release point.

Why the guarantees hold:

| later instruction | still ordered? | why |
|---|---|---|
| ordinary load / store after both fences | yes [V-code] | `insert` copies the **whole** barrier set (`mem_dep_unit.cc:215-223`), so it depends on fence 1 *and* fence 2, each released only at its own `completeStore`. |
| PIM launch (`pim.dispatch`, `pim.gemv`) | yes [V-code] | They are `IsLoad` (`decoder.isa:6552`, `:6612`) → same load-barrier branch (`:212-217`); plus `STRICT_ORDER`. |
| access *between* fence 1 and fence 2 | yes [V-code] | It still waits for fence 1. Fence 2 may execute early but commits in order after it, and its clean leaves the SQ in order after it (`writebackStores`). |
| two fences to the same line | [A] | Sent in program order; L1 should queue the second CMO behind the first in the same MSHR (07-28 data showed CMOs merging as mshrHits). Not traced in `cache.cc`. |
| RISC-V `fence` | unchanged | Non-store barrier, goes through `insertBarrier` (`iew.cc:1045-1049`), not affected. |

Expected effect [A, not measured]: O3 mode 0 approaches mode 2 (16 in flight, L1D MSHR limit).
Needs: `fence_cbo` + `order_f/nf` validation rows, then the fence_compare mode 0 rerun on O3.

Alternative already on file: the parked range fence (G8.1), one instruction → N line fragments.

## 7. Verified vs. assumed

Verified: every code path in §3 and §4 (read at HEAD, diffed against `258db28f`); flags from the
generated decoder; overlap counts and spacings from saved traces (§2); traces' commit `7fa2ee9d`
contains `ed427c0` and HEAD has no CPU/ISA change since.

Assumed / not traced: the per-stage split of the 7-cycle gap on O3; same-line CMO ordering inside
the L1 (§6); the speedup a fix would give.

Held, not verified (needs a Minor trace): because Minor keeps one barrier register, a memory access
placed *between* two fences may pass the clean of the first fence once the second fence has issued
(same mechanism as the known wrong-path defect in
`fence_compare/e2e/results/repro_20261108/INVESTIGATION.md`).
