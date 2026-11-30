/* Boot (skip: plumbing). gem5 starts here in M-mode: set gp and sp, give the PIM-done interrupt to S-mode,
 * drop to S-mode, run main, exit gem5. Same steps as GPT-3's _start (gpt3_scrub64.c:1242). */

    .section .text._start
    .globl _start
_start:
    .option push
    .option norelax                 /* or the assembler rewrites this into the gp-relative form it sets up */
    la    gp, __global_pointer$
    .option pop
    la    sp, _stack_top

    li    t0, (1 << 24)
    csrs  mideleg, t0               /* local interrupt 24 (PIM done) -> S-mode */
    li    t0, -1
    csrw  pmpaddr0, t0              /* S-mode is PMP-checked: grant everything */
    li    t0, 0x1f
    csrw  pmpcfg0, t0
    li    t0, (3 << 11)
    csrc  mstatus, t0
    li    t0, (1 << 11)
    csrs  mstatus, t0               /* MPP = S */
    la    t0, 1f
    csrw  mepc, t0
    mret                            /* continue at 1:, in S-mode */

1:  call  main
    li    a0, 0
    .word 0x4200007B                /* m5_exit */
2:  j     2b
