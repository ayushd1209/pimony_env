"""Measure PIM LQ residence and blocker events in the fence-fix GPT-3 scores run.

Rebuild the per-launch and regional CSVs and print the matched reference counters.
"""
import argparse
import configparser
import csv
import hashlib
from collections import Counter
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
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
    host = {"hostSeconds", "hostTickRate", "hostInstRate", "hostOpRate", "hostMemory"}
    with path.open() as stream:
        for line in stream:
            if "Begin Simulation Statistics" in line:
                current = {}
            elif "End Simulation Statistics" in line:
                if current is None or not VERIFY.issubset(current):
                    raise ValueError(f"Incomplete stats in {path}")
                out.append(current)
                current = None
            elif current is not None:
                parts = line.partition("#")[0].split()
                if parts and parts[0] not in host:
                    if parts[0] in current:
                        raise ValueError(f"Duplicate statistic {parts[0]} in {path}")
                    current[parts[0]] = tuple(parts[1:])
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
    event_counts = Counter()
    last_tick = -1
    with path.open() as stream:
        for line in stream:
            timestamp, _, payload = line.split(":", 2)
            tick = int(timestamp)
            if tick < last_tick:
                raise ValueError("Non-monotonic trace")
            last_tick = tick
            event, *args = payload.split()
            event_counts[event] += 1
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
    return spans, changes, failures, joint, retired_victims, event_counts


def summarize(name, start, end, period, trace):
    spans, changes, failures, joint, retired_victims, _ = trace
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
    parser.add_argument("--run", type=Path, default=EVIDENCE / "instrumented")
    parser.add_argument("--reference", type=Path, default=EVIDENCE / "original")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    run = args.run
    if (run / "config.ini").read_bytes() != (args.reference / "config.ini").read_bytes():
        raise ValueError("Original and instrumented config.ini differ")
    cfg = config(run / "config.ini")
    cpu = cfg["system.cpu"]
    assert cpu["iewToRenameDelay"] == cpu["numThreads"] == "1"
    assert cpu["LQEntries"] == cpu["SQEntries"] == "32"
    assert hashlib.sha256(WORKLOAD.read_bytes()).hexdigest() == "3d963cfcb41680a46550dfbc4c7fcafaa112bee758e42f379a3f024bc8e9564d"
    period = int(cfg[cpu["clk_domain"]]["clock"])
    original = blocks(args.reference / "stats.txt")
    replay = blocks(run / "stats.txt")
    print("config.ini: byte-identical. Matched all non-host stat values in each of 10 dumps.")
    print("dump  final_tick      elapsed_cycles  active_cycles  instructions  micro_ops  matched_stats")
    measurements = []
    for n, (actual, expected) in enumerate(zip(replay, original), 1):
        for key in sorted(actual.keys() | expected.keys()):
            if actual.get(key) != expected.get(key):
                raise ValueError(f"Dump {n} {key}: {actual.get(key)} vs {expected.get(key)}")
        b = {key: int(actual[key][0]) for key in VERIFY}
        measurements.append(b)
        print(f"{n:4}  {b['finalTick']:12}  {b['simTicks']//period:14}  "
              f"{b['system.cpu.numCycles']:13}  {b['simInsts']:12}  {b['simOps']:9}  {len(actual):13}")
    exit_message = f"Exiting @ tick {measurements[-1]['finalTick']} because m5_exit instruction encountered"
    for path in (args.reference, run):
        if exit_message not in (path / "run.log").read_text().splitlines():
            raise ValueError(f"Missing normal exit at the final tick in {path}")
    print(exit_message)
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
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with (args.output_dir / "pim-lq-summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with (args.output_dir / "pim-lq-residencies.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["sequence", "insert_tick", "remove_tick", "outcome", "residence_cycles"])
        for begin, stop, sn, outcome in spans:
            assert (stop-begin) % period == 0
            w.writerow([sn, begin, stop, outcome, (stop-begin)//period])
    print("Raw PimLQ events before PC filtering (entire run):")
    for event in ("enter", "publish", "retire", "squash", "rename", "rename_both",
                  "both_full", "iew", "victim_retire"):
        print(f"  {event:<15} {trace[-1][event]}")
    layer = rows[-2]
    print(f"Layer: {layer['elapsed_cycles']} cycles, {sum(b['simInsts'] for b in roi)} instructions, "
          f"{sum(b['simOps'] for b in roi)} micro-ops, {layer['pim_slot_cycles']} PIM slot-cycles.")
    print(f"Conventional load admission attempts denied with resident PIM: {layer['blocked_attempts']}")
    print(f"Attempts whose LQ gate would clear by freeing resident PIM: {layer['lq_test_clears_attempts']}")

if __name__ == "__main__":
    main()
