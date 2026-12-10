"""Measure PIM LQ residence and blocker events in the fence-fix GPT-3 scores run.

Run from anywhere: python3 experiments/6.6_overlap/pim_lq.py [run_directory]
The reference is the archived gpt3_att_o3_f2. One output row per region.
"""
import argparse
import configparser
import csv
import hashlib
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "gem5/m5out/gpt3_att_o3_f2"
WORKLOAD = ROOT / "gem5/configs/scratch/progs/gpt3/gpt3_att"
# The two ld instructions reading PIM_DONE and PIM_TOKEN_ASID in trap_handler.
MMIO_PCS = {0x800002A0, 0x800002B4}
SECTIONS = ["QKV + scores", "attention context", "Wo", "residual + LN2",
            "W1", "GELU", "W2", "residual"]
VERIFY = {"simTicks", "finalTick", "simInsts", "simOps", "system.cpu.numCycles",
          "system.cpu.commitStats0.numInsts", "system.cpu.commitStats0.numOps",
          "system.cpu.commitStats0.numLoadInsts", "system.cpu.commitStats0.numStoreInsts",
          "system.cpu.iew.lsqFullEvents", "system.cpu.lsq0.rescheduledLoads"}

def blocks(path):
    out = []
    current = None
    with path.open() as stream:
        for line in stream:
            if "Begin Simulation Statistics" in line:
                current = {}
            elif "End Simulation Statistics" in line:
                if set(current) != VERIFY:
                    raise ValueError(f"Incomplete stats in {path}")
                out.append(current)
                current = None
            elif current is not None:
                parts = line.split()
                if parts and parts[0] in VERIFY:
                    current[parts[0]] = int(parts[1])
    if current is not None or len(out) != 10:
        raise ValueError(f"Expected ten complete dumps in {path}")
    return out


def config(path):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    with path.open() as f:
        cfg.read_file(f)
    return cfg


def read_trace(path):
    live = {}
    published = set()
    spans, changes, failures, joint = [], [], [], []
    retired_victims = set()
    with path.open() as stream:
        for line in stream:
            timestamp, _, payload = line.split(":", 2)
            tick = int(timestamp)
            event, *args = payload.split()
            nums = [int(x, 0) for x in args]
            if event == "enter":
                sn, = nums
                assert sn not in live
                live[sn] = tick
                changes.append((tick, len(live)))
            elif event in ("retire", "squash"):
                sn, = nums
                spans.append((live.pop(sn), tick, sn, event))
                changes.append((tick, len(live)))
            elif event == "publish":
                assert nums == [len(live)]
                published = set(live)
            elif event == "victim_retire":
                retired_victims.add(nums[0])
            elif event == "both_full":
                joint.append(tick)
            elif event in ("iew", "rename", "rename_both"):
                sn, pc, *detail = nums
                assert live
                if pc in MMIO_PCS:
                    continue
                if event == "iew":
                    physical, = detail
                    assert physical == 0
                    available = physical + len(live)
                    other_clear = True
                else:
                    credits, physical, regs_ok, serial, misc_dests = detail
                    assert credits <= 0
                    # Rename precedes IEW. Its one-cycle feedback has already
                    # acknowledged every physically dispatched resident launch.
                    # Only residents in the last published occupancy can still
                    # be charged via those credits. A stale departed launch
                    # is outside this resident-only counterfactual.
                    available = credits + len(published.intersection(live))
                    if misc_dests and regs_ok and not serial and available > 0:
                        raise ValueError("Check misc-register serialization for this victim")
                    other_clear = bool(regs_ok and not serial)
                failures.append((tick, sn, event, physical == 0, available > 0,
                                 available > 0 and other_clear))
            else:
                raise ValueError(f"Unrecognized event: {line}")
    if live:
        raise ValueError("Trace ended with live launches")
    return spans, changes, failures, joint, retired_victims


