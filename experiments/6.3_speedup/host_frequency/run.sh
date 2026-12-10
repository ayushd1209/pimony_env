#!/bin/bash
# skip: plumbing. Launch the four lower-frequency runs. Use the saved 3 GHz controls.
set -eu
source "$(dirname "$0")/../../common.sh"
P=configs/scratch/progs/gpt3
KEEP='PIMREG dump|CPU model:|vector FU:|vlen:'
for ghz in 1 2; do
  d=host_frequency/${ghz}GHz
  ENVS="PIMONY_HOST_CLOCK=${ghz}GHz"
  run "$d/gpt3_blas_scrub_o3" se_bert.py o3 "$P/gpt3_blas_scrub"
  run "$d/gpt3_scr64_o3" fs_bert.py o3 "$P/gpt3_scr64"
done
