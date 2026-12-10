#!/usr/bin/env bash
# skip: plumbing. Starts gem5 runs of the RUN/bin binaries in gem5-container, in the background.
# Usage: run.sh RUN_DIR NAME:CPU:VARIANT:TRACE ...     e.g. run.sh results/full o3_v0:o3:v0:1 minor_nfd:minor:nfd:0
#   TRACE=1 adds a gzipped ROI trace (Exec,Cache,PseudoInst,DRAMsim3; +MinorMem on Minor) from
#   DBG_START_O3 / DBG_START_MINOR (ticks). DRY=1 prints the commands. Existing case folders are skipped.
# Each case runs in its own folder (symlinks configs/ and ext/), so config.ini keeps the thesis runs'
# relative paths and PIMony's dramsim3.txt lands there, not in gem5/. The simulator is a pinned copy
# (RUN/sim), so every case of a run uses the same gem5.opt and libdramsim3.so.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
GEM5=$(cd "$HERE/../../.." && pwd)
RUN=$(cd "${1:?usage: run.sh RUN_DIR CASE...}" && pwd); shift
[[ "$RUN" == "$GEM5"/* ]] || { echo "RUN_DIR must be inside $GEM5" >&2; exit 1; }
IN=/home/pimony/gem5${RUN#"$GEM5"}                  # the same folder inside gem5-container
FILTER='CPU model|vector FU|mem_config|pim_reg_latency|workload|vlen|Beginning|layer|out\[0|checksum|PIM State|Exiting|panic|fatal|egmentation'
FLAGS_O3=Exec,Cache,PseudoInst,DRAMsim3
FLAGS_MINOR=Exec,Cache,PseudoInst,DRAMsim3,MinorMem

if [[ ! -e "$RUN/sim/gem5.opt" && "${DRY:-0}" != 1 ]]; then        # pin the simulator once per run
  mkdir -p "$RUN/sim"
  cp "$GEM5/build/RISCV/gem5.opt" "$GEM5/ext/dramsim3/PIMony/libdramsim3.so" "$RUN/sim/"
  ( cd "$GEM5" && sha256sum build/RISCV/gem5.opt ext/dramsim3/PIMony/libdramsim3.so configs/pimony/fs_bert.py \
      configs/pimony/pimony_mem.json ext/dramsim3/PIMony/configs/model_configs/gpt3-2.7B_single_layer.json ) > "$RUN/sim/source_sha256.txt"
  ( cd "$RUN/sim" && sha256sum gem5.opt libdramsim3.so ) > "$RUN/sim/pinned_sha256.txt"
  git -C "$GEM5" rev-parse HEAD > "$RUN/sim/git_head.txt"
  git -C "$GEM5" status --short -- src ext/dramsim3 configs/pimony > "$RUN/sim/git_status_sim_sources.txt"
  docker image inspect gem5_env:latest --format '{{.Id}}' > "$RUN/sim/container_image.txt"
fi

for spec in "$@"; do
  IFS=: read -r name cpu variant trace <<< "$spec"
  d="$RUN/$name"; bin="$IN/bin/gpt3_cmo_$variant"
  [[ -e "$d" ]] && { echo "skip $name (exists)"; continue; }
  [[ -f "$RUN/bin/gpt3_cmo_$variant" ]] || { echo "missing $RUN/bin/gpt3_cmo_$variant" >&2; exit 1; }
  dbg=""
  if [[ "$trace" == 1 ]]; then
    if [[ "$cpu" == o3 ]]; then start=${DBG_START_O3:?set DBG_START_O3}; fl=$FLAGS_O3; else start=${DBG_START_MINOR:?set DBG_START_MINOR}; fl=$FLAGS_MINOR; fi
    dbg="--debug-flags=$fl --debug-start=$start --debug-file=debug.log.gz"
  fi
  sim="LD_LIBRARY_PATH=$IN/sim $IN/sim/gem5.opt $dbg -d . configs/pimony/fs_bert.py $cpu $bin"
  cmd="cd $IN/$name && $sim 2>&1 | grep -a -E '$FILTER' > run.log; echo \${PIPESTATUS[0]} > exit_code.txt"
  if [[ "${DRY:-0}" == 1 ]]; then echo "$cmd"; continue; fi
  mkdir "$d"; ln -sr "$GEM5/configs" "$d/configs"; ln -sr "$GEM5/ext" "$d/ext"   # relative: valid in the container too
  echo "$sim" > "$d/command.txt"; date -u +%FT%TZ > "$d/started_utc.txt"
  docker exec -d --user "$(id -u):$(id -g)" gem5-container bash -c "$cmd"
  echo "started $name"
done
