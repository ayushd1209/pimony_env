"""Print Llama v3 and GPT-3 thesis measurements from saved CSVs and replay logs."""

import csv
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
EXPERIMENTS = HERE.parent
sys.path.insert(0, str(EXPERIMENTS))
from common import pimony_alone


def rows(path, **filters):
    with path.open(newline="") as src:
        return [r for r in csv.DictReader(src) if all(r[k] == v for k, v in filters.items())]


def line(label, llama, gpt):
    print(f"| {label} | {llama} | {gpt} |")


def reduction(before, after):
    return f"{100 * (1 - after / before):.1f}%"


def main():
    print("| Measurement | Llama v3 | GPT-3 thesis |")
    print("|---|---:|---:|")
    gpt_speedup = rows(EXPERIMENTS / "6.3_speedup/table6_2.csv", workload="GPT-3")
    gpt_by_host = {r["host"]: r["speedup"] for r in gpt_speedup}
    for r in rows(HERE / "speedup.csv"):
        host = r["host"]
        line(f"Matmul speedup over OpenBLAS ({host})", r["speedup"] + "×", gpt_by_host[host] + "×")

    (gemv,) = rows(HERE / "dispatch.csv", issue="pim.gemv")
    llama_ref = pimony_alone("aligned", "seq_llama", ("qkv", "wo", "w1w3", "w2"))
    gpt_ref = pimony_alone("aligned", "seq")
    (gpt_o3,) = rows(EXPERIMENTS / "6.3_speedup/fig6_2.csv", bar="o3")
    line("Standalone PIMony, same jobs (CPU cycles)", f"{llama_ref:,}", f"{gpt_ref:,}")
    line("O3 wait time relative to standalone (% difference)",
         f"{100 * (int(gemv['asleep_cycles']) / llama_ref - 1):+.2f}%",
         f"{100 * (int(gpt_o3['asleep_cycles']) / gpt_ref - 1):+.2f}%")
    (gpt,) = rows(EXPERIMENTS / "6.4_granularity/table6_3.csv", workload="GPT-3")
    dispatch_runs = [(32, "dispatch.csv", "llama_disp_v3_o3"),
                     (1, "dispatch_w1.csv", "llama_disp_v3_w1_o3")]
    for wave, file, run in dispatch_runs:
        (dispatch,) = rows(HERE / file, run=run)
        ratio = int(dispatch["cycles"]) / int(gemv["cycles"])
        line(f"Dispatch cycles / GEMV cycles ({wave} per wait, o3)", f"{ratio:.2f}×",
             f"{float(gpt[f'factor_{wave}']):.2f}×")

    gpt_fences = rows(EXPERIMENTS / "6.5_fence/fence_cost.csv", workload="GPT-3")
    gpt_shares = {(r["cpu"], r["control"]): r["share_percent"] for r in gpt_fences}
    for r in rows(HERE / "fence_cost.csv"):
        cpu, control = r["cpu"], r["control"]
        line(f"Matmul cycle reduction ({cpu}, {control})", r["share_percent"] + "%",
             gpt_shares[cpu, control] + "%")

    (cpu,) = rows(HERE / "heads.csv", groups_on_pim="0")
    (pim,) = rows(HERE / "heads.csv", groups_on_pim="8")
    head_file = EXPERIMENTS / "6.6_overlap/fig6_5.csv"
    for name in ("attention", "layer"):
        sections = {"section": "2"} if name == "attention" else {}
        gpt_cpu = sum(int(r["cycles"]) for r in rows(head_file, bar="all_heads_on_cpu", **sections))
        gpt_pim = sum(int(r["cycles"]) for r in rows(head_file, bar="all_heads_on_pim", **sections))
        key = name + "_cycles"
        line(f"All heads on PIM, {name} cycle reduction (o3)",
             reduction(int(cpu[key]), int(pim[key])), reduction(gpt_cpu, gpt_pim))


if __name__ == "__main__":
    main()
