#!/usr/bin/env python3
"""skip: plumbing. Tables for README from analyze.py output.
Usage: report.py MAIN_RUN [PAD_RUN] > tables.md   (both already analysed)"""
import csv, sys
from collections import defaultdict
from pathlib import Path

SEC = {1: "LN1+QKV", 2: "attention", 3: "Wo", 4: "res1+LN2", 5: "W1", 6: "GELU", 7: "W2", 8: "res2"}
VN = {"v0": "pim.fence", "v1": "cbo+fence/line", "v2": "cbo, fence/buffer"}


def tsv(path):
    if not path.exists(): return []
    with open(path) as f: return list(csv.DictReader(f, delimiter="\t"))


def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None


def fmt(x, d=0):
    return "-" if x is None else f"{x:,.{d}f}"


def pct(a, b):
    return "-" if a is None or b in (None, 0) else f"{100 * (a - b) / b:+.2f}%"


def load(run):
    an = Path(run) / "analysis"
    sec = defaultdict(dict)
    for r in tsv(an / "sections.tsv"): sec[r["case"]][int(r["section"])] = r
    tot = {r["case"]: r for r in tsv(an / "totals.tsv")}
    trs = defaultdict(dict)
    for r in tsv(an / "trace_sections.tsv"): trs[r["case"]][int(r["section"])] = r
    return sec, tot, trs, tsv(an / "launches.tsv"), tsv(an / "reads.tsv"), (an / "checks.txt")


