# Llama 3.2-3B decode layer (after the thesis)

One Llama 3.2-3B-Instruct decoder layer: batch 1, one new token, 256 cached tokens, FP16 weights.
Three measurements, each by the method of the thesis section named:

| Measurement | Method | Runs | Output |
|---|---|---|---|
| Speedup, OpenBLAS vs `pim.gemv`, O3 and Minor | 6.3, Table 6.2: matmul sections 1, 3, 5, 7; cycles = simTicks / 333 | `llama_blas_v3_<host>`, `llama_pim_v3_<host>` | `speedup.csv` |
| All attention heads on PIM, O3 | 6.6: the whole layer (sections 1-8), 0 vs all 8 K/V groups on PIM | `llama_pim_v3_o3`, `llama_pim_v3_g8_o3` | `heads.csv`, `heads_sections.csv`; `gqa.py` vs GPT-3 |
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

4. **Why heads on PIM gain less than in GPT-3**: attention only, Llama's runs next to the 6.6 GPT-3 runs
   (`gpt3_hs2_n0_o3`, `gpt3_hs2_n32_o3`).
   ```
   python3 experiments/llama/gqa.py
   ```

## Expected result

Runs of 2026-11-30, `llama_disp_v3_o3` of 2026-12-02 (the first was stopped to finish Minor sooner). `parse.py`:

```
  o3     OpenBLAS   32,109,515   pim.gemv  1,940,081   speedup  16.55x
  minor  OpenBLAS   72,259,384   pim.gemv  3,378,353   speedup  21.39x

  0 groups  layer  3,151,541  attention  1,175,813  asleep 1,135,718 (attention         0)  CPU L2 misses 8,067
  8 groups  layer  2,788,595  attention    802,200  asleep 1,238,982 (attention    85,254)  CPU L2 misses 4,329
  8 groups vs 0: attention -31.8%, layer -11.5%

  pim.gemv       1,940,081  asleep 1,135,719  awake   804,362  waits     26
  pim.dispatch   3,278,589  asleep   921,686  awake 2,356,903  waits    768  MACs sent 24,576
  pim.dispatch / pim.gemv: 1.69x
  engines: 32   MACs per engine: 768-768   paused+resumed: 0
  smallest gap, previous MAC last started -> next MAC arrives: 637 DRAM clk
```

All checks as predicted; Minor's section-5 L1 read misses 1,559. GPT-3 in the thesis (Table 6.3): `pim.dispatch`
1.80x slower than `pim.gemv`, smallest engine gap 599 DRAM clk.

The DATE submission (2026-11-30) quotes 16.6x (O3) and 20.8x (Minor). The 20.8x is the earlier code with the
result gap (`../llama_gap`), sent before the final Minor run finished; the final code gives 21.4x.

`gqa.py`:

```
       heads on  attention  % layer awake/head L2 misses DRAM rd KiB
GPT-3  CPU       1,934,445    53.8%     60,451    61,145       5,439
GPT-3  PIM       1,073,518    39.4%     30,564     2,317         173
Llama  CPU       1,175,813    37.3%     48,992    27,477       2,527
Llama  PIM         802,200    28.8%     29,873     1,107          80
```

Two causes, each about half of the gap (layer -24.2% for GPT-3, -11.5% for Llama):

- Attention is a smaller part of Llama's layer: 37.3% vs 53.8%. With GPT-3's attention gain it would still
  gain only 16.6%.
- Attention itself gains less (-31.8% vs -44.5%) because of grouped-query attention. On the CPU, a group's
  3 q heads run back to back on one K/V, read from DRAM about once (2,527 KiB, the FP32 cache is
  2,056 KiB): 49.0k cycles per q head against GPT-3's 60.5k, although Llama's heads are larger (128 vs 80).
  On PIM, both models cost ~30k CPU cycles per q head: staging q and p, fences, read-back, softmax. The CPU
  sleeps only ~1,800 cycles per `pim.gemv`, so K/V reads are not the cost there, and sharing K/V across
  a group's q heads would not help.

## Earlier runs

The runs of 2026-11-28/29 (`llama_blas_v2_<host>`, `llama_pim_<host>`, on minor, o3, o3v61) used earlier
code and are superseded: 16.03x / 14.84x / 17.68x. Since then the backend owns the K/V cache (so attention
heads can go on PIM), the softmax has no branches on values, and `pim.gemv`'s result slabs sit 64 B apart.
That gap is measured on the earlier code in `../llama_gap`.
