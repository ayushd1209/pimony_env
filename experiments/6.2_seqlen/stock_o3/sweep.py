"""Run and verify the seven Figure 6.1 OpenBLAS cases in the isolated container."""
import argparse
import concurrent.futures
import csv
import difflib
import re
import subprocess
import time
from pathlib import Path

CASES = (512, 4, 1, 256, 128, 64, 16)
READS = "system.membus.transDist::ReadSharedReq"
CYCLES = "system.cpu.numCycles"
STATS = {"finalTick", "simTicks", "simInsts", "simOps", CYCLES, READS}
EXIT = re.compile(r"^Exiting @ tick (\d+) because exiting with last active thread context$", re.M)
FIELDS = ["variant", "kind", "tokens", "status", "reason",
          "algorithmic_macs", "modified_reads", "baseline_reads",
          "modified_read_bytes", "baseline_read_bytes", "modified_macs_per_byte",
          "baseline_macs_per_byte", "macs_per_byte_delta_pct", "modified_cycles",
          "baseline_cycles", "modified_cycles_per_token", "baseline_cycles_per_token",
          "cycles_delta_pct", "modified_instructions", "baseline_instructions",
          "modified_micro_ops", "baseline_micro_ops", "checksum", "modified_exit_tick",
          "baseline_exit_tick"]


def program(n):
    return "gpt3_blas_c" if n == 1 else f"gpt3_prefill_s{n}"


def dumps(path):
    blocks, current = [], None
    with path.open() as stream:
        for line in stream:
            if "Begin Simulation Statistics" in line:
                if current is not None:
                    raise ValueError(f"incomplete statistics block in {path}")
                current = {}
            elif "End Simulation Statistics" in line:
                if current is None or STATS - {READS} - current.keys():
                    raise ValueError(f"missing mandatory statistics in {path}")
                current.setdefault(READS, 0)  # gem5 suppresses zero bus command counts
                blocks.append(current)
                current = None
            elif current is not None:
                parts = line.split(maxsplit=2)
                if parts and parts[0] in STATS:
                    if parts[0] in current:
                        raise ValueError(f"duplicate {parts[0]} in {path}")
                    current[parts[0]] = int(parts[1])
    if len(blocks) != 10 or current is not None:
        raise ValueError(f"expected ten complete stats blocks in {path}")
    if any(b["simTicks"] != 333*b[CYCLES] for b in blocks[:9]):
        raise ValueError(f"unexpected CPU clock or sleep cycles in {path}")
    return blocks


def guest_output(path):
    log = path.read_text(errors="replace")
    matches = EXIT.findall(log)
    checksum = re.findall(r"^checksum\s*=\s*(\S+)\s*$", log, re.M)
    values = re.findall(r"^out\[0\]\[0\.\.3\]\s*=\s*([^\n]+)", log, re.M)
    if len(matches) != 1 or len(checksum) != 1 or len(values) != 1:
        raise ValueError(f"incomplete guest output or abnormal exit in {path}")
    return int(matches[0]), checksum[0], values[0].strip()


def metrics(n, prefix, blocks):
    macs = n*78_643_200 + 2*2560*(257 if n == 1 else n*n)
    totals = {k:sum(b[k] for b in blocks[:9]) for k in STATS}
    reads, cycles = totals[READS], totals[CYCLES]
    return {"algorithmic_macs":macs, f"{prefix}_reads":reads, f"{prefix}_read_bytes":64*reads,
            f"{prefix}_macs_per_byte":macs/(64*reads), f"{prefix}_cycles":cycles,
            f"{prefix}_cycles_per_token":cycles/n, f"{prefix}_instructions":totals["simInsts"],
            f"{prefix}_micro_ops":totals["simOps"]}


def reference_row(n, variant, blocks):
    return dict(variant=variant, kind="decode" if n==1 else "prefill", tokens=n,
                status="pending", **metrics(n,"modified",blocks))


def compare(n, variant, ref, out):
    if (out / "config.ini").read_bytes() != (ref / "config.ini").read_bytes():
        raise ValueError("config.ini differs")
    before, after = dumps(ref / "stats.txt"), dumps(out / "stats.txt")
    old_exit, old_sum, old_values = guest_output(ref / "run.log")
    new_exit, new_sum, new_values = guest_output(out / "run.log")
    if (old_exit, new_exit) != (before[-1]["finalTick"], after[-1]["finalTick"]):
        raise ValueError("exit tick and final stats disagree")
    if (old_sum, old_values) != (new_sum, new_values):
        raise ValueError(f"guest numerical mismatch: checksum {old_sum} vs {new_sum}")
    for i, (a, b) in enumerate(zip(before[:9], after[:9]), 1):
        for k in ("simInsts", "simOps"):
            if a[k] != b[k]:
                raise ValueError(f"ROI block {i} {k} mismatch: {a[k]} vs {b[k]}")
    row = reference_row(n, variant, before)
    row.update(status="verified",checksum=new_sum,modified_exit_tick=old_exit,baseline_exit_tick=new_exit)
    row.update(metrics(n,"baseline",after))
    for key in ("macs_per_byte", "cycles"):
        row[key+"_delta_pct"] = 100*(row["baseline_"+key]/row["modified_"+key]-1)
    return row


def write_table(path, rows):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="") as stream:
        w = csv.DictWriter(stream, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda row:row["tokens"]))
    tmp.replace(path)


