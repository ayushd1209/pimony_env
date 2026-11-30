#!/bin/bash
# skip: plumbing. Cache-conflict A/B: llama_pim_gap (64 B between result slabs) vs llama_pim_gap0 (same code, no gap) on minor, o3, o3v61.
# Usage: experiments/llama_gap/run.sh [OUT]   OUT, DRY=1 and skipping: see ../common.sh
set -eu
source "$(dirname "$0")/../common.sh"
P=configs/scratch/progs/llama/gap

for h in minor o3 o3v61; do
  case $h in
    minor) c=minor; v="" ;;
    o3)    c=o3;    v="" ;;
    o3v61) c=o3;    v="6 1" ;;  # O3 with Minor's vector unit: 6-cycle latency, 1 unit
  esac
  for g in gap gap0; do
    KEEP=error run llama_pim_${g}_$h fs_bert.py $c $P/llama_pim_$g $v   # error: a failed pim.gemv entry check
  done
done