def main():
    main_run = sys.argv[1]; pad_run = sys.argv[2] if len(sys.argv) > 2 else None
    sec, tot, trs, launches, reads, checks = load(main_run)
    psec, ptot = (load(pad_run)[:2] if pad_run else ({}, {}))
    out = []
    P = out.append
    for cpu in ("o3", "minor"):
        if f"{cpu}_v0" not in tot: continue
        ctrl = [c for c in ("nf", "nfd") if f"{cpu}_{c}" in tot]
        P(f"\n### {cpu}: cycles per section (simTicks / 333)\n")
        hdr = "| section | " + " | ".join(VN[v] for v in VN) + " | v1 vs v0 | v2 vs v0 |" + "".join(f" ctrl {c} |" for c in ctrl)
        P(hdr); P("|---|" + "---:|" * (3 + 2 + len(ctrl)))
        for s in range(1, 9):
            vals = {v: num(sec.get(f"{cpu}_{v}", {}).get(s, {}).get("cycles")) for v in list(VN) + ctrl}
            P(f"| {s} {SEC[s]} | " + " | ".join(fmt(vals[v]) for v in VN) + f" | {pct(vals['v1'], vals['v0'])} | {pct(vals['v2'], vals['v0'])} |"
              + "".join(f" {fmt(vals[c])} |" for c in ctrl))
        T = {v: num(tot.get(f"{cpu}_{v}", {}).get("layer")) for v in list(VN) + ctrl}
        P(f"| **layer** | " + " | ".join(f"**{fmt(T[v])}**" for v in VN) + f" | {pct(T['v1'], T['v0'])} | {pct(T['v2'], T['v0'])} |"
          + "".join(f" {fmt(T[c])} |" for c in ctrl))
        M = {v: num(tot.get(f"{cpu}_{v}", {}).get("matmul")) for v in list(VN) + ctrl}
        P(f"| matmul 1+3+5+7 | " + " | ".join(fmt(M[v]) for v in VN) + f" | {pct(M['v1'], M['v0'])} | {pct(M['v2'], M['v0'])} |"
          + "".join(f" {fmt(M[c])} |" for c in ctrl))
        O = {v: num(tot.get(f"{cpu}_{v}", {}).get("other")) for v in list(VN) + ctrl}
        P(f"| no-CMO 2+4+6+8 | " + " | ".join(fmt(O[v]) for v in VN) + f" | {pct(O['v1'], O['v0'])} | {pct(O['v2'], O['v0'])} |"
          + "".join(f" {fmt(O[c])} |" for c in ctrl))
        if f"{cpu}_v0_untraced" in tot:
            P(f"\nUntraced v0 layer {fmt(num(tot[f'{cpu}_v0_untraced']['layer']))} vs traced {fmt(T['v0'])}.")
        if ptot.get(f"{cpu}_v0"):
            P(f"\n**Layout-matched set (-DCMO_PAD)**, same code addresses in all three:\n")
            P("| section | " + " | ".join(VN[v] for v in VN) + " | v1 vs v0 | v2 vs v0 |"); P("|---|" + "---:|" * 5)
            for s in range(1, 9):
                vals = {v: num(psec.get(f"{cpu}_{v}", {}).get(s, {}).get("cycles")) for v in VN}
                P(f"| {s} {SEC[s]} | " + " | ".join(fmt(vals[v]) for v in VN) + f" | {pct(vals['v1'], vals['v0'])} | {pct(vals['v2'], vals['v0'])} |")
            for key, label in (("layer", "**layer**"), ("matmul", "matmul 1+3+5+7"), ("other", "no-CMO 2+4+6+8"),
                               ("insts", "retired instructions"), ("roi_start", "ROI start tick")):
                T2 = {v: num(ptot.get(f"{cpu}_{v}", {}).get(key)) for v in VN}
                P(f"| {label} | " + " | ".join(fmt(T2[v]) for v in VN) + f" | {pct(T2['v1'], T2['v0'])} | {pct(T2['v2'], T2['v0'])} |")
        # overhead
        for c in ctrl:
            P(f"\n{cpu}: cache-maintenance overhead = variant - control `{c}` (cycles):\n")
            P("| section | " + " | ".join(VN[v] for v in VN) + " |"); P("|---|---:|---:|---:|")
            for s in (1, 3, 5, 7):
                base = num(sec[f"{cpu}_{c}"][s]["cycles"])
                P(f"| {s} {SEC[s]} | " + " | ".join(fmt(num(sec[f'{cpu}_{v}'][s]['cycles']) - base) for v in VN) + " |")
            P(f"| matmul | " + " | ".join(fmt(M[v] - M[c]) for v in VN) + " |")
            P(f"| layer | " + " | ".join(fmt(T[v] - T[c]) for v in VN) + " |")
        # instructions and CMO counts
        P(f"\n{cpu}: retired instructions per section (commitStats0.numInsts), CMOs and fences from the Exec trace:\n")
        P("| section | " + " | ".join(f"{VN[v]} insts" for v in VN) + " | " + " | ".join(f"{VN[v]} CMO/fence" for v in VN) + " |")
        P("|---|" + "---:|" * 6)
        for s in range(1, 9):
            ins = [num(sec.get(f"{cpu}_{v}", {}).get(s, {}).get("insts")) for v in VN]
            cm = []
            for v in VN:
                t = trs.get(f"{cpu}_{v}", {}).get(s, {})
                c_ = sum(int(num(t.get(k)) or 0) for k in ("exec_pim_fence_cl", "exec_pim_fence_inv", "exec_cbo_clean", "exec_cbo_inval"))
                f_ = int(num(t.get("exec_fence")) or 0)
                cm.append(f"{c_}/{f_}" if t else "-")
            P(f"| {s} {SEC[s]} | " + " | ".join(fmt(x) for x in ins) + " | " + " | ".join(cm) + " |")
        P(f"| layer | " + " | ".join(fmt(num(tot.get(f'{cpu}_{v}', {}).get('insts'))) for v in VN) + " | | | |")
        # outstanding
        P(f"\n{cpu}: maximum outstanding CMO lines at L1D, and cycles with at least one CMO outstanding:\n")
        P("| section | " + " | ".join(f"{VN[v]} max" for v in VN) + " | " + " | ".join(f"{VN[v]} busy" for v in VN) + " |")
        P("|---|" + "---:|" * 6)
        for s in (1, 3, 5, 7):
            t = [trs.get(f"{cpu}_{v}", {}).get(s, {}) for v in VN]
            P(f"| {s} {SEC[s]} | " + " | ".join(fmt(num(x.get('maxPending'))) for x in t) + " | " + " | ".join(fmt(num(x.get('cmoBusyCycles'))) for x in t) + " |")
        # phases
        P(f"\n{cpu}: phases inside the matmul sections (cycles, from the trace):\n")
        P("| phase | " + " | ".join(VN[v] for v in VN) + " |"); P("|---|---:|---:|---:|")
        L = defaultdict(list)
        for r in launches:
            if r["case"].startswith(cpu + "_"): L[r["case"].split("_")[1]].append(r)
        R = defaultdict(list)
        for r in reads:
            if r["case"].startswith(cpu + "_"): R[r["case"].split("_")[1]].append(r)
        def tot_of(rows, key, pred=lambda r: True):
            v = [num(r[key]) for r in rows if pred(r) and num(r[key]) is not None]
            return sum(v) if v else None
        def mean_of(rows, key, pred=lambda r: True):
            v = [num(r[key]) for r in rows if pred(r) and num(r[key]) is not None]
            return sum(v) / len(v) if v else None
        def median_of(rows, key, pred=lambda r: True):   # robust to the few launches that meet a DRAM refresh
            v = sorted(num(r[key]) for r in rows if pred(r) and num(r[key]) is not None)
            return (v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2) if v else None
        first = lambda r: int(r["vec_lines"]) > 0
        later = lambda r: int(r["vec_lines"]) == 0 and r["mat"] != "Q" and num(r["turnaround"]) is not None
        same_mat = lambda r: int(r["vec_lines"]) == 0 and int(r["part"]) > 0
        P("| input vector clean, 4 flushes (first request to last response), sum | " + " | ".join(fmt(tot_of(L[v], "vec_phase", first)) for v in VN) + " |")
        per_line = lambda rows, key, lines, pred: (tot_of(rows, key, pred) / sum(int(num(r[lines])) for r in rows if pred(r))) \
            if rows and tot_of(rows, key, pred) is not None else None
        P("| ... per input line | " + " | ".join(fmt(per_line(L[v], "vec_phase", "vec_lines", first), 1) for v in VN) + " |")
        P("| input vector, first clean to launch at L1, sum | " + " | ".join(fmt(tot_of(L[v], "vec_to_launch", first)) for v in VN) + " |")
        P("| descriptor clean to launch at L1, median of 25 | " + " | ".join(fmt(median_of(L[v], "desc_to_launch"), 1) for v in VN) + " |")
        def gap(rows):   # descriptor clean answered -> pim.gemv request at L1D, every launch
            g = [num(r["desc_to_launch"]) - num(r["desc_clean"]) for r in rows
                 if num(r["desc_to_launch"]) is not None and num(r["desc_clean"]) is not None]
            return f"{min(g):,.0f} to {max(g):,.0f}" if g else "-"
        P("| descriptor clean answered to launch at L1, min to max of 25 | " + " | ".join(gap(L[v]) for v in VN) + " |")
        P("| job done to next launch, same matmul (desc only), median | " + " | ".join(fmt(median_of(L[v], "turnaround", same_mat), 1) for v in VN) + " |")
        P("| results: invalidates (first request to last response), sum of 6 | " + " | ".join(fmt(tot_of(R[v], "inval_phase")) for v in VN) + " |")
        P("| ... per result line | " + " | ".join(fmt(per_line(R[v], "inval_phase", "invalidates", lambda r: True), 1) for v in VN) + " |")
        P("| results: job done to first result read, sum of 6 | " + " | ".join(fmt(tot_of(R[v], "done_to_first_read")) for v in VN) + " |")
        def span(vals):
            vals = [x for x in vals if x is not None]
            return f"{min(vals):,.0f} to {max(vals):,.0f}" if vals else "-"
        tk = lambda r, a: num(r.get(a))
        P("| buffer end: last vector clean answered to descriptor store, min to max of 4 | " + " | ".join(span(
            [(tk(r, "t_desc_store") - tk(r, "t_vec_first")) / 333 - num(r["vec_phase"]) for r in L[v] if first(r)
             and None not in (tk(r, "t_desc_store"), tk(r, "t_vec_first"), num(r["vec_phase"]))]) for v in VN) + " |")
        P("| buffer end: last invalidate answered to first result read, min to max of 6 | " + " | ".join(span(
            [(tk(r, "t_first_read") - tk(r, "t_last_inval_resp")) / 333 for r in R[v]
             if None not in (tk(r, "t_first_read"), tk(r, "t_last_inval_resp"))]) for v in VN) + " |")
        P("| PIM: launch at L1 to arrival at PIMony, mean | " + " | ".join(fmt(mean_of(L[v], "l1_to_pim"), 1) for v in VN) + " |")
        P("| PIM: descriptor fetch, median | " + " | ".join(fmt(median_of(L[v], "fetch"), 1) for v in VN) + " |")
        P("| PIM: job (arrival to completion), sum of 25 | " + " | ".join(fmt(tot_of(L[v], "job")) for v in VN) + " |")
        # decomposition of each matmul section into disjoint intervals (sequential program)
        P(f"\n{cpu}: where the matmul-section time goes (cycles; v1/v2 as difference to pim.fence):\n")
        P("| section | part | " + " | ".join(VN[v] for v in VN) + " |"); P("|---|---|---:|---:|---:|")
        def comp(v, s):
            Ls = [r for r in L[v] if int(r["section"]) == s]
            Rs = [r for r in R[v] if r["section"] not in ("", None) and int(r["section"]) == s]
            g = lambda r, a, b: (num(r[a]) - num(r[b])) / 333 if num(r[a]) is not None and num(r[b]) is not None else 0.0
            c = {"PIM wait (launch at L1 to job done)": sum(g(r, "t_complete", "t_l1") for r in Ls),
                 "input-vector flush (first clean to descriptor store)": sum(g(r, "t_desc_store", "t_vec_first") for r in Ls if int(r["vec_lines"]) > 0),
                 "descriptor publish (store to launch at L1)": sum(g(r, "t_l1", "t_desc_store") for r in Ls),
                 "result invalidate (job done to first read)": sum(g(r, "t_first_read", "t_job_done") for r in Rs)}
            total = num(sec.get(f"{cpu}_{v}", {}).get(s, {}).get("cycles")) or 0.0
            c["rest (host compute, read-back, wake)"] = total - sum(c.values())
            c["section total"] = total
            return c
        for s in (1, 3, 5, 7):
            if not all(L[v] for v in VN): break
            cs = {v: comp(v, s) for v in VN}
            for k in cs["v0"]:
                base = cs["v0"][k]
                P(f"| {s} {SEC[s]} | {k} | {fmt(base)} | {cs['v1'][k] - base:+,.0f} | {cs['v2'][k] - base:+,.0f} |")
        # checks
        P(f"\n{cpu}: ordering and visibility checks (all launches / read windows):\n")
        P("| check | " + " | ".join(VN[v] for v in VN) + " |"); P("|---|---|---|---|")
        def frac(rows, pred): return f"{sum(1 for r in rows if pred(r))}/{len(rows)}" if rows else "-"
        P("| cleans issued since previous launch == program | " + " | ".join(frac(L[v], lambda r: r["cleans"] == r["expected_cleans"]) for v in VN) + " |")
        P("| no CMO outstanding when the launch reaches L1 | " + " | ".join(frac(L[v], lambda r: r["pending_at_launch"] == "0") for v in VN) + " |")
        P("| every input WriteClean accepted by memory before PIMony sees the launch | " + " | ".join(frac(L[v], lambda r: r["wc_not_at_mem"] == "0") for v in VN) + " |")
        P("| every input WriteClean written to DRAM before the descriptor fetch completes | " + " | ".join(frac(L[v], lambda r: r["wc_not_retired_at_fetch"] == "0") for v in VN) + " |")
        P("| fetched descriptor == expected addresses | " + " | ".join(frac(L[v], lambda r: r["values_ok"] == "1") for v in VN) + " |")
        P("| invalidates per read window == program | " + " | ".join(frac(R[v], lambda r: r["invalidates"] == r["expected"]) for v in VN) + " |")
        P("| no result line read before its invalidate response | " + " | ".join(frac(R[v], lambda r: r["read_before_inval_resp"] == "0" and r["read_without_inval_resp"] == "0") for v in VN) + " |")
        P("| no result-line prefetch before its invalidate response | " + " | ".join(frac(R[v], lambda r: r["prefetch_before_inval_resp"] == "0") for v in VN) + " |")
        P("| first result read waits until the window's last invalidate is answered | " + " | ".join(frac(R[v], lambda r: num(r["t_first_read"]) >= num(r["t_last_inval_resp"])) for v in VN) + " |")
        d = [sum(int(num(trs.get(f"{cpu}_{v}", {}).get(s, {}).get("minorBarrierDiscards")) or 0) for s in range(1, 9)) for v in VN]
        lost = [sum(int(num(trs.get(f"{cpu}_{v}", {}).get(s, {}).get("minorTrackerLostWithLiveBarrier")) or 0) for s in range(1, 9)) for v in VN]
        if cpu == "minor":
            P("| wrong-path barriers discarded in the ROI | " + " | ".join(str(x) for x in d) + " |")
            P("| ... of which cleared the barrier tracker while a live barrier was in flight | " + " | ".join(str(x) for x in lost) + " |")
    print("\n".join(out))


if __name__ == "__main__":
    main()