def summarize(name, start, end, period, trace):
    spans, changes, failures, joint, retired_victims = trace
    exits = [s for s in spans if start <= s[1] < end]
    duration = end - start
    area = sum(max(0, min(stop, end) - max(begin, start))
               for begin, stop, _, _ in spans)
    assert duration % period == area % period == 0
    peak = sum(begin < start <= stop for begin, stop, _, _ in spans)
    peak = max([peak] + [n for tick, n in changes if start <= tick < end])
    lat = [(s[1] - s[0]) // period for s in exits]
    selected = [f for f in failures if start <= f[0] < end]
    out = dict(region=name, elapsed_cycles=duration // period,
               pim_slot_cycles=area // period, avg_pim_entries=area / duration,
               max_pim_entries=peak, retired_launches=sum(s[3]=="retire" for s in exits),
               squashed_launches=sum(s[3]=="squash" for s in exits),
               mean_residence_cycles=mean(lat) if lat else "",
               min_residence_cycles=min(lat, default=""), max_residence_cycles=max(lat, default=""))
    for outcome in ("retire", "squash"):
        times = [(s[1] - s[0]) // period for s in exits if s[3] == outcome]
        out[outcome + "_residence_sum_cycles"] = sum(times)
        out[outcome + "_mean_residence_cycles"] = mean(times) if times else ""
    out["both_full_guard_ticks"] = sum(start <= t < end for t in joint)
    for stage in ("rename", "rename_both", "iew"):
        events = [f for f in selected if f[2] == stage]
        out[stage + "_observations"] = len(events)
        out[stage + "_physically_full"] = sum(f[3] for f in events)
        out[stage + "_lq_test_clears"] = sum(f[4] for f in events)
    for prefix, events in (("blocked", selected),
                           ("physical_full", [f for f in selected if f[3]]),
                           ("physical_full_lq_test_clears", [f for f in selected if f[3] and f[4]]),
                           ("lq_test_clears", [f for f in selected if f[4]]),
                           ("otherwise_ready", [f for f in selected if f[5]])):
        out[prefix + "_attempts"] = len({(f[0], f[1]) for f in events})
        out[prefix + "_cycles"] = len({f[0] for f in events})
        victims = {f[1] for f in events}
        out[prefix + "_loads"] = len(victims)
        out[prefix + "_retired_loads"] = len(victims & retired_victims)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, nargs="?", default=REFERENCE.with_name("gpt3_att_o3_f2_lq"))
    run = parser.parse_args().run
    cfg = config(run / "config.ini")
    if cfg != config(REFERENCE / "config.ini"):
        raise ValueError("The effective config differs from the original run")
    cpu = cfg["system.cpu"]
    assert cpu["iewToRenameDelay"] == cpu["numThreads"] == "1"
    assert cpu["LQEntries"] == cpu["SQEntries"] == "32"
    assert hashlib.sha256(WORKLOAD.read_bytes()).hexdigest() == "3d963cfcb41680a46550dfbc4c7fcafaa112bee758e42f379a3f024bc8e9564d"
    period = int(cfg[cpu["clk_domain"]]["clock"])
    measurements = blocks(run / "stats.txt")
    for n, (actual, expected) in enumerate(zip(measurements, blocks(REFERENCE / "stats.txt")), 1):
        for key in VERIFY:
            if actual[key] != expected[key]:
                raise ValueError(f"Dump {n} {key}: {actual[key]} vs reference {expected[key]}")
    if "m5_exit instruction encountered" not in (run / "run.log").read_text():
        raise ValueError("Expected a complete m5_exit run")
    trace = read_trace(run / "pim-lq.trace")
    spans = trace[0]
    roi = measurements[:8]
    starts = [b["finalTick"] - b["simTicks"] for b in roi]
    for i, b in enumerate(roi[:-1]):
        assert b["finalTick"] == starts[i+1]
    regions = [(name, start, b["finalTick"]) for name, start, b in zip(SECTIONS, starts, roi)]
    regions += [("QKV + attention", starts[0], roi[1]["finalTick"]),
                ("decode layer", starts[0], roi[-1]["finalTick"]),
                ("process including initialization", 0, measurements[-1]["finalTick"])]
    rows = [summarize(*region, period, trace) for region in regions]
    assert [r["retired_launches"] for r in rows[:8]] == [9, 0, 3, 0, 3, 0, 10, 0]
    assert sum(r["pim_slot_cycles"] for r in rows[:8]) == rows[-2]["pim_slot_cycles"]
    with (run / "pim-lq-summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with (run / "pim-lq-residencies.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["sequence", "insert_tick", "remove_tick", "outcome", "residence_cycles"])
        for begin, stop, sn, outcome in spans:
            assert (stop-begin) % period == 0
            w.writerow([sn, begin, stop, outcome, (stop-begin)//period])
    print("Matched config, execution and LSQ counters in all ten dumps.")
    print(rows[-2])

if __name__ == "__main__":
    main()
