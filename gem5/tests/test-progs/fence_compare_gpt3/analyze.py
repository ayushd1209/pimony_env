#!/usr/bin/env python3
"""skip: plumbing. Numbers and checks for one fence_compare_gpt3 run folder.

Usage: analyze.py RUN_DIR [--hidden 2560 --ffn 10240] [--thesis-m5out DIR]
Writes RUN_DIR/analysis/: sections.tsv, totals.tsv, trace_sections.tsv, launches.tsv,
reads.tsv, checks.txt, summary.md. Cycles = simTicks / clock period (333 ps).
Stats blocks 1-8 are the layer's sections; block 9 is the ROI-end dump, 10 the exit.
"""
import argparse, configparser, gzip, hashlib, json, math, re, shutil, sys
from collections import defaultdict
from pathlib import Path

SECTIONS = {1: "LN1+QKV", 2: "attention", 3: "Wo", 4: "res1+LN2", 5: "W1", 6: "GELU", 7: "W2", 8: "res2"}
MATMUL = (1, 3, 5, 7)
VARIANTS = {"v0": "pim.fence per line", "v1": "cbo+fence per line", "v2": "cbo per line, fence per buffer",
            "nf": "control: no CMO", "nfd": "control: descriptor pim.fence.cl only"}
STATS = {  # short name -> stats.txt key
    "simTicks": "simTicks", "finalTick": "finalTick", "simInsts": "simInsts",
    "numCycles": "system.cpu.numCycles", "quiesceCycles": "system.cpu.quiesceCycles",
    "insts": "system.cpu.commitStats0.numInsts", "memRefs": "system.cpu.commitStats0.numMemRefs",
    "loads": "system.cpu.commitStats0.numLoadInsts", "stores": "system.cpu.commitStats0.numStoreInsts",
    "membars": "system.cpu.commit.membars", "sleeps": "system.workload.inst.quiesce",
    "clHits": "system.cpu.dcache.CleanSharedReq.mshrHits::total",
    "clMisses": "system.cpu.dcache.CleanSharedReq.mshrMisses::total",
    "clLat": "system.cpu.dcache.CleanSharedReq.mshrMissLatency::total",
    "invHits": "system.cpu.dcache.InvalidateReq.mshrHits::total",
    "invMisses": "system.cpu.dcache.InvalidateReq.mshrMisses::total",
    "invLat": "system.cpu.dcache.InvalidateReq.mshrMissLatency::total",
    "l1WriteClean": "system.l2bus.transDist::WriteClean",
    "noMshrBlocked": "system.cpu.dcache.blockedCycles::no_mshrs",
}


def stats_blocks(path):
    blocks, cur = [], None
    for line in path.read_text(errors="replace").splitlines():
        if "Begin Simulation Statistics" in line:
            cur = {}
        elif "End Simulation Statistics" in line:
            blocks.append(cur); cur = None
        elif cur is not None:
            f = line.split()
            if len(f) >= 2:
                try: cur[f[0]] = float(f[1])
                except ValueError: pass
    return blocks


def config_fingerprint(path):
    """Hash of CPU/cache/bus/memory settings; workload path, logs and outputs excluded."""
    c = configparser.ConfigParser(interpolation=None, strict=False); c.read(path)
    keep = {}
    for s in c.sections():
        if s.startswith(("system.cpu", "system.l2", "system.membus", "system.mem_ctrl", "system.clk_domain")) or s == "system":
            keep[s] = {k: v for k, v in c[s].items() if k not in ("bootloader", "output_dir", "log_dir")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16], int(c["system.clk_domain"]["clock"])


def config_diff(a, b):
    ca = configparser.ConfigParser(interpolation=None, strict=False); ca.read(a)
    cb = configparser.ConfigParser(interpolation=None, strict=False); cb.read(b)
    diffs = []
    for s in sorted(set(ca.sections()) | set(cb.sections())):
        if not (ca.has_section(s) and cb.has_section(s)):
            diffs.append(f"[{s}] only in one"); continue
        for k in sorted(set(ca[s]) | set(cb[s])):
            if ca[s].get(k) != cb[s].get(k):
                diffs.append(f"[{s}] {k}")
    return diffs


# ---------------------------------------------------------------- expected program behaviour
def parts(n): return (n + 1023) // 1024
def waves(n): return (n + 127) // 128


