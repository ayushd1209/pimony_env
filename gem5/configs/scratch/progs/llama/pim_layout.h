/* Where each FP16 weight and input goes so PIM's MAC units find it: address math only, no instructions.
 * Shared by backend_pim.c and pim_layout_test.c; the placement of gpt3_scrub64.c:256-325. */
#ifndef PIM_LAYOUT_H
#define PIM_LAYOUT_H

#include <stdint.h>

/* LPDDR5X_12Gb_x16_8533_pimony.ini: 4 channels x 2 ranks x 4 bankgroups x 4 banks, 2 KB rows */
#define PIM_UNITS     128                      /* one MAC unit per bank */
#define PIM_PER_STEP  16                       /* FP16 per 32 B column step */
#define PIM_MAX_IN    1024                     /* one row = 64 steps: the longest dot one pim.gemv does */

/* Address fields, low to high = rorabacobgch; strides in FP16 elements */
#define PIM_S_CH      16                       /*  32 B */
#define PIM_S_BG      64                       /* 128 B */
#define PIM_S_STEP    256                      /* 512 B */
#define PIM_S_BANK    16384                    /*  32 KB */
#define PIM_S_RANK    65536                    /* 128 KB */
#define PIM_S_ROW     131072                   /* 256 KB: the same row in all 128 banks */

#define PIM_PARTS(in)  (((in) + PIM_MAX_IN - 1) / PIM_MAX_IN)   /* pim.gemv per matvec */
#define PIM_WAVES(out) (((out) + PIM_UNITS - 1) / PIM_UNITS)    /* rows per part */

/* Elements in one part; part p starts p times this far into the matrix. */
static inline uint64_t pim_part_elems(int out) { return (uint64_t)PIM_WAVES(out) * PIM_S_ROW; }

/* Elements in the whole matrix. */
static inline uint64_t pim_matrix_elems(int out, int in) { return PIM_PARTS(in) * pim_part_elems(out); }

/* Weight i of output j. Output -> bank j%4, stream j%128/4, row j/128; input -> part, step, slot. */
static inline uint64_t pim_pos(int out, int j, int i)
{
    int k = i % PIM_MAX_IN;                    /* position inside its part */
    int stream = j % PIM_UNITS / 4;            /* 32 streams = channel x bankgroup x rank */
    return (uint64_t)(i / PIM_MAX_IN) * pim_part_elems(out)
         + (uint64_t)(stream % 4)       * PIM_S_CH
         + (uint64_t)(stream / 4 % 4)   * PIM_S_BG
         + (uint64_t)(stream / 16)      * PIM_S_RANK
         + (uint64_t)(j % 4)            * PIM_S_BANK
         + (uint64_t)(j / PIM_UNITS)    * PIM_S_ROW
         + (uint64_t)(k / PIM_PER_STEP) * PIM_S_STEP
         + (uint64_t)(k % PIM_PER_STEP);
}

/* The input vector, staged for D2GWRITE: 4 copies, channel ch's at + ch * PIM_S_CH (gpt3_scrub64.c:301).
 * Input i of part p sits at the step and slot its weights use, part p one row further. */
static inline uint64_t pim_vec_pos(int i)
{
    int k = i % PIM_MAX_IN;
    return (uint64_t)(i / PIM_MAX_IN)   * PIM_S_ROW
         + (uint64_t)(k / PIM_PER_STEP) * PIM_S_STEP
         + (uint64_t)(k % PIM_PER_STEP);
}

/* Elements the staged vector needs for an input of length in: whole rows, the last one 64 steps. */
#define PIM_VEC_ELEMS(in) ((PIM_PARTS(in) - 1) * PIM_S_ROW + PIM_MAX_IN / PIM_PER_STEP * PIM_S_STEP)

#endif
