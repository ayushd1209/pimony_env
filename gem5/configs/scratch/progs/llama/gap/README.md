# Cache-conflict A/B (2026-11-29)

The Llama PIM runs of 2026-11-29 (`m5out/llama_pim_<host>`) read W1's and W3's results back
from three 16 KB partial-result slabs. All three map to one set of the 16 KB 2-way L1, so the
read-back misses on every load. This folder tests that cause with one variable: a gap
between the slabs.

- `llama.h`, `llama_layer.c`, `backend_pim.c`, `pim_layout.h`, `m5.h`, `baremetal/`: the exact
  sources of those runs, from before the step-6 contract change. Rebuilt, they give the same
  loaded image as `../llama_pim`.
- `backend_pim_gap.c`: `backend_pim.c` plus a gap between the slabs. The gap is a data word
  (`pim_gap`), not code, so `llama_pim_gap` (64 B gap) and `llama_pim_gap0` (no gap) have
  identical instructions and differ in that one byte.

Build on the host, from this folder:

```
F="-O3 -march=rv64gcv_zfh -mabi=lp64d -mcmodel=medany -fno-math-errno -fassociative-math -fno-signed-zeros -fno-trapping-math -Wall -nostdlib -nostartfiles -Wl,--no-warn-rwx-segments -Ibaremetal -T baremetal/link.ld"
O="baremetal/start.S baremetal/main.c baremetal/libc.c baremetal/libm.c llama_layer.c"
L="../../gpt3/sgemv_n.o ../../gpt3/sgemv_t.o -lgcc"
riscv64-unknown-elf-gcc $F -o llama_pim_gap $O backend_pim_gap.c $L
riscv64-unknown-elf-gcc $F -DPIM_GAP=0 -o llama_pim_gap0 $O backend_pim_gap.c $L
```

Check that the two differ in exactly one byte (prints one line ending `40 0`, octal 32 and 0):

```
for b in llama_pim_gap llama_pim_gap0; do riscv64-unknown-elf-objcopy -O binary $b $b.img; done; cmp -l llama_pim_gap.img llama_pim_gap0.img; rm *.img
```

Runs: `experiments/llama_gap/run.sh` (6 runs: gap and gap0 on minor, o3, o3v61).
