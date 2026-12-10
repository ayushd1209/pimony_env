#!/usr/bin/env bash
# Inside the Figure 6.1 container. /inputs and /refs are read-only.
set -euo pipefail
ulimit -c 0
cd /home/pimony/gem5
exec > /results/driver.log 2>&1
trap 'rc=$?; echo "$rc" > /results/driver.exit' EXIT
sha256sum --check /inputs/files.sha256
build_variant() {
    local variant=$1
    mkdir -p "/results/$variant"
    echo "Building $variant"
    if ! scons -j6 build/RISCV/gem5.opt > "/results/$variant/build.log" 2>&1; then
        echo "Retrying the build with reduced concurrency"
        scons -j2 build/RISCV/gem5.opt >> "/results/$variant/build.log" 2>&1
    fi
    sha256sum build/RISCV/gem5.opt > "/results/$variant/simulator.sha256"
}
cmp src/arch/riscv/regs/vector.hh /inputs/vector-stock.hh
build_variant upstream
# Allow the analysis to be installed while the initial binary is compiling.
while [[ ! -f /results/.analysis-ready ]]; do sleep 5; done
rc=0
python3 -B /analysis/sweep.py upstream || rc=$?
if [[ "$rc" == 20 ]]; then
    echo "Running the non-PIM RVV compatibility control. The upstream results stay separate."
    cp /inputs/vector-matched.hh src/arch/riscv/regs/vector.hh
    build_variant upstream_o3_rvv_fix
    python3 -B /analysis/sweep.py upstream_o3_rvv_fix
elif [[ "$rc" != 0 ]]; then
    exit "$rc"
fi
