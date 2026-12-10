"""Audit successful physical LQ admissions and pre-existing entries at PIM launch."""
import argparse
import csv
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

from pim_lq import EVIDENCE, MMIO_PCS, SECTIONS, blocks, config

LEGACY = {"enter", "publish", "retire", "squash", "victim_retire",
          "both_full", "rename", "rename_both", "iew"}


@dataclass
class Load:
    pc: int
    demand: bool
    outcome: str = ""

    @property
    def conventional(self):
        return self.demand and self.pc not in MMIO_PCS


@dataclass
class Launch:
    start: int
    before: int
    pim_before: int
    prior: set = field(default_factory=set)
    admitted: set = field(default_factory=set)
    end: int = -1
    outcome: str = ""


def collect(trace):
    launches, loads, admissions = {}, {}, {}
    active = set()
    legacy = bytearray()
    last_tick = -1
    with trace.open("rb") as stream:
        for raw in stream:
            timestamp, _, payload = raw.split(b":", 2)
            tick = int(timestamp)
            assert tick >= last_tick
            last_tick = tick
            label, *values = payload.decode().split()
            if label in LEGACY:
                legacy.extend(raw)
                continue
            args = [int(x, 0) for x in values]
            if label == "snapshot":
                sn, before, pim_before = args
                assert sn not in launches and pim_before == len(active)
                assert pim_before <= before < 32
                launches[sn] = Launch(tick, before, pim_before)
                active.add(sn)
            elif label in ("prior", "admit"):
                if label == "prior":
                    owner, sn, pc, demand, marked_squashed = args
                    launch = launches[owner]
                    assert owner in active and launch.start == tick
                    assert sn not in launch.prior and sn < owner
                    launch.prior.add(sn)
                else:
                    sn, pc, demand, marked_squashed, pim_count, size = args
                    assert 0 < pim_count == len(active) and pim_count < size <= 32
                    assert sn not in admissions and not marked_squashed
                    admissions[sn] = tick
                    for owner in active:
                        assert owner < sn
                        launches[owner].admitted.add(sn)
                if sn not in loads:
                    loads[sn] = Load(pc, bool(demand))
                assert (loads[sn].pc, loads[sn].demand) == (pc, bool(demand))
                assert not loads[sn].outcome
            elif label in ("launch_retire", "launch_squash"):
                sn, = args
                active.remove(sn)
                launches[sn].end = tick
                launches[sn].outcome = label.split("_")[1]
            elif label in ("load_retire", "load_squash"):
                sn, = args
                assert not loads[sn].outcome
                loads[sn].outcome = label.split("_")[1]
            else:
                raise ValueError(f"Unknown trace event {label}")
    assert not active and all(x.outcome for x in loads.values())
    for launch in launches.values():
        assert len(launch.prior) + launch.pim_before == launch.before
    return launches, loads, admissions, bytes(legacy)


def conventional(ids, loads):
    return {sn for sn in ids if loads[sn].conventional}


def counts(prefix, ids, loads):
    selected = conventional(ids, loads)
    return {
        prefix: len(selected),
        prefix + "_retired": sum(loads[sn].outcome == "retire" for sn in selected),
        prefix + "_squashed": sum(loads[sn].outcome == "squash" for sn in selected),
    }


def region_row(name, start, end, launches, loads, admissions):
    group = [v for v in launches.values() if start <= v.start < end]
    before = [conventional(v.prior, loads) for v in group]
    sizes = [len(ids) for ids in before]
    arrivals = {sn for sn, tick in admissions.items() if start <= tick < end}
    return dict(region=name, launches=len(group),
                launches_with_prior=sum(bool(s) for s in before),
                prior_observations=sum(sizes),
                prior_mean=mean(sizes) if sizes else "",
                prior_min=min(sizes, default=""), prior_max=max(sizes, default=""),
                **counts("prior_distinct", set().union(*before), loads),
                launches_with_admissions=sum(bool(conventional(v.admitted, loads)) for v in group),
                **counts("inserted_while_resident", arrivals, loads),
                excluded_insertions=len(arrivals - conventional(arrivals, loads)))


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--evidence", type=Path, default=EVIDENCE)
    args = parser.parse_args()
    run, evidence = args.run, args.evidence
    original = evidence / "original"
    previous = evidence / "instrumented"
    stats = blocks(run / "stats.txt")
    assert stats == blocks(original / "stats.txt") == blocks(previous / "stats.txt")
    assert (run/"config.ini").read_bytes() == (original/"config.ini").read_bytes() == (previous/"config.ini").read_bytes()
    cfg = config(run / "config.ini")
    cpu = cfg["system.cpu"]
    assert cpu["numThreads"] == "1" and cpu["LQEntries"] == cpu["SQEntries"] == "32"
    period = int(cfg[cpu["clk_domain"]]["clock"])
    exit_tick = int(stats[-1]["finalTick"][0])
    exit_msg = f"Exiting @ tick {exit_tick} because m5_exit instruction encountered"
    assert all(exit_msg in (d/"run.log").read_text().splitlines() for d in (original, previous, run))
    launches, loads, admissions, legacy = collect(run/"overlap.trace")
    assert legacy == (previous/"pim-lq.trace").read_bytes()
    published = evidence.parent / "pim-lq-residencies.csv"
    with published.open() as stream:
        expected = {int(row["sequence"]): row for row in csv.DictReader(stream)}
    assert launches.keys() == expected.keys()
    for sn, v in launches.items():
        row = expected[sn]
        assert (v.start, v.end, v.outcome) == (int(row["insert_tick"]), int(row["remove_tick"]), row["outcome"])
        assert v.end - v.start == int(row["residence_cycles"]) * period

    regions = []
    for name, b in zip(SECTIONS, stats[:8]):
        end = int(b["finalTick"][0])
        regions.append((name, end - int(b["simTicks"][0]), end))
    per_launch = []
    for sn, v in launches.items():
        name = next((name for name, start, end in regions if start <= v.start < end), "outside layer")
        per_launch.append(dict(region=name, launch_sn=sn, launch_outcome=v.outcome,
                               insert_tick=v.start, remove_tick=v.end,
                               residence_cycles=(v.end-v.start)//period,
                               prior_lq_size=v.before, prior_pim=v.pim_before,
                               **counts("prior_conventional", v.prior, loads),
                               **counts("inserted_while_resident", v.admitted, loads)))
    regions.extend([("QKV + attention", regions[0][1], regions[1][2]),
                    ("decode layer", regions[0][1], regions[7][2]),
                    ("process including initialization", 0, exit_tick)])
    summary = [region_row(*r, launches, loads, admissions) for r in regions]
    write_csv(run / "overlap-by-launch.csv", per_launch)
    write_csv(run / "overlap-by-section.csv", summary)
    print("All 10 non-host stats dumps, config.ini and normal exit match both earlier runs.")
    print("The prior PimLQ event stream and all 29 launch lifetimes match the published evidence.")
    for row in summary:
        print(row["region"], row["launches"], row["launches_with_prior"], row["prior_observations"],
              row["prior_distinct"], row["prior_mean"], row["prior_min"], row["prior_max"],
              row["launches_with_admissions"], row["inserted_while_resident"],
              row["inserted_while_resident_retired"], row["inserted_while_resident_squashed"])


if __name__ == "__main__":
    main()
