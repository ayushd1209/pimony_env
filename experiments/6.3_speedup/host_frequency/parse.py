#!/usr/bin/env python3
"""GPT-3 host-frequency sweep. Usage: python3 parse.py [output root relative to gem5/]."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from common import MATMUL_BLOCKS, M5, REPO, blocks, run_config, write_csv

REFERENCE = REPO / "gem5/m5out/csr_reglat/lat0"
SECTIONS = dict(zip(MATMUL_BLOCKS, ("LN1 + QKV", "Wo", "W1", "W2")))


def section_times(name, ghz):
    reference = REFERENCE / name
    run = reference if ghz == 3 else M5 / "host_frequency" / f"{ghz}GHz" / name
    pim = name == "gpt3_scr64_o3"
    expected_exit = (b"m5_exit instruction encountered" if pim
                     else b"exiting with last active thread context")
    log_path = run / "run.log"
    with log_path.open("rb") as log:
        log.seek(max(0, log_path.stat().st_size - 2**20))
        tail = log.read()
    if expected_exit not in tail:
        raise ValueError(f"{run}: missing successful exit")
    checksum = None
    if not pim:
        match = re.search(rb"checksum\s*=\s*(\S+)", tail)
        if match is None:
            raise ValueError(f"{run}: missing OpenBLAS output checksum")
        checksum = match[1].decode()

    config = run_config(run)
    control = run_config(reference)
    domain = config["system.cpu"]["clk_domain"]
    period = config.getint(domain, "clock")
    control[domain]["clock"] = str(period)
    if config != control:
        raise ValueError(f"{run}: configuration differs from 3 GHz control beyond host clock")

    v = blocks(run, "simFreq", "simTicks", "system.cpu.numCycles", "system.cpu.quiesceCycles")
    times = {}
    for block, section in SECTIONS.items():
        tick_hz = v["simFreq"][block]
        if period != round(tick_hz / (ghz * 1e9)):
            raise ValueError(f"{run}: host period {period} ticks disagrees with {ghz} GHz")
        elapsed = v["simTicks"][block]
        awake = period * v["system.cpu.numCycles"][block]
        sleeping = elapsed - awake
        quiesced = period * v["system.cpu.quiesceCycles"].get(block, 0)
        if sleeping != quiesced:
            raise ValueError(f"{run}, {section}: elapsed minus awake differs from quiesceCycles")
        times[section] = (elapsed * 1e6 / tick_hz, awake * 1e6 / tick_hz,
                          sleeping * 1e6 / tick_hz)
    return times, checksum


def result(ghz, blas, pim, awake, sleep):
    return dict(host_ghz=ghz, openblas_us=f"{blas:.6f}", pim_gemv_us=f"{pim:.6f}",
                speedup=f"{blas / pim:.6f}", pim_cpu_awake_us=f"{awake:.6f}",
                pim_cpu_sleep_us=f"{sleep:.6f}")


def main():
    summary, sections = [], []
    for ghz in (1, 2, 3):
        cpu, checksum = section_times("gpt3_blas_scrub_o3", ghz)
        pim, _ = section_times("gpt3_scr64_o3", ghz)
        for section in SECTIONS.values():
            sections.append(dict(section=section, **result(ghz, cpu[section][0], *pim[section])))
        cpu_total = sum(times[0] for times in cpu.values())
        totals = result(ghz, cpu_total, *map(sum, zip(*pim.values())))
        summary.append(dict(**totals, openblas_checksum=checksum))
    write_csv(HERE / "summary.csv", summary)
    write_csv(HERE / "sections.csv", sections)
    print((HERE / "summary.csv").read_text(), end="")
    if len({r["openblas_checksum"] for r in summary}) > 1:
        print("OpenBLAS output checksums differ across clocks. See README.md for the O3 reduction defect.",
              file=sys.stderr)


if __name__ == "__main__":
    main()
