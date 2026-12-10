#!/bin/bash
# skip: plumbing. Llama 3.2-3B decode layer, final code (v3): OpenBLAS vs pim.gemv on o3, minor and o3v61 (as 6.3),
# all attention heads on PIM (as 6.6), pim.dispatch (as 6.4) on o3, fence-cost controls (as 6.5). Build first: README.md.
# Usage: experiments/llama/run.sh [OUT]   OUT, DRY=1 and skipping: see ../common.sh
set -eu
source "$(dirname "$0")/../common.sh"
P=configs/scratch/progs/llama
MAC='[|] MAC [|]'  # the dispatch run keeps its MAC lines: commands PIM received, engine gaps

for h in o3 minor o3v61; do
  case $h in
    o3v61) c=o3; v="6 1" ;;  # O3 with Minor's vector unit: 6-cycle latency, 1 unit
    *)     c=$h; v="" ;;
  esac
  run llama_blas_v3_$h se_bert.py $c $P/llama_blas $v               # CPU baseline
  KEEP=error run llama_pim_v3_$h fs_bert.py $c $P/llama_pim $v      # pim.gemv; error: a failed entry check
done
KEEP=error run llama_pim_v3_g8_o3 fs_bert.py o3 $P/llama_pim_g8     # all 8 K/V groups' attention on PIM
KEEP="error|$MAC" run llama_disp_v3_o3 fs_bert.py o3 $P/llama_disp  # pim.dispatch, 32 commands then wait
KEEP="error|$MAC" run llama_disp_v3_w1_o3 fs_bert.py o3 $P/llama_disp_w1    # pim.dispatch, 1 command then wait
KEEP=error run llama_pim_v3_nf_o3 fs_bert.py o3 $P/llama_pim_nf             # fence-cost control: no fences
KEEP=error run llama_pim_v3_nfd_o3 fs_bert.py o3 $P/llama_pim_nfd           # keeps the descriptor cleans
KEEP=error run llama_pim_v3_nfd_minor fs_bert.py minor $P/llama_pim_nfd     # Minor's control: no descriptor clean aborts
