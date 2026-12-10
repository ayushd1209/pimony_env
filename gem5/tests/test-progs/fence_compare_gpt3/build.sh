#!/usr/bin/env bash
# skip: plumbing. Builds the GPT-3 fence-variant binaries into RUN/bin and checks them.
# Usage: build.sh RUN_DIR            full size, recipe of gpt3_scr64 (gpt3_lab_notes.md, 2026-10-28)
#        PAD=1 build.sh RUN_DIR      layout control: v0 v1 v2 with -DCMO_PAD (same code addresses in all three)
#        EXTRA='-DHIDDEN=320 -DHEADS=4 -DFFN=1280' build.sh RUN_DIR   tiny smoke-test build (no identity checks)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
GEM5=$(cd "$HERE/../../.." && pwd)
PROGS=$GEM5/configs/scratch/progs/gpt3
RUN=${1:?usage: build.sh RUN_DIR}
EXTRA=${EXTRA:-}
CC=${RISCV_CC:-riscv64-unknown-elf-gcc}
[[ ! -e "$RUN/bin" ]] || { echo "refusing to overwrite $RUN/bin" >&2; exit 1; }
mkdir -p "$RUN/bin" "$RUN/source" "$RUN/checks"

B="-O3 -march=rv64gcv_zfh -mabi=lp64d -mcmodel=medany -fno-math-errno -fassociative-math -fno-signed-zeros -fno-trapping-math -DFREESTANDING -DNO_IO -DBAREMETAL -DPIM_LAYOUT -DPIM_GEMV -DPHASE_STATS -nostdlib -nostartfiles -T $PROGS/gpt3_bm.ld -DCACHE_SCRUB"
K="$PROGS/sgemv_n.o $PROGS/sgemv_t.o -lgcc"
declare -A FLAGS=([v0]="-DCMO_VARIANT=0" [v1]="-DCMO_VARIANT=1" [v2]="-DCMO_VARIANT=2"
                  [nf]="-DNO_PIM_FENCE" [nfd]="-DNO_PIM_FENCE_DATA")
VARS="v0 v1 v2 nf nfd"
if [[ "${PAD:-0}" == 1 ]]; then VARS="v0 v1 v2"; EXTRA="$EXTRA -DCMO_PAD"; fi
cp "$HERE"/{gpt3_cmo.c,build.sh,run.sh} "$PROGS/gpt3_bm.ld" "$RUN/source/"   # analyze.py snapshots itself
diff -u "$PROGS/gpt3_scrub64.c" "$HERE/gpt3_cmo.c" > "$RUN/source/gpt3_cmo_vs_gpt3_scrub64.patch" || true
"$CC" --version | head -1 > "$RUN/source/compiler.txt"
for v in $VARS; do
  out="$RUN/bin/gpt3_cmo_$v"
  cmd="$CC $B $EXTRA ${FLAGS[$v]} -o $out $HERE/gpt3_cmo.c $K"
  echo "$cmd" >> "$RUN/source/compile_commands.txt"
  $cmd 2>&1 | grep -v 'LOAD segment with RWX' || true
  riscv64-unknown-elf-objdump -d "$out" > "$out.disasm"
  riscv64-unknown-elf-nm -n "$out" > "$out.nm"
  riscv64-unknown-elf-size -A "$out" > "$out.size"
done

# --- checks -> RUN/checks/build_checks.txt ---
{
  echo "static instruction words (objdump): pim.fence.cl pim.fence.inv cbo.clean cbo.inval fence"
  for v in $VARS; do
    d="$RUN/bin/gpt3_cmo_$v.disasm"
    printf "%-4s %3d %3d %3d %3d %3d\n" $v $(grep -cE '\s0005100b\s' "$d") $(grep -cE '\s0005200b\s' "$d") \
      $(grep -cE '\s0015200f\s' "$d") $(grep -cE '\s0005200f\s' "$d") $(grep -cE '\s0ff0000f\s' "$d")
  done
  echo; echo "data-symbol address differences vs v0 (nm, data/bss/rodata symbols):"
  ds() { awk '$2 ~ /^[bBdDrRsSgG]$/ {print $1, $3}' "$1" | sort -k2; }
  for v in ${VARS#v0 }; do printf "%-4s %d\n" $v $(diff <(ds "$RUN/bin/gpt3_cmo_v0.nm") <(ds "$RUN/bin/gpt3_cmo_$v.nm") | grep -c '^[<>]' || true); done
  echo; echo "section layout:"; for v in $VARS; do printf "%-4s " $v; awk '$1 ~ /^\.(text|rodata|data|sdata|sbss|bss)$/ {printf "%s %s@0x%x  ", $1, $2, $3}' "$RUN/bin/gpt3_cmo_$v.size"; echo; done
  if [[ "${PAD:-0}" == 1 ]]; then
    echo; echo "PAD: instructions at differing addresses between variants (expected: only CMO/fence/nop words):"
    words() { awk -F'\t' '/^ *[0-9a-f]+:/ {print $1, $2}' "$RUN/bin/gpt3_cmo_$1.disasm"; }
    for v in v1 v2; do
      printf "v0 vs %s: %s differing words, other than 0005100b/0005200b/0015200f/0005200f/0ff0000f/00000013: %s\n" $v \
        "$(diff <(words v0) <(words $v) | grep -c '^<')" \
        "$(diff <(words v0) <(words $v) | grep '^[<>]' | grep -vcE '(0005100b|0005200b|0015200f|0005200f|0ff0000f|00000013)\s*$')"
    done
  elif [[ -z "$EXTRA" ]]; then
    echo; echo "loaded image (objcopy -O binary) vs the existing programs in $PROGS:"
    for p in "v0 gpt3_scr64" "nf gpt3_scr64_nf" "nfd gpt3_scr64_nfd"; do
      set -- $p
      riscv64-unknown-elf-objcopy -O binary "$RUN/bin/gpt3_cmo_$1" "$RUN/checks/$1.img"
      riscv64-unknown-elf-objcopy -O binary "$PROGS/$2" "$RUN/checks/$2.img"
      if cmp -s "$RUN/checks/$1.img" "$RUN/checks/$2.img"; then echo "$1 == $2: IDENTICAL"; else echo "$1 != $2: DIFFERENT"; fi
      rm -f "$RUN/checks/$1.img" "$RUN/checks/$2.img"
    done
  fi
} | tee "$RUN/checks/build_checks.txt"
sha256sum $(for v in $VARS; do echo "$RUN/bin/gpt3_cmo_$v"; done) "$HERE/gpt3_cmo.c" "$PROGS"/{gpt3_scrub64.c,gpt3_bm.ld,sgemv_n.o,sgemv_t.o} > "$RUN/source/sha256.txt"
