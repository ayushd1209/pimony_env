#!/usr/bin/env python3
"""skip: plumbing. Why all heads on PIM gains less for Llama than for GPT-3 (O3, attention = section 2).

Compares the GPT-3 6.6 runs (32 heads, all on the CPU vs all on PIM) with Llama's (24 q heads in 8 K/V groups).
DRAM reads = mem_ctrl bytesRead of block 2 minus block 1 (that counter does not reset).
Usage: python3 experiments/llama/gqa.py [OUT]   OUT = run dir relative to gem5/, default m5out
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import PERIOD, blocks  # noqa: E402

L2, MC = "system.l2cache.", "system.mem_ctrl."
MODELS = (("GPT-3", 32, "gpt3_hs2_n0_o3", "gpt3_hs2_n32_o3"), ("Llama", 24, "llama_pim_v3_o3", "llama_pim_v3_g8_o3"))


def att(run):
    v = blocks(run, "simTicks", "system.cpu.numCycles", L2 + "overallMisses::total", MC + "bytesRead::total")
    layer = sum(v["simTicks"][b] // PERIOD for b in range(1, 9))
    return {"cycles": v["simTicks"][2] // PERIOD, "awake": v["system.cpu.numCycles"][2], "layer": layer,
            "l2_misses": v[L2 + "overallMisses::total"][2],
            "dram_kib": (v[MC + "bytesRead::total"][2] - v[MC + "bytesRead::total"][1]) / 1024}


print(f"{'':6s} {'heads on':8s} {'attention':>10s} {'% layer':>8s} {'awake/head':>10s} {'L2 misses':>9s} {'DRAM rd KiB':>11s}")
gain = {}
for model, heads, cpu, pim in MODELS:
    a = {"CPU": att(cpu), "PIM": att(pim)}
    for where, r in a.items():
        print(f"{model:6s} {where:8s} {r['cycles']:10,d} {100 * r['cycles'] / r['layer']:7.1f}% {r['awake'] / heads:10,.0f}"
              f" {r['l2_misses']:9,d} {r['dram_kib']:11,.0f}")
    gain[model] = (a["CPU"]["cycles"] / a["CPU"]["layer"], 1 - a["PIM"]["cycles"] / a["CPU"]["cycles"],
                   1 - a["PIM"]["layer"] / a["CPU"]["layer"])
print()
for model, (share, ag, lg) in gain.items():
    print(f"{model}: attention {share:.1%} of the layer, attention -{ag:.1%} on PIM, layer -{lg:.1%}")
(gs, ga, _), (ls, la, _) = gain["GPT-3"], gain["Llama"]
print(f"Llama's share with GPT-3's attention gain: layer -{ls * ga:.1%}; GPT-3's share with Llama's gain: -{gs * la:.1%}")
