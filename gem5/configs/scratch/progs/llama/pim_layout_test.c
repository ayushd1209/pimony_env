/* Laptop check of pim_layout.h: every weight must sit at the byte PIMony's sequencer reads it from.
 * PIMony computes no values, so in gem5 a misplaced weight would go unnoticed; this is where it shows. */

#include <stdio.h>
#include <stdint.h>
#include "llama.h"
#include "pim_layout.h"

/* The hardware side, in bytes, built from the ini counts the way memory_system.cc:80-92 does. */
#define CH      4
#define BG      4
#define BANKS   4
#define RANKS   2
#define STREAMS (CH * BG * RANKS)              /* 32 */
static const uint64_t ch_s = 32, bg_s = ch_s * CH, col_s = bg_s * BG, bank_s = col_s * 64,
                      rank_s = bank_s * BANKS, row_s = rank_s * RANKS;

/* Byte the sequencer reads for weight k of output j, in a part whose w_base is base. */
static uint64_t seq_addr(uint64_t base, int j, int k)
{
    uint64_t cmd = j / BANKS, s = cmd % STREAMS, wave = cmd / STREAMS;   /* outputs of a command: :707 */
    uint64_t a = base + s % CH * ch_s + s / CH % BG * bg_s
               + s / (CH * BG) * rank_s + wave * row_s;                  /* GemvCmdAddr */
    return a + j % BANKS * bank_s + k / 16 * col_s + k % 16 * 2;         /* bank, column step, slot */
}

/* Byte D2GWRITE loads for input k into channel ch's buffer, in a part whose v_base is vbase (memory_system.cc:609). */
static uint64_t seq_vec_addr(uint64_t vbase, int ch, int k)
{
    return vbase + ch * ch_s + k / 16 * col_s + k % 16 * 2;              /* channel, column step, slot */
}

static int gemvs;
static double mib;

static int check(const char *name, int out, int in)
{
    uint64_t bytes = pim_matrix_elems(out, in) * 2, bad = 0;
    for (int p = 0; p < PIM_PARTS(in); p++) {
        uint64_t base = p * pim_part_elems(out) * 2;          /* part p's w_base, offset from the matrix */
        if (base % row_s) bad++;                              /* the sequencer's own entry check */
        for (int j = 0; j < out; j++)
            for (int k = 0; k < PIM_MAX_IN && p * PIM_MAX_IN + k < in; k++) {
                uint64_t at = pim_pos(out, j, p * PIM_MAX_IN + k) * 2;
                if (at != seq_addr(base, j, k) || at >= bytes) bad++;
            }
    }
    gemvs += PIM_PARTS(in);
    mib += bytes / 1048576.0;
    printf("%s %4d x %4d: %d pim.gemv, %5.1f MiB, %s\n", name, out, in, PIM_PARTS(in),
           bytes / 1048576.0, bad ? "MISPLACED" : "ok");
    return bad != 0;
}

/* The staged input: every copy of every element where its channel's D2GWRITE loads it. */
static int check_vec(int in)
{
    uint64_t bytes = PIM_VEC_ELEMS(in) * 2, bad = 0;
    for (int p = 0; p < PIM_PARTS(in); p++) {
        uint64_t vbase = pim_vec_pos(p * PIM_MAX_IN) * 2;     /* part p's v_base, offset from the buffer */
        if (vbase % bank_s) bad++;                            /* the sequencer's entry check */
        for (int k = 0; k < PIM_MAX_IN && p * PIM_MAX_IN + k < in; k++)
            for (int ch = 0; ch < CH; ch++) {
                uint64_t at = (pim_vec_pos(p * PIM_MAX_IN + k) + ch * PIM_S_CH) * 2;
                if (at != seq_vec_addr(vbase, ch, k) || at >= bytes) bad++;
            }
    }
    printf("x    %4d long: %d copies, %s\n", in, CH, bad ? "MISPLACED" : "ok");
    return bad != 0;
}

int main(void)
{
    int fail = check("wq", DIM, DIM) + check("wk", KV_DIM, DIM) + check("wv", KV_DIM, DIM)
             + check("wo", DIM, DIM) + check("w1", FFN, DIM) + check("w3", FFN, DIM)
             + check("w2", DIM, FFN) + check_vec(DIM) + check_vec(FFN);
    printf("total: %d pim.gemv, %.1f MiB -- %s\n", gemvs, mib,
           fail ? "FAIL" : "every weight and input where the sequencer reads it");
    return fail;
}