def run_case(n, variant, root):
    name = program(n)
    out = root / name
    ref = Path("/refs") / (name+"_o3_oct")
    row = dict(kind="decode" if n == 1 else "prefill", variant=variant, tokens=n)
    out.mkdir(exist_ok=True)
    # A previous completed, validated case can be reused if this worker is restarted.
    if (out/"verified").is_file():
        return compare(n, variant, ref, out)
    cmd = ["build/RISCV/gem5.opt", "-d", str(out), "configs/pimony/se_bert.py",
           "o3", "configs/scratch/progs/gpt3/"+name]
    print(f"Starting {variant} {name}", flush=True)
    pattern = r"^workload:|^Beginning |^gpt3 prefill:|^bert layer:|^out\[0|^checksum|^Exiting|panic:|fatal:|[Aa]ssertion|[Ss]egmentation|terminate called|std::out_of_range|error while loading"
    with (out/"run.log").open("wb") as stream:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as sim:
            with subprocess.Popen(["grep","--line-buffered","-aE",pattern], stdin=sim.stdout, stdout=stream) as filt:
                sim.stdout.close()
                for _ in range(120):
                    if sim.poll() is not None:
                        break
                    if (out/"config.json").exists() and (out/"config.ini").stat().st_size:
                        actual = (out/"config.ini").read_bytes()
                        archived = (ref/"config.ini").read_bytes()
                        if actual != archived:
                            sim.terminate()
                            sim.wait()
                            diff = difflib.unified_diff(archived.decode().splitlines(True),actual.decode().splitlines(True))
                            (out/"config.diff").write_text("".join(diff))
                            return dict(row, status="setup_error", reason="config.ini differs; see config.diff")
                        break
                    time.sleep(0.5)
                rc = sim.wait()
                filt.wait()
    if rc:
        log = (out/"run.log").read_text(errors="replace")
        diagnosis = next((line for line in reversed(log.splitlines())
                          if re.search(r"panic:|fatal:|assertion|segmentation|out_of_range",line,re.I)), "")
        # Leave infrastructure failures separate from functional failures of the stock CPU.
        status = "guest_failed" if rc in (-6, -11) or re.search(r"illegal instruction|unknown opcode|rename.?map|reg.?file",diagnosis,re.I) else "setup_error"
        return dict(row,status=status,reason=f"gem5 exit {rc}. {diagnosis}"[:550])
    try:
        result = compare(n, variant, ref, out)
    except ValueError as exc:
        return dict(row,status="mismatch",reason=str(exc))
    (out/"verified").write_text("verified\n")
    return result


def check_compiled_decoder(root):
    # The build is seeded with an existing build cache. Check the generated decoder
    # and compiled instruction constructors independently before accepting the build.
    isa = Path("build/RISCV/arch/riscv/generated")
    patterns = re.compile(rb"pim_(dispatch|gemv|wait|fence)|Pim(Dispatch|Gemv|Wait|Fence)", re.I)
    generated = ("decoder-ns.cc.inc", "decoder-ns.hh.inc", "decode-method.cc.inc", "exec-ns.cc.inc")
    def clean():
        return all(not patterns.search((isa/name).read_bytes()) for name in generated)
    if not clean():
        # Move only this experiment's derived files, after SCons has exited, then rebuild.
        isa.rename(root/"stale-generated-code")
        with (root/"regenerate.log").open("w") as log:
            subprocess.run(["scons","-j3","build/RISCV/gem5.opt"],stdout=log,stderr=subprocess.STDOUT,check=True)
    if not clean():
        raise ValueError("The generated RISC-V decoder still contains a custom PIM instruction")
    syms = subprocess.check_output(["nm","-C",str(isa/"inst-constrs.o")])
    if patterns.search(syms):
        raise ValueError("PIM constructor still present in compiled RISC-V instruction classes")
    binary = subprocess.check_output(["sha256sum","build/RISCV/gem5.opt"],text=True)
    (root/"simulator.sha256").write_text(binary)
    (root/"decoder-verified.txt").write_text("No PIM instruction in generated decoder, execute code or compiled constructors.\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("upstream","upstream_o3_rvv_fix"))
    args = parser.parse_args()
    root = Path("/results")/args.variant
    check_compiled_decoder(root)
    rows = {n:reference_row(n, args.variant, dumps(Path("/refs")/(program(n)+"_o3_oct")/"stats.txt"))
            for n in CASES}
    write_table(root/"comparison.csv", rows.values())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(run_case,n,args.variant,root):n for n in CASES}
        for future in concurrent.futures.as_completed(futures):
            n = futures[future]
            try:
                rows[n].update(future.result())
            except Exception as exc:
                rows[n].update(status="setup_error", reason=repr(exc))
            print(n,rows[n]["status"],rows[n].get("reason",""),flush=True)
            write_table(root/"comparison.csv", rows.values())
    if any(x["status"]=="setup_error" for x in rows.values()):
        return 1
    if all(x["status"]=="verified" for x in rows.values()):
        from plot_overlay import plot
        plot(root, rows, args.variant)
        # With unmodified upstream RVV, a difference can also reflect its scratch-register count.
        if args.variant=="upstream" and any(x["baseline_reads"]!=x["modified_reads"] or
                                             x["baseline_cycles"]!=x["modified_cycles"] for x in rows.values()):
            return 20
        return 0
    return 20 if args.variant=="upstream" else 1


if __name__ == "__main__":
    raise SystemExit(main())
