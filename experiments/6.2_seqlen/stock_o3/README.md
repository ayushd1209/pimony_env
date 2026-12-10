# Stock O3 control for Figure 6.1

The seven cases are the original CPU-only OpenBLAS ELFs for decode (one new
token with 256 cached) and prefill (4, 16, 64, 128, 256, 512 tokens). The
experiment uses the October Figure 6.1 setup at `d115919d`. The first
baseline replaces the complete `src/cpu` and `src/arch` trees with the
official gem5 v25.1.0.1 versions at `c8222cc6`. The code was compared
file-by-file against the upstream checkout before compilation. The original
PIMony memory controller, DRAM library, cache configuration, simulator clock
and SE script are retained. The CPU has no custom PIM instructions.

There is one independent RISC-V vector difference with the original thesis
CPU. Upstream has eight internal vector scratch registers. The thesis model
uses 64 to support segmented OpenBLAS vector operations. If a stock case
fails functionally, or if a verified stock run differs in measured read count
or cycles, the driver runs a second, separately labelled seven-case comparison.
It restores only the thesis version of `src/arch/riscv/regs/vector.hh`.
Both baseline variants use the exact upstream O3 pipeline. A fully upstream
failure has no numeric chart point. A difference involving the stock scratch
register count cannot be assigned solely to the PIM extension.

Raw and derived outputs are under `m5out/fig6_1_stock_o3/results/` at the
workspace root. Each variant has its own `comparison.csv`, build log, binary
hash and per-case directories. The table updates after each case. Only
`verified` rows contain baseline measurements. The overlay SVG is emitted
after all seven cases for that variant verify. The ring and filled markers
remain visible when series coincide. Source and workload hashes are in
`m5out/fig6_1_stock_o3/inputs/`.

The verifier compares each generated config.ini byte-for-byte, confirms a
normal exit at the final stats tick, checks the output vector and checksum,
and compares architectural instructions and micro-ops in each of ROI dumps
1–9. A tick or cycle difference between CPUs is allowed. As in Figure 6.1,
DRAM bytes read are 64 times the summed memory-bus ReadSharedReq count.
The numerator is 78,643,200 MACs per token plus 2 × 2,560 × S² attention MACs
for prefill, or 2 × 2,560 × 257 for decode. Percent changes use the modified
O3 value as the denominator. The excluded tenth dump is post-ROI.
