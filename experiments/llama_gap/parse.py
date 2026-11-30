#!/usr/bin/env python3
"""skip: plumbing. Cache-conflict A/B: llama_pim_gap (64 B between the result slabs) vs llama_pim_gap0 (same code, no gap).

Usage: python3 experiments/llama_gap/parse.py [OUT]   OUT = run dir relative to gem5/, default m5out
Prints two tables; writes ab.csv next to this script once all six runs and the three baselines have finished.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from common import M5, MATMUL_BLOCKS, PERIOD, blocks, matmul, write_csv  # noqa: E402

HOSTS = ("minor", "o3", "o3v61")
BASE = "llama_blas_v2"                                 # CPU baselines, from experiments/llama
BLOCKS = 10                                            # stats dumps of a finished run
W13 = 5                                                # section 5 = W1 + W3: the slabs that share one L1 set
FETCH = "system.cpu.dcache.ReadReq.mshrMisses::total"  # L1D line fetches for loads
FLOOR = 2 * 3 * 8192 * 2 // 64                         # W1 + W3: 3 slabs of 8192 FP16 each, every line once


def finished(run):
    f = M5 / run / "stats.txt"
    return f.exists() and f.read_text(errors="replace").count("Begin Simulation Statistics") == BLOCKS


def side(run):
    """Matmul cycles, section-5 line fetches and cycles, instructions per matmul section."""
    v = blocks(run, "simTicks", "simInsts", FETCH)
    return {"cycles": matmul(run)[0], "fetches": v[FETCH][W13], "w13": v["simTicks"][W13] // PERIOD,
            "insts": [v["simInsts"][b] for b in MATMUL_BLOCKS]}


rows, waiting = [], []
for host in HOSTS:
    base, gap0, gap = f"{BASE}_{host}", f"llama_pim_gap0_{host}", f"llama_pim_gap_{host}"
    missing = [r for r in (base, gap0, gap) if not finished(r)]
    if missing:
        waiting += missing
        continue
    b, g0, g = matmul(base)[0], side(gap0), side(gap)
    rows.append({"host": host, "gap0_run": gap0, "gap_run": gap,
                 "gap0_cycles": g0["cycles"], "gap_cycles": g["cycles"],
                 "change_pct": round(100 * (g["cycles"] - g0["cycles"]) / g0["cycles"], 2),
                 "gap0_speedup": round(b / g0["cycles"], 2), "gap_speedup": round(b / g["cycles"], 2),
                 "w13_fetches_gap0": g0["fetches"], "w13_fetches_gap": g["fetches"],
                 "w13_cycles_gap0": g0["w13"], "w13_cycles_gap": g["w13"],
                 "same_instructions": g0["insts"] == g["insts"]})  # the A/B's premise: only addresses differ

print("Llama 3.2-3B: gap = 64 B between the result slabs, gap0 = the same instructions without it")
print("\nMatmul sections 1, 3, 5, 7 (QKV, Wo, W1+W3, W2), cycles = simTicks / 333")
print(f"{'host':6s} {'gap0':>10s} {'gap':>10s} {'change':>8s} {'speedup gap0':>13s} {'gap':>7s} {'same instructions':>18s}")
for r in rows:
    print(f"{r['host']:6s} {r['gap0_cycles']:10,d} {r['gap_cycles']:10,d} {r['change_pct']:+7.2f}% "
          f"{r['gap0_speedup']:12.2f}x {r['gap_speedup']:6.2f}x {'yes' if r['same_instructions'] else 'NO':>18s}")
print(f"\nSection 5 (W1+W3): L1D line fetches for loads (minimum {FLOOR:,} = every result line once) and cycles")
print(f"{'host':6s} {'fetches gap0':>13s} {'gap':>7s} {'cycles gap0':>12s} {'gap':>9s}")
for r in rows:
    print(f"{r['host']:6s} {r['w13_fetches_gap0']:13,d} {r['w13_fetches_gap']:7,d} "
          f"{r['w13_cycles_gap0']:12,d} {r['w13_cycles_gap']:9,d}")
if waiting:
    print(f"\nnot finished (fewer than {BLOCKS} stats blocks): {', '.join(waiting)}; ab.csv not written")
else:
    write_csv(HERE / "ab.csv", rows)
