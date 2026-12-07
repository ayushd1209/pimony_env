#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
base=ed427c0e093e86da759ce1e3276ba27039dec89e
evidence=$here/evidence
export PYTHONDONTWRITEBYTECODE=1

check_run() {
    local run=$1 dest=$2
    mkdir -p "$dest"
    python3 "$here/pim_lq.py" --run "$run" --reference "$evidence/original" \
        --output-dir "$dest" > "$dest/verification.log"
    for artifact in verification.log pim-lq-residencies.csv pim-lq-summary.csv; do
        cmp "$here/$artifact" "$dest/$artifact"
    done
    cat "$dest/verification.log"
}

case "${1:-verify}" in
verify)
    [[ $# -le 1 ]]
    scratch=$(mktemp -d)
    trap 'rm -rf -- "$scratch"' EXIT
    mkdir "$scratch/source" "$scratch/inputs"
    git -C "$repo" archive "$base" gem5/src/cpu/o3 | tar -x -C "$scratch/source"
    (cd "$scratch/source" && patch -s -p1 < "$evidence/pim-lq-f2.patch")
    while read -r path; do
        cmp "$scratch/source/$path" "$repo/$path"
    done < <(awk '$1 == "+++" {print substr($2, 3)}' "$evidence/pim-lq-f2.patch")
    python3 "$here/test_pim_lq.py"
    check_run "$evidence/instrumented" "$scratch/calculated"

    tar -xzf "$evidence/comparison-inputs.tar.gz" -C "$scratch/inputs"
    ln -s "$evidence/original" "$scratch/inputs/gpt3_att_o3_f2"
    python3 "$here/lsq_pimony_table.py" "$scratch/inputs" "$scratch/lsq_comparison.csv"
    cmp "$here/lsq_comparison.csv" "$scratch/lsq_comparison.csv"
    echo "Verified the source patch, both launch CSVs, verification log and historical comparison."
    ;;
replay)
    if [[ $# != 2 || -e $2 ]]; then
        echo "Usage: $0 replay NEW_WORKTREE_DIRECTORY" >&2
        exit 2
    fi
    work=$(realpath -m -- "$2")
    git -C "$repo" worktree add --detach "$work" "$base"
    git -C "$work" apply "$evidence/pim-lq-f2.patch"
    git -C "$work" submodule update --init --recursive
    cd "$work/gem5"
    pim=$PWD/ext/dramsim3/PIMony
    jobs=${JOBS:-6}
    # The measured run reused a built library. A source build need not
    # produce byte-identical machine code across compiler versions.
    if [[ -n ${PIMONY_LIBRARY:-} ]]; then
        cp -- "$PIMONY_LIBRARY" "$pim/libdramsim3.so"
        awk '/^[0-9a-f]+ ext\/.*libdramsim3\.so$/ {print}' \
            "$evidence/provenance.txt" | sha256sum --check
    else
        mkdir -p "$pim/build"
        (cd "$pim/build" && conan install .. -s build_type=Release --build=missing)
        cmake -S "$pim" -B "$pim/build" -DCMAKE_BUILD_TYPE=Release
        cmake --build "$pim/build" --target dramsim3 --parallel "$jobs"
    fi
    awk '/^[0-9a-f]+ / && !/libdramsim3\.so$/ {print}' \
        "$evidence/provenance.txt" | sha256sum --check
    out=m5out/gpt3_att_o3_f2_lq
    mkdir -p "$out"
    scons -j"$jobs" build/RISCV/gem5.opt
    build/RISCV/gem5.opt --debug-help > "$out/debug-flags.txt"
    grep -q 'PimLQ' "$out/debug-flags.txt"
    build/RISCV/gem5.opt -d "$out" --debug-flags=PimLQ --debug-file=pim-lq.trace \
        configs/pimony/fs_bert.py o3 configs/scratch/progs/gpt3/gpt3_att 2>&1 | \
        grep --line-buffered -aE 'gem5 version|Beginning|Exiting|warn:|panic:|fatal:|error:|mem_config:|workload:' > "$out/run.log"
    check_run "$out" "$out"
    ;;
*)
    echo "Usage: $0 [verify | replay NEW_WORKTREE_DIRECTORY]" >&2
    exit 2
    ;;
esac
