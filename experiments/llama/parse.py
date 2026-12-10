#!/usr/bin/env python3
"""skip: plumbing. Llama 3.2-3B decode layer, final code (v3), from the runs' stats.txt and run.log:
the speedup (as 6.3), all attention heads on PIM (as 6.6), pim.gemv vs pim.dispatch (as 6.4)
and the fence cost (as 6.5), then checks.

Usage: python3 experiments/llama/parse.py [OUT]   OUT = run dir relative to gem5/, default m5out
Prints each table once its runs have finished (10 stats blocks) and writes its CSV next to this script.
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from common import M5, PERIOD, blocks, matmul, matmul_sum, total, write_csv  # noqa: E402

BLOCKS = 10                                 # stats dumps of a finished run: 8 sections, timer stop, exit
HOSTS = ("o3", "minor", "o3v61")             # o3v61 = O3 with Minor's vector unit, as 6.3
BASE, PIM = "llama_blas_v3", "llama_pim_v3"  # + _<host>: CPU baseline, pim.gemv
G8, DISP = "llama_pim_v3_g8_o3", "llama_disp_v3_o3"
DISP_W1 = "llama_disp_v3_w1_o3"              # pim.dispatch, 1 command then wait
NF_O3, NFD_O3, NFD_MINOR = "llama_pim_v3_nf_o3", "llama_pim_v3_nfd_o3", "llama_pim_v3_nfd_minor"   # fence-cost controls
SECTIONS = range(1, 9)                       # 1 norm + QKV, 2 attention, 3 Wo, 4 residual + norm, 5 W1 + W3, 6 SiLU, 7 W2, 8 residual
D = "system.cpu.dcache."
WAITS = "system.workload.inst.quiesce"
CLEANS = (D + "CleanSharedReq.mshrMisses::total", D + "CleanSharedReq.mshrHits::total")         # pim.fence.cl
INVALIDATES = (D + "InvalidateReq.mshrMisses::total", D + "InvalidateReq.mshrHits::total")      # pim.fence.inv
MAC_SENT = re.compile(r"AddTransaction\(PIM\).*\| MAC \|")


def finished(run):
    f = M5 / run / "stats.txt"
    return f.exists() and f.read_text(errors="replace").count("Begin Simulation Statistics") == BLOCKS


def ready(*runs):
    """All finished? Else say which are not."""
    waiting = [r for r in runs if not finished(r)]
    if waiting:
        print(f"  not finished yet: {', '.join(waiting)}")
    return not waiting


def sections(run):
    """[(cycles, asleep cycles)] for sections 1..8, as 6.6_overlap/parse.py."""
    v = blocks(run, "simTicks", "system.cpu.numCycles")
    return [(v["simTicks"][s] // PERIOD, v["simTicks"][s] // PERIOD - v["system.cpu.numCycles"][s]) for s in SECTIONS]


def macs_sent(run):
    """MAC commands PIMony received; needs the MAC lines kept in run.log (6.4_granularity/parse.py)."""
    return sum(1 for line in open(M5 / run / "run.log", errors="replace") if MAC_SENT.search(line))


# ---- Speedup (Table 6.2's method): matmul sections, OpenBLAS / pim.gemv ----
print("Speedup: matmul sections 1, 3, 5, 7 (QKV, Wo, W1 + W3, W2), cycles = simTicks / 333")
rows = []
for h in HOSTS:
    b, p = f"{BASE}_{h}", f"{PIM}_{h}"
    if ready(b, p):
        bc, pc = matmul(b)[0], matmul(p)[0]
        rows.append({"host": h, "baseline_run": b, "pim_run": p, "baseline_cycles": bc, "pim_cycles": pc,
                     "speedup": round(bc / pc, 2)})
        print(f"  {h:6s} OpenBLAS {bc:12,d}   pim.gemv {pc:10,d}   speedup {bc / pc:6.2f}x")
if len(rows) == len(HOSTS):
    write_csv(HERE / "speedup.csv", rows)

# ---- Attention heads on PIM (6.6's method): whole layer, 0 vs all 8 K/V groups (24 heads) on PIM, O3 ----
print("\nAttention heads on PIM, O3: whole layer (sections 1-8), 0 vs 8 K/V groups on PIM")
if ready(f"{PIM}_o3", G8):
    runs = (("0", f"{PIM}_o3"), ("8", G8))
    sec = {g: sections(r) for g, r in runs}
    rows = []
    for g, run in runs:
        s = sec[g]
        l2 = blocks(run, "system.l2cache.demandMisses::cpu.data")["system.l2cache.demandMisses::cpu.data"]
        rows.append({"groups_on_pim": g, "run": run, "layer_cycles": sum(c for c, _ in s),
                     "attention_cycles": s[1][0], "asleep_cycles": sum(a for _, a in s),
                     "attention_asleep": s[1][1], "cpu_l2_misses": sum(l2.get(b, 0) for b in SECTIONS)})
        r = rows[-1]
        print(f"  {g} groups  layer {r['layer_cycles']:10,d}  attention {r['attention_cycles']:10,d}"
              f"  asleep {r['asleep_cycles']:9,d} (attention {r['attention_asleep']:9,d})  CPU L2 misses {r['cpu_l2_misses']:,d}")
    r0, r8 = rows
    print(f"  8 groups vs 0: attention {100 * (r8['attention_cycles'] / r0['attention_cycles'] - 1):+.1f}%,"
          f" layer {100 * (r8['layer_cycles'] / r0['layer_cycles'] - 1):+.1f}%")
    write_csv(HERE / "heads.csv", rows)
    write_csv(HERE / "heads_sections.csv", [{"groups_on_pim": g, "run": r, "section": s, "cycles": c, "asleep_cycles": a}
                                            for g, r in runs for s, (c, a) in zip(SECTIONS, sec[g])])

# ---- pim.gemv vs pim.dispatch (Table 6.3's method): the same MAC commands, issued two ways, O3 ----
print("\npim.gemv vs pim.dispatch (32 commands, then wait), O3: matmul sections")
if ready(f"{PIM}_o3", DISP):
    rows = []
    for issue, run in (("pim.gemv", f"{PIM}_o3"), ("pim.dispatch", DISP)):
        c, a = matmul(run)
        rows.append({"issue": issue, "run": run, "cycles": c, "asleep_cycles": a, "awake_cycles": c - a,
                     "waits": total(run, WAITS), "macs_sent": macs_sent(run) if run == DISP else ""})
        r = rows[-1]
        print(f"  {issue:13s} {c:10,d}  asleep {a:9,d}  awake {c - a:9,d}  waits {r['waits']:6,d}"
              + (f"  MACs sent {r['macs_sent']:,d}" if r["macs_sent"] != "" else ""))
    print(f"  pim.dispatch / pim.gemv: {rows[1]['cycles'] / rows[0]['cycles']:.2f}x")
    write_csv(HERE / "dispatch.csv", rows)
    gap = subprocess.run([sys.executable, HERE.parent / "6.4_granularity" / "mac_spacing.py", M5 / DISP / "run.log"],
                         capture_output=True, text=True).stdout.strip().splitlines()
    print("  " + "\n  ".join(gap))

# ---- pim.dispatch, 1 command then wait (Table 6.3's last column), O3 ----
print("\npim.dispatch, 1 command then wait, O3: matmul sections")
if ready(f"{PIM}_o3", DISP_W1):
    g = matmul(f"{PIM}_o3")[0]
    c, a = matmul(DISP_W1)
    r = {"issue": "pim.dispatch, 1 then wait", "run": DISP_W1, "cycles": c, "asleep_cycles": a, "awake_cycles": c - a,
         "waits": total(DISP_W1, WAITS), "macs_sent": macs_sent(DISP_W1)}
    print(f"  {'pim.dispatch':13s} {c:10,d}  asleep {a:9,d}  awake {c - a:9,d}  waits {r['waits']:6,d}  MACs sent {r['macs_sent']:,d}")
    print(f"  pim.dispatch (1 then wait) / pim.gemv: {c / g:.2f}x")
    write_csv(HERE / "dispatch_w1.csv", [r])

# ---- Fence cost (6.5's method): matmul cycles of a PIM run minus its control built without fences ----
print("\nFence cost: matmul sections, PIM run minus its control without fences (_nf: none, _nfd: descriptor cleans kept)")
CONTROLS = (("o3", "_nf", f"{PIM}_o3", NF_O3), ("o3", "_nfd", f"{PIM}_o3", NFD_O3),
            ("minor", "_nfd", f"{PIM}_minor", NFD_MINOR))


def fences(run):
    return matmul_sum(run, *CLEANS, *INVALIDATES)


if ready(*dict.fromkeys(r for c in CONTROLS for r in c[2:])):
    rows = []
    for cpu, kind, on, off in CONTROLS:
        c_on, c_off = matmul(on)[0], matmul(off)[0]
        removed = fences(on) - fences(off)
        rows.append({"cpu": cpu, "control": kind, "run": on, "control_run": off, "cycles": c_on, "control_cycles": c_off,
                     "fence_cycles": c_on - c_off, "fences_removed": removed, "per_fence": round((c_on - c_off) / removed, 1),
                     "share_percent": round(100 * (c_on - c_off) / c_on, 1)})
        r = rows[-1]
        print(f"  {cpu:5s} {kind:4s} fences on {c_on:10,d}  off {c_off:10,d}  cost {r['fence_cycles']:8,d}"
              f"  removed {removed:5,d}  per fence {r['per_fence']:5.1f}  share {r['share_percent']:4.1f}%")
    write_csv(HERE / "fence_cost.csv", rows)
    print("  fences in the fences-on runs, and the cache operation under one fence:")
    for run in (f"{PIM}_o3", f"{PIM}_minor"):
        cl, inv, desc = matmul_sum(run, *CLEANS), matmul_sum(run, *INVALIDATES), total(run, WAITS)
        lat = matmul_sum(run, D + "CleanSharedReq.mshrMissLatency::total", D + "InvalidateReq.mshrMissLatency::total")
        miss = matmul_sum(run, D + "CleanSharedReq.mshrMisses::total", D + "InvalidateReq.mshrMisses::total")
        print(f"  {run:20s} {cl + inv:5,d} = {cl - desc:5,d} input cleans + {desc:2d} descriptor cleans"
              f" + {inv:5,d} result invalidates   cache op {lat / miss / PERIOD:.1f} cycles")
    split = []                                                   # Figure 6.4's bars: O3 with _nf, Minor with _nfd
    for cpu, on, off in (("minor", f"{PIM}_minor", NFD_MINOR), ("o3", f"{PIM}_o3", NF_O3)):
        (c, a), f = matmul(on), matmul(on)[0] - matmul(off)[0]
        split.append({"bar": cpu, "run": on, "control": off, "cycles": c, "asleep_cycles": a, "fence_cycles": f,
                      "other_awake_cycles": c - a - f})
        print(f"  {cpu:5s} cycles {c:9,d}  asleep {a:9,d}  other awake {c - a - f:9,d}  fences {f:8,d} ({100 * f / c:.1f}%)")
    write_csv(HERE / "fence_split.csv", split)

# ---- Checks: each run ended by m5_exit, and the PIM runs did exactly the predicted work ----
# Per run: pim.wait sleeps in sections 1, 3, 5, 7; fences in those sections (6.5's count); section 2's sleeps and fences.
EXPECT = {f"{PIM}_o3": ((9, 3, 6, 8), 2202, 3072, (0, 0, 0)),          # 26 pim.gemv; 2,176 input + 26 descriptor cleans
          f"{PIM}_minor": ((9, 3, 6, 8), 2202, 3072, (0, 0, 0)),
          f"{PIM}_o3v61": ((9, 3, 6, 8), 2202, 3072, (0, 0, 0)),
          G8: ((9, 3, 6, 8), 2202, 3072, (48, 1824, 312)),             # + 8 groups x (6 pim.gemv, 228 cleans, 39 invalidates)
          DISP: ((120, 72, 384, 192), 2176, 0, (0, 0, 0)),             # 24,576 commands / 32; input cleans only
          DISP_W1: ((3840, 2304, 12288, 6144), 2176, 0, (0, 0, 0)),    # every command waited for
          NF_O3: ((9, 3, 6, 8), 0, 0, (0, 0, 0)),                      # no fences
          NFD_O3: ((9, 3, 6, 8), 26, 0, (0, 0, 0)),                    # the 26 descriptor cleans only
          NFD_MINOR: ((9, 3, 6, 8), 26, 0, (0, 0, 0))}
print("\nChecks")
for run in [f"{b}_{h}" for h in HOSTS for b in (BASE, PIM)] + [G8, DISP, DISP_W1, NF_O3, NFD_O3, NFD_MINOR]:
    if not finished(run):
        print(f"  {run:20s} not finished yet")
        continue
    log = (M5 / run / "run.log").read_text(errors="replace")
    exit_ok = "because m5_exit instruction encountered" in log or "because exiting with last active thread" in log
    bad = [ln for ln in log.splitlines() if re.search(r"error|PIM State|panic|fatal", ln) and not MAC_SENT.search(ln)]
    line = f"  {run:20s} exit {'ok' if exit_ok else 'NOT m5_exit'}" + (f", {len(bad)} error lines" if bad else "")
    if run.startswith(BASE):
        cs = re.findall(r"checksum[^\n]*", log)
        line += f"; {cs[-1].strip() if cs else 'no checksum line'}"
    if run in EXPECT:
        waits, cl, inv, att = EXPECT[run]
        w = blocks(run, WAITS)[WAITS]
        got = (tuple(w.get(b, 0) for b in (1, 3, 5, 7)), matmul_sum(run, *CLEANS), matmul_sum(run, *INVALIDATES))
        v = blocks(run, *CLEANS, *INVALIDATES)
        got_att = (w.get(2, 0), sum(v[n].get(2, 0) for n in CLEANS), sum(v[n].get(2, 0) for n in INVALIDATES))
        line += (f"; waits {'/'.join(map(str, got[0]))}, fences {got[1]:,} + {got[2]:,}, attention {got_att[0]}/{got_att[1]:,}/{got_att[2]:,}"
                 + ("  = predicted" if (got, got_att) == ((waits, cl, inv), att) else
                    f"  PREDICTED {'/'.join(map(str, waits))}, {cl:,} + {inv:,}, {att[0]}/{att[1]:,}/{att[2]:,}"))
    print(line)
if finished(f"{PIM}_minor"):
    m = blocks(f"{PIM}_minor", D + "ReadReq.misses::total")[D + "ReadReq.misses::total"]
    print(f"  Minor W1 + W3 read-back, L1 read misses in section 5: {m.get(5, 0):,} (the gap A/B: 1,557 with it, 49,173 without)")
