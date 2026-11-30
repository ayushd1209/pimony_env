# Llama 3.2-3B decode layer (after the thesis)

One Llama 3.2-3B-Instruct decoder layer: batch 1, one new token, 256 cached tokens, FP16 weights.
Three measurements, each by the method of the thesis section named:

| Measurement | Method | Runs | Output |
|---|---|---|---|
| Speedup, OpenBLAS vs `pim.gemv`, O3 and Minor | 6.3, Table 6.2: matmul sections 1, 3, 5, 7; cycles = simTicks / 333 | `llama_blas_v3_<host>`, `llama_pim_v3_<host>` | `speedup.csv` |
| All attention heads on PIM, O3 | 6.6: the whole layer (sections 1-8), 0 vs all 8 K/V groups on PIM | `llama_pim_v3_o3`, `llama_pim_v3_g8_o3` | `heads.csv`, `heads_sections.csv` |
| `pim.gemv` vs `pim.dispatch`, 32 commands then wait, O3 | 6.4, Table 6.3: matmul sections, the same MAC commands issued two ways | `llama_pim_v3_o3`, `llama_disp_v3_o3` | `dispatch.csv` |

Hosts as in 6.3: `o3` = O3CPU (default), `minor` = MinorCPU.

Programs, in `gem5/configs/scratch/progs/llama/`: one layer (`llama_layer.c`) and three backends.

| Program | Backend | Config |
|---|---|---|
| `llama_blas` | `backend_blas.c`: OpenBLAS, FP16 weights | `se_bert.py` |
| `llama_pim` | `backend_pim.c`: the matvecs by `pim.gemv`, attention on the CPU | `fs_bert.py` |
| `llama_pim_g8` | `backend_pim.c` with `-DPIM_KV_GROUPS=8`: all K/V groups' attention on PIM as well | `fs_bert.py` |
| `llama_disp` | `backend_dispatch.c`: the matvecs' MAC commands sent by `pim.dispatch` | `fs_bert.py` |

`llama_pim` and `llama_pim_g8` differ in one byte, the group count, so the heads comparison has one variable.

## Steps

Run from the repo root.

1. **Build.** The PIM programs with the host's bare-metal compiler, the baseline with the container's
   (OpenBLAS lives there):
   ```
   cd gem5/configs/scratch/progs/llama
   F="-O3 -march=rv64gcv_zfh -mabi=lp64d -mcmodel=medany -fno-math-errno -fassociative-math -fno-signed-zeros -fno-trapping-math -Wall -nostdlib -nostartfiles -Wl,--no-warn-rwx-segments -Ibaremetal -T baremetal/link.ld"
   O="baremetal/start.S baremetal/main.c baremetal/libc.c baremetal/libm.c llama_layer.c"
   L="../gpt3/sgemv_n.o ../gpt3/sgemv_t.o -lgcc"
   riscv64-unknown-elf-gcc $F -o llama_pim $O backend_pim.c $L
   riscv64-unknown-elf-gcc $F -DPIM_KV_GROUPS=8 -o llama_pim_g8 $O backend_pim.c $L
   riscv64-unknown-elf-gcc $F -o llama_disp $O backend_dispatch.c $L
   docker exec -w /home/pimony/gem5/configs/scratch/progs/llama gem5-container sh -c '/opt/riscv/bin/riscv64-unknown-linux-gnu-gcc -O3 -march=rv64gcv_zfh -mabi=lp64d -mcmodel=medany -static -Wall -fno-math-errno -fassociative-math -fno-signed-zeros -fno-trapping-math -I/opt/openblas-zvl256b/include -o llama_blas llama_layer.c main.c backend_blas.c /opt/openblas-zvl256b/lib/libopenblas.a -lm'
   cd -
   ```

2. **Run** the 6 simulations. They start in the background inside `gem5-container`; side by side they
   take 4 to 5 hours, the Minor PIM run the longest. A run folder that already exists is skipped,
   never overwritten, so give a new output folder for a fresh copy:
   ```
   experiments/llama/run.sh m5out/rerun
   ```
   `DRY=1` in front prints the commands without starting anything.

3. **Numbers**: prints the three tables and the checks, and writes each table's CSV next to this file
   once its runs have finished (10 stats blocks each).
   ```
   python3 experiments/llama/parse.py m5out/rerun
   ```
   Without an argument it reads the runs in `gem5/m5out`.

The checks: every run ended by `m5_exit` (the baseline, an SE run, by its last thread exiting), and each
PIM run did exactly the predicted work. `pim.wait` sleeps per matmul section 9 / 3 / 6 / 8 (26 `pim.gemv`),
2,202 cleans and 3,072 invalidates; 8 groups on PIM add 48 sleeps, 1,824 cleans and 312 invalidates in
attention; `pim.dispatch` sleeps 120 / 72 / 384 / 192 times (24,576 commands, 32 per wait), with the
2,176 input cleans and no invalidates. Minor's L1 read misses in section 5 show the result gap at work.

The output values are not a check. The Minor baseline prints checksum -16.101431; O3 prints wrong values
(gem5's O3 `vfredusum` race) with the same matmul instructions as Minor, so its times stand. The PIM runs
print nothing: PIMony computes no values.

## Earlier runs

The runs of 2026-11-28/29 (`llama_blas_v2_<host>`, `llama_pim_<host>`, on minor, o3, o3v61) used earlier
code and are superseded: 16.03x / 14.84x / 17.68x. Since then the backend owns the K/V cache (so attention
heads can go on PIM), the softmax has no branches on values, and `pim.gemv`'s result slabs sit 64 B apart.
That gap is measured on the earlier code in `../llama_gap`.