def expected_launches(H, F, sym):
    """One entry per pim.gemv in program order: desc, cleans since previous launch, descriptor values."""
    P = parts(H)
    mats = [("Q", "Wq", H, H, 0), ("K", "Wk", H, H, P), ("V", "Wv", H, H, 2 * P),
            ("Wo", "Wo", H, H, 3 * P), ("W1", "W1", F, H, 4 * P), ("W2", "W2", H, F, 5 * P)]
    flush_before = {"Q": H, "Wo": H, "W1": H, "W2": F}           # PIM_FLUSH_VEC(n) -> n/8 lines
    out = []
    for name, wsym, out_dim, in_dim, d0 in mats:
        block = waves(out_dim) * 131072                           # wt_t elements per slab
        for p in range(parts(in_dim)):
            di = d0 + p; k = di // P
            region = sym["pimout"] + (2 * k * P * H if k < 3 else 0)
            cleans = (flush_before[name] // 8 if (p == 0 and name in flush_before) else 0) + 1
            out.append(dict(mat=name, part=p, desc=sym["g_desc"] + 32 * di, cleans=cleans,
                            w=sym[wsym] + 2 * p * block, v=sym["pimvec"] + 2 * p * 131072,
                            o=region + 2 * p * out_dim))
    return out


def expected_reads(H, F):
    P, PF = parts(H), parts(F)
    return [("Q", P * H * 2 // 64), ("K", P * H * 2 // 64), ("V", P * H * 2 // 64),
            ("Wo", P * H * 2 // 64), ("W1", P * F * 2 // 64), ("W2", PF * H * 2 // 64)]


def symbols(nm_path):
    sym = {}
    for line in nm_path.read_text().splitlines():
        f = line.split()
        if len(f) == 3: sym[f[2]] = int(f[0], 16)
    return sym


# ---------------------------------------------------------------- trace pass
TICK = re.compile(r"^\s*(\d+): ")
RANGE = re.compile(r"\[([0-9a-f]+):([0-9a-f]+)\]")
EXEC = re.compile(r"system\.cpu: T0 : 0x[0-9a-f]+(?: @[^:]*?)?(?:\. \d+)?\s*:\s*([a-z_][a-z0-9_.]*)")
COUNTED = ("pim_fence_cl", "pim_fence_inv", "cbo_clean", "cbo_inval", "fence", "pim_gemv", "pim_wait")


def trace_pass(path, launches_exp, reads_exp, sym, sizes):
    """One streaming pass over a gzipped ROI trace. L1D = system.cpu.dcache; ticks are simulated time
    (Exec lines are used only for counting, in log order = commit order)."""
    pim_lo, pim_hi = sym["pimout"], sym["pimout"] + sizes["pimout"]
    desc_lo, desc_hi = sym["g_desc"], sym["g_desc"] + sizes["g_desc"]
    vec_lo, vec_hi = sym["pimvec"], sym["pimvec"] + sizes["pimvec"]
    sec = 0                                        # 0 before ROI, 1..8 sections, 9 after the ROI
    markers = []
    per = defaultdict(lambda: defaultdict(float))  # section -> counters
    pending = {}                                   # L1D line -> (request tick, kind) of an unanswered CMO
    busy_since = None
    lat = defaultdict(list)
    wc_created, mem_access, dram_wdone = {}, defaultdict(list), defaultdict(list)
    win = dict(lines=[], cleans=0, vec_first=None, vec_last_resp=None, desc_req=None, desc_resp=None, vec_max=0,
               desc_store=None, desc_fill=None, backlog=None)
    launches, by_token, last_complete = [], {}, None
    all_wdone = []                                 # every DRAM write completion, in time order
    reads, ri, in_read, job_done = [], 0, False, None
    inval_req, inval_resp, first_read, first_read_hit = {}, {}, {}, {}
    rwin = dict(max=0)
    minor_discards, last_unissued, nlines = [], 0, 0
    live_barriers = set()                          # Minor: committed barriers not yet cleared from the store buffer

    def bump(key, v=1): per[sec][key] += v

    def set_busy(t):
        nonlocal busy_since
        if pending and busy_since is None: busy_since = t
        if not pending and busy_since is not None:
            per[sec]["cmoBusyTicks"] += t - busy_since; busy_since = None

    def close_read_window():
        nonlocal in_read, ri
        if not in_read: return
        name, exp = reads_exp[ri] if ri < len(reads_exp) else ("?", -1)
        early = sum(1 for l, t in first_read.items() if l in inval_resp and t < inval_resp[l])
        reads.append(dict(mat=name, sec=rwin.get("sec"), invalidates=len(inval_req), expected=exp, responses=len(inval_resp),
                          lines_read=len(first_read), read_before_inval_resp=early,
                          read_without_inval_resp=sum(1 for l in first_read if l not in inval_resp),
                          first_read_hits=sum(first_read_hit.values()), max_pending=rwin["max"],
                          prefetch_before_inval_resp=rwin.pop("pf_early", 0),
                          job_done=rwin["job_done"], first_inval=min(inval_req.values()),
                          last_inval_resp=max(inval_resp.values()) if inval_resp else None,
                          first_read=min(first_read.values()) if first_read else None))
        ri += 1; in_read = False
        inval_req.clear(); inval_resp.clear(); first_read.clear(); first_read_hit.clear(); rwin["max"] = 0

    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", errors="replace") as fh:
        for line in fh:
            nlines += 1
            p = line.find(": ")
            if p < 0: continue
            try: t = int(line[:p])
            except ValueError: continue
            rest = line[p + 2:]
            q = rest.find(": ")
            comp = rest[:q]
            msg = rest[q + 2:]
            if comp == "system.cpu":                      # Exec: log order = commit order
                e = EXEC.search(line)
                if e and e.group(1) in COUNTED: bump("exec_" + e.group(1))
                continue
            if comp == "system.cpu.dcache":
                r = RANGE.search(rest)
                if not r: continue
                addr = int(r.group(1), 16); ln = addr & ~63
                if "access for CleanSharedReq" in rest or "access for InvalidateReq" in rest:
                    kind = "cl" if "CleanShared" in rest else "inv"
                    bump(kind + "Req")
                    if ln in pending: bump("cmoReqSameLinePending")
                    pending[ln] = (t, kind); set_busy(t)
                    per[sec]["maxPending"] = max(per[sec]["maxPending"], len(pending))
                    if kind == "cl":
                        win["cleans"] += 1; win["lines"].append(ln)
                        if vec_lo <= ln < vec_hi:
                            if win["vec_first"] is None: win["vec_first"] = t
                            win["vec_max"] = max(win["vec_max"], len(pending))
                        elif desc_lo <= ln < desc_hi:
                            win["desc_req"] = t
                    else:
                        if not in_read:
                            in_read = True; rwin["job_done"] = job_done; rwin["sec"] = sec
                        inval_req.setdefault(ln, t); rwin["max"] = max(rwin["max"], len(pending))
                elif "Handling response CleanSharedResp" in rest or "Handling response InvalidateResp" in rest:
                    rkind = "cl" if "CleanShared" in rest else "inv"
                    if ln in pending and pending[ln][1] == rkind:   # a store miss's own InvalidateResp is not a CMO
                        t0, kind = pending.pop(ln); lat[kind].append(t - t0); set_busy(t)
                        if kind == "inv" and in_read: inval_resp[ln] = t
                        if kind == "cl" and vec_lo <= ln < vec_hi: win["vec_last_resp"] = t
                        if kind == "cl" and desc_lo <= ln < desc_hi: win["desc_resp"] = t
                    else:
                        bump("cmoRespUnmatched")
                elif "Create WriteClean" in rest:
                    wc_created[ln] = t
                elif "access for WriteReq" in rest and desc_lo <= addr < desc_hi and win["desc_store"] is None:
                    win["desc_store"] = t
                    # this window's cleaned lines whose data the DRAM has not written yet: the write backlog
                    win["backlog"] = sum(1 for x in set(win["lines"]) if x in wc_created and not any(
                        y >= wc_created[x] for y in dram_wdone.get(x, [])))
                elif "Handling response" in rest and desc_lo <= ln < desc_hi and win["desc_store"] is not None \
                        and win["desc_fill"] is None and ("ReadExResp" in rest or "ReadResp" in rest or "UpgradeResp" in rest):
                    win["desc_fill"] = t                   # first fill after the descriptor store missed
                elif "from HardPFReq" in rest and "createMissPacket" in rest and pim_lo <= ln < pim_hi:
                    # a prefetch of a result line before its invalidate answered could carry stale data
                    if (in_read and ln in inval_req and ln not in inval_resp) or (job_done is not None and not in_read):
                        rwin["pf_early"] = rwin.get("pf_early", 0) + 1; bump("resultPrefetchBeforeInvalResp")
                elif "access for ReadReq" in rest:
                    if " UC" in rest and desc_lo <= addr < desc_hi:      # pim.gemv request at L1D
                        e = launches_exp[len(launches)] if len(launches) < len(launches_exp) else {}
                        launches.append(dict(n=len(launches), mat=e.get("mat", "?"), part=e.get("part", -1),
                                             sec=sec, desc=addr, desc_ok=int(addr == e.get("desc", -1)),
                                             l1=t, cleans=win["cleans"], expected_cleans=e.get("cleans", -1),
                                             pending_at_launch=len(pending), lines=set(win["lines"]),
                                             vec_lines=sum(1 for x in win["lines"] if vec_lo <= x < vec_hi),
                                             vec_first=win["vec_first"], vec_last_resp=win["vec_last_resp"],
                                             vec_max=win["vec_max"], desc_req=win["desc_req"],
                                             desc_resp=win["desc_resp"], prev_complete=last_complete,
                                             desc_store=win["desc_store"], desc_fill=win["desc_fill"],
                                             backlog=win["backlog"]))
                        bump("launches")
                        win = dict(lines=[], cleans=0, vec_first=None, vec_last_resp=None, desc_req=None,
                                   desc_resp=None, vec_max=0, desc_store=None, desc_fill=None, backlog=None)
                        close_read_window()
                    elif pim_lo <= addr < pim_hi and " UC" not in rest:
                        if in_read and ln in inval_req and ln not in first_read:
                            first_read[ln] = t; first_read_hit[ln] = int(" hit " in rest)
                        elif job_done is not None and not in_read:
                            bump("resultReadBeforeInval")
                continue
            if comp == "system.l2cache":
                if "Create WriteClean" in rest:
                    r = RANGE.search(rest)
                    if r: wc_created[int(r.group(1), 16) & ~63] = t
                continue
            if comp == "system.mem_ctrl":
                if msg.startswith("Access for address "):
                    mem_access[int(msg.rsplit(" ", 1)[1])].append(t)
                elif msg.startswith("Write to address "):
                    dram_wdone[int(msg.split()[3])].append(t); all_wdone.append(t)
                elif msg.startswith("PIM gemv desc=") and "fetching bases" in msg:
                    tok = int(re.search(r"token=(\d+)", msg).group(1))
                    if launches:
                        L = launches[-1]; L["pim"] = t; L["token"] = tok; by_token[tok] = L
                        wcs = [x for x in L["lines"] if x in wc_created]
                        L["writecleans"] = len(wcs)
                        L["wc_not_at_mem"] = sum(1 for x in wcs
                                                 if not any(wc_created[x] <= y <= t for y in mem_access.get(x, [])))
                    job_done = None
                elif msg.startswith("PIM gemv desc=") and "fetched" in msg:
                    f = dict(re.findall(r"(w_base|v_base|out_base)=(0x[0-9a-f]+)", msg))
                    if launches:
                        L = launches[-1]; e = launches_exp[L["n"]] if L["n"] < len(launches_exp) else {}
                        L["fetched"] = t
                        L["values"] = (int(f["w_base"], 16), int(f["v_base"], 16), int(f["out_base"], 16))
                        L["values_ok"] = int(L["values"] == (e.get("w"), e.get("v"), e.get("o")))
                        wcs = [x for x in L["lines"] if x in wc_created]
                        L["wc_not_retired_at_fetch"] = sum(
                            1 for x in wcs if not any(wc_created[x] <= y <= t for y in dram_wdone.get(x, [])))
                elif msg.startswith("PIM token") and "complete" in msg:
                    tok = int(msg.split()[2])
                    job_done = t; last_complete = t
                    if tok in by_token: by_token.pop(tok)["complete"] = t
                continue
            if comp == "global" and "pseudo_inst::" in rest:
                if "pseudo_inst::resetstats" in rest:
                    sec = 1; markers.append(("reset", t)); per[1]["startTick"] = t
                elif "pseudo_inst::dumpresetstats" in rest:
                    per[sec]["endTick"] = t; markers.append(("dumpreset", t))
                    if busy_since is not None:
                        per[sec]["cmoBusyTicks"] += t - busy_since; busy_since = t
                    sec = min(sec + 1, 9); per[sec]["startTick"] = t
                    per[sec]["maxPending"] = max(per[sec]["maxPending"], len(pending))
                elif "pseudo_inst::dumpstats" in rest:
                    markers.append(("dump", t))
                continue
            if "Completing memory barrier inst: " in msg:
                bid = msg.split("inst: ", 1)[1].split()[0]
                if msg.rstrip().endswith("committed: 0"):
                    # a wrong-path barrier: Minor clears its only tracker (lastMemBarrier) if this one was the last
                    minor_discards.append([sec, t, len(pending), last_unissued, len(live_barriers), bid, 0])
                    bump("minorBarrierDiscards")
                else:
                    live_barriers.add(bid)
            elif msg.startswith("Moving last barrier out of store buffer inst: "):
                bid = msg.split("inst: ", 1)[1].split()[0]
                if minor_discards and minor_discards[-1][5] == bid and minor_discards[-1][4] > 0:
                    minor_discards[-1][6] = 1; bump("minorTrackerLostWithLiveBarrier")
            elif msg.startswith("Clearing barrier for inst: "):
                live_barriers.discard(msg.split("inst: ", 1)[1].split()[0])
            elif "StoreBuffer step numUnissuedAccesses:" in msg:
                last_unissued = int(msg.rsplit(" ", 1)[1])
    close_read_window()
    import bisect
    for L in launches:                             # host DRAM writes finishing while the PIM job runs
        if L.get("pim") is not None and L.get("complete") is not None:
            L["writes_during_job"] = bisect.bisect_right(all_wdone, L["complete"]) - bisect.bisect_left(all_wdone, L["pim"])
    for k, v in lat.items():
        per["all"]["lat_" + k] = sum(v) / len(v) if v else 0
        per["all"]["n_" + k] = len(v)
    return dict(per={k: dict(v) for k, v in per.items()}, markers=markers, launches=launches, reads=reads,
                lines=nlines, pending_at_end=len(pending), minor_discards=minor_discards)


# ---------------------------------------------------------------- main
def nm_sizes(binary):
    import subprocess
    out = {}
    for line in subprocess.check_output(["riscv64-unknown-elf-nm", "-S", str(binary)], text=True).splitlines():
        f = line.split()
        if len(f) == 4: out[f[3]] = int(f[1], 16)
    return out


def write_tsv(path, cols, rows):
    with open(path, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join("" if r.get(k) is None else (f"{r[k]:.1f}" if isinstance(r[k], float) and r[k] != int(r[k])
                              else str(int(r[k])) if isinstance(r[k], float) else str(r[k])) for k in cols) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=Path)
    ap.add_argument("--hidden", type=int, default=2560)
    ap.add_argument("--ffn", type=int, default=10240)
    ap.add_argument("--thesis-m5out", type=Path, default=Path(__file__).resolve().parents[3] / "m5out")
    ap.add_argument("--no-trace", action="store_true")
    a = ap.parse_args()
    run = a.run.resolve(); out = run / "analysis"; out.mkdir(exist_ok=True)
    shutil.copy(__file__, run / "source" / "analyze.py")
    checks, rows, totals = [], [], {}
    cases = sorted(p for p in run.iterdir() if (p / "stats.txt").is_file() and (p / "stats.txt").stat().st_size > 0)
    fingerprints, period = defaultdict(set), 333
    for c in cases:
        cpu, variant = c.name.split("_")[0], c.name.split("_")[1]
        blocks = stats_blocks(c / "stats.txt")
        log = (c / "run.log").read_text(errors="replace") if (c / "run.log").exists() else ""
        code = (c / "exit_code.txt").read_text().strip() if (c / "exit_code.txt").exists() else "missing"
        ok = "m5_exit instruction encountered" in log and "PIM State" not in log and code == "0" and len(blocks) == 10
        checks.append(f"{c.name}: exit_code={code} stats_blocks={len(blocks)} m5_exit={'m5_exit instruction' in log} "
                      f"PIM_abort={'PIM State' in log} -> {'OK' if ok else 'FAIL'}")
        fp, period = config_fingerprint(c / "config.ini"); fingerprints[cpu].add(fp)
        if len(blocks) < 9: continue
        for s_ in range(1, 9):
            b = blocks[s_ - 1]
            r = {"case": c.name, "cpu": cpu, "variant": variant, "section": s_, "name": SECTIONS[s_]}
            for k, key in STATS.items(): r[k] = b.get(key, 0.0)
            r["cycles"] = r["simTicks"] / period
            r["asleep"] = r["quiesceCycles"]; r["awake"] = r["cycles"] - r["asleep"]
            r["cmoReqs"] = r["clHits"] + r["clMisses"] + r["invHits"] + r["invMisses"]
            r["cmoLatCycles"] = (r["clLat"] + r["invLat"]) / period
            rows.append(r)
        mine = [r for r in rows if r["case"] == c.name]
        totals[c.name] = dict(case=c.name, cpu=cpu, variant=variant,
                              roi_start=blocks[0]["finalTick"] - blocks[0]["simTicks"],
                              layer=sum(r["cycles"] for r in mine),
                              matmul=sum(r["cycles"] for r in mine if r["section"] in MATMUL),
                              other=sum(r["cycles"] for r in mine if r["section"] not in MATMUL),
                              insts=sum(r["insts"] for r in mine), asleep=sum(r["asleep"] for r in mine),
                              cmoReqs=sum(r["cmoReqs"] for r in mine), membars=sum(r["membars"] for r in mine),
                              sleeps=sum(r["sleeps"] for r in mine))
        ref = {"v0": f"gpt3_scr64_{cpu}", "nf": f"gpt3_scr64_nf_{cpu}", "nfd": f"gpt3_scr64_nfd_{cpu}"}.get(variant)
        if ref and (a.thesis_m5out / ref / "stats.txt").exists() and "pad" not in run.name:
            tb = stats_blocks(a.thesis_m5out / ref / "stats.txt")
            same = [int(tb[i]["simTicks"] == blocks[i]["simTicks"]) for i in range(8)]
            mine_ = sum(b["simTicks"] for b in blocks[:8]) / period; theirs = sum(b["simTicks"] for b in tb[:8]) / period
            checks.append(f"{c.name}: vs thesis m5out/{ref}: sections with identical simTicks {sum(same)}/8, "
                          f"layer {mine_:,.0f} vs {theirs:,.0f} cycles ({100 * (mine_ - theirs) / theirs:+.3f}%)")
        thesis = a.thesis_m5out / f"gpt3_scr64_{cpu}" / "config.ini"
        if thesis.exists():
            d = config_diff(c / "config.ini", thesis)
            checks.append(f"{c.name}: config.ini vs thesis gpt3_scr64_{cpu}: {len(d)} differing keys {d}")
    for cpu, fps in fingerprints.items():
        checks.append(f"{cpu}: machine (CPU/cache/bus/memory settings) identical across cases: {len(fps) == 1}")
    write_tsv(out / "sections.tsv", ["case", "cpu", "variant", "section", "name", "cycles", "awake", "asleep",
              "insts", "memRefs", "loads", "stores", "membars", "cmoReqs", "clHits", "clMisses", "invHits",
              "invMisses", "cmoLatCycles", "l1WriteClean", "noMshrBlocked", "sleeps", "numCycles"], rows)
    write_tsv(out / "totals.tsv", ["case", "cpu", "variant", "roi_start", "layer", "matmul", "other", "insts",
              "asleep", "cmoReqs", "membars", "sleeps"], list(totals.values()))

    tr = {}
    if not a.no_trace:
        trows, lrows, rrows = [], [], []
        jobs = []
        for c in cases:
            dbg = c / "debug.log.gz"
            if not dbg.exists() or dbg.stat().st_size == 0: continue
            v = c.name.split("_")[1]
            sym = symbols(run / "bin" / f"gpt3_cmo_{v}.nm")
            jobs.append((c, (dbg, expected_launches(a.hidden, a.ffn, sym), expected_reads(a.hidden, a.ffn),
                             sym, nm_sizes(run / "bin" / f"gpt3_cmo_{v}"))))
        import multiprocessing
        with multiprocessing.Pool(min(len(jobs), 6) or 1) as pool:
            results = pool.starmap(trace_pass, [j[1] for j in jobs])
        for (c, _), res in zip(jobs, results):
            tr[c.name] = res
            blocks = stats_blocks(c / "stats.txt")
            ends = [b["finalTick"] for b in blocks[:8]]
            marks = [t for k, t in res["markers"] if k == "dumpreset"][:8]
            checks.append(f"{c.name}: trace {res['lines']:,} lines; section markers == stats boundaries: {marks == ends}; "
                          f"CMO lines unanswered at end: {res['pending_at_end']}")
            for s_ in range(1, 9):
                d = res["per"].get(s_, {})
                trows.append(dict(case=c.name, section=s_, name=SECTIONS[s_], t_start=d.get("startTick"), t_end=d.get("endTick"),
                                  maxPending=d.get("maxPending", 0),
                                  cmoBusyCycles=d.get("cmoBusyTicks", 0) / period,
                                  clReq=d.get("clReq", 0), invReq=d.get("invReq", 0),
                                  **{k: d.get(k, 0) for k in ("exec_pim_fence_cl", "exec_pim_fence_inv", "exec_cbo_clean",
                                     "exec_cbo_inval", "exec_fence", "exec_pim_gemv", "exec_pim_wait", "launches",
                                     "cmoReqSameLinePending", "cmoRespUnmatched", "resultReadBeforeInval",
                                     "resultPrefetchBeforeInvalResp", "minorTrackerLostWithLiveBarrier",
                                     "minorBarrierDiscards")}))
            for L in res["launches"]:
                cyc = lambda x, y: (x - y) / period if (x is not None and y is not None) else None
                lrows.append(dict(case=c.name, n=L["n"], mat=L["mat"], part=L["part"], section=L["sec"],
                                  cleans=L["cleans"], expected_cleans=L["expected_cleans"], vec_lines=L["vec_lines"],
                                  pending_at_launch=L["pending_at_launch"], desc_ok=L["desc_ok"],
                                  values_ok=L.get("values_ok", 0), writecleans=L.get("writecleans"),
                                  wc_not_at_mem=L.get("wc_not_at_mem"), wc_not_retired_at_fetch=L.get("wc_not_retired_at_fetch"),
                                  vec_max_pending=L["vec_max"],
                                  vec_phase=cyc(L["vec_last_resp"], L["vec_first"]),
                                  vec_to_launch=cyc(L["l1"], L["vec_first"]),
                                  desc_clean=cyc(L["desc_resp"], L["desc_req"]),
                                  desc_to_launch=cyc(L["l1"], L["desc_req"]),
                                  turnaround=cyc(L["l1"], L["prev_complete"]),
                                  desc_store_to_launch=cyc(L["l1"], L["desc_store"]),
                                  desc_fill=cyc(L["desc_fill"], L["desc_store"]),
                                  dram_backlog_at_desc_store=L["backlog"],
                                  writes_during_job=L.get("writes_during_job"),
                                  t_vec_first=L["vec_first"], t_desc_store=L["desc_store"], t_l1=L["l1"],
                                  t_pim=L.get("pim"), t_complete=L.get("complete"), t_prev_complete=L["prev_complete"],
                                  l1_to_pim=cyc(L.get("pim"), L["l1"]),
                                  fetch=cyc(L.get("fetched"), L.get("pim")),
                                  job=cyc(L.get("complete"), L.get("pim"))))
            for i, R in enumerate(res["reads"]):
                cyc = lambda x, y: (x - y) / period if (x is not None and y is not None) else None
                rrows.append(dict(case=c.name, n=i, mat=R["mat"], section=R["sec"], invalidates=R["invalidates"], expected=R["expected"],
                                  responses=R["responses"], lines_read=R["lines_read"],
                                  read_before_inval_resp=R["read_before_inval_resp"],
                                  read_without_inval_resp=R["read_without_inval_resp"],
                                  first_read_hits=R["first_read_hits"], max_pending=R["max_pending"],
                                  prefetch_before_inval_resp=R["prefetch_before_inval_resp"],
                                  inval_phase=cyc(R["last_inval_resp"], R["first_inval"]),
                                  done_to_first_inval=cyc(R["first_inval"], R["job_done"]),
                                  done_to_first_read=cyc(R["first_read"], R["job_done"]),
                                  t_job_done=R["job_done"], t_first_inval=R["first_inval"],
                                  t_last_inval_resp=R["last_inval_resp"], t_first_read=R["first_read"]))
        write_tsv(out / "trace_sections.tsv", list(trows[0].keys()) if trows else [], trows)
        write_tsv(out / "launches.tsv", list(lrows[0].keys()) if lrows else [], lrows)
        write_tsv(out / "reads.tsv", list(rrows[0].keys()) if rrows else [], rrows)
        json.dump({k: dict(markers=v["markers"], minor_discards=v["minor_discards"], lat=dict(v["per"].get("all", {})))
                   for k, v in tr.items()}, open(out / "trace_extra.json", "w"), indent=1)
    (out / "checks.txt").write_text("\n".join(checks) + "\n")
    print("\n".join(checks))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
