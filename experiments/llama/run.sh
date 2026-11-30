#!/bin/bash
# skip: plumbing. Llama 3.2-3B decode layer, final code (v3): OpenBLAS vs pim.gemv on o3 and minor (as 6.3),
# all attention heads on PIM (as 6.6) and pim.dispatch (as 6.4) on o3. Build the programs first: README.md.
# Usage: experiments/llama/run.sh [OUT]   OUT, DRY=1 and skipping: see ../common.sh
set -eu
source "$(dirname "$0")/../common.sh"
P=configs/scratch/progs/llama
MAC='[|] MAC [|]'  # the dispatch run keeps its MAC lines: commands PIM received, engine gaps

for h in o3 minor; do
  run llama_blas_v3_$h se_bert.py $h $P/llama_blas                  # CPU baseline
  KEEP=error run llama_pim_v3_$h fs_bert.py $h $P/llama_pim         # pim.gemv; error: a failed entry check
done
KEEP=error run llama_pim_v3_g8_o3 fs_bert.py o3 $P/llama_pim_g8     # all 8 K/V groups' attention on PIM
KEEP="error|$MAC" run llama_disp_v3_o3 fs_bert.py o3 $P/llama_disp  # pim.dispatch, 32 commands then wait
