/* backend_pim.c + a gap between the result slabs, set by data (pim_gap), not code: cache-conflict A/B, 2026-11-29.
 * gem5 FS bare-metal backend: the weight matvecs run on PIM with pim.gemv, attention stays on the CPU.
 * gpt3_scrub64.c's offload as the thesis built it: each pim.gemv is waited for, then its results are read. */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "llama.h"
#include "pim_layout.h"

/* ---- the instructions (custom-0 opcode), as gpt3_scrub64.c:389-483 ---- */

/* A pim.gemv's three addresses don't fit in the instruction, so rs1 points here. 32 B = one DRAM read. */
struct pim_gemv_desc { uint64_t w_base, v_base, out_base; } __attribute__((aligned(32)));

/* pim.fence.cl: write the 64 B line at p back to DRAM, so PIM reads what the CPU stored. */
static inline void pim_fence_cl(const void *p)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)p;
    __asm__ volatile(".word 0x0005100B" :: "r"(a0) : "memory");
}

/* pim.fence.inv: drop the line at p from the caches, so the CPU reads what PIM wrote to DRAM. */
static inline void pim_fence_inv(const void *p)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)p;
    __asm__ volatile(".word 0x0005200B" :: "r"(a0) : "memory");
}

/* pim.gemv a2, a0, a1: start one matvec, get its token back at once; PIM runs on. */
static inline uint64_t pim_gemv(const struct pim_gemv_desc *d, uint32_t outputs, uint32_t steps)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)d;
    register uint64_t a1 __asm__("a1") = (uint64_t)steps | ((uint64_t)outputs << 16);
    register uint64_t a2 __asm__("a2");
    __asm__ volatile(".word 0x00B5560B" : "=r"(a2) : "r"(a0), "r"(a1) : "memory");
    return a2;
}

/* pim.wait a0: sleep until that token's job is done; the interrupt below wakes it. */
static inline void pim_wait(uint64_t token)
{
    register uint64_t a0 __asm__("a0") = token;
    register uint64_t a2 __asm__("a2");
    __asm__ volatile(".word 0x0005060B" : "=r"(a2) : "r"(a0));
    (void)a2;
}

/* ---- completion: PIM raises local interrupt 24 when a job ends (gpt3_scrub64.c:732-749) ---- */

#define PIM_DONE       (*(volatile uint64_t *)0x100000000ULL)   /* MMIO: one bit per finished token */
#define PIM_TOKEN_ASID ((volatile uint64_t *)0x100000008ULL)    /* MMIO: each token's address space */

volatile uint64_t handler_calls = 0;       /* 26 at the end; kept so the handler is GPT-3's, instruction for instruction */

/* Hand each finished token to the CPU's scoreboard (CSR 0x5c0): that wakes its pim.wait.
 * aligned(4): stvec's low 2 bits are its mode, not address. */
__attribute__((interrupt("supervisor"), aligned(4)))
void trap_handler(void)
{
    handler_calls++;
    uint64_t mask = PIM_DONE;
    for (int t = 0; t < 64; t++) {
        if (mask & (1ULL << t)) {
            uint64_t asid = PIM_TOKEN_ASID[t];
            uint64_t pack = (asid << 16) | (uint64_t)t;
            __asm__ volatile("csrw 0x5c0, %0" :: "r"(pack));
        }
    }
    PIM_DONE = mask;                       /* write 1 to clear: acknowledged */
}

/* skip: plumbing. Sv39 identity map, as GPT-3: one 1 GB page for DRAM, one for the MMIO window.
 * Filled in the image, not by stores: the page walker reads DRAM, and stores could still sit in a cache. */
#define GIGAPAGE(pa) ((((uint64_t)(pa) >> 12) << 10) | 0xCF)
static uint64_t root_table[512] __attribute__((aligned(4096))) = {
    [2] = GIGAPAGE(0x80000000ULL), [4] = GIGAPAGE(0x100000000ULL),
};

/* Paging on (a token carries its address space), then the PIM-done interrupt on; start.S gave it to S-mode. */
void backend_init(void)
{
    uint64_t satp = (8ULL << 60) | (1ULL << 44) | ((uint64_t)root_table >> 12);   /* Sv39, ASID 1 */
    __asm__ volatile("csrw satp, %0" :: "r"(satp));
    __asm__ volatile("sfence.vma");
    __asm__ volatile("csrw stvec, %0" :: "r"((uint64_t)trap_handler));   /* where the interrupt goes */
    __asm__ volatile("csrs sie, %0" :: "r"(1UL << 24));                   /* that line on */
    __asm__ volatile("csrsi sstatus, 0x2");                               /* sstatus.SIE: interrupts on */
}

/* ---- weights ---- */

/* backend_loop.c's random numbers, rounded to FP16 as in backend_blas.c, each where its MAC unit reads it. */
void mat_make(struct mat *W)
{
    _Float16 *w = aligned_alloc(PIM_S_ROW * sizeof(_Float16),             /* whole rows: pim.gemv's entry check */
                                pim_matrix_elems(W->out, W->in) * sizeof(_Float16));
    if (!w) { fprintf(stderr, "out of memory\n"); exit(1); }
    const float scale = 1.0f / __builtin_sqrtf((float)W->in);
    for (int j = 0; j < W->out; j++)                                      /* row by row: the other backends' draw order */
        for (int i = 0; i < W->in; i++)
            w[pim_pos(W->out, j, i)] = (_Float16)(rng_uniform() * scale);
    W->w = w;
}

/* ---- the input ---- */

static _Float16 pimvec[PIM_VEC_ELEMS(FFN)] __attribute__((aligned(1 << 18)));   /* staged x; the widest is w2's */
static int x_len;

/* Store x as FP16 where D2GWRITE loads it, then clean it to DRAM: PIM reads DRAM, not the caches. */
void matvec_input(const float *x, int n)
{
    for (int i = 0; i < n; i++) {
        _Float16 e = (_Float16)x[i];
        for (int ch = 0; ch < 4; ch++)                 /* a channel's buffer loads only from its own DRAM */
            pimvec[pim_vec_pos(i) + ch * PIM_S_CH] = e;
    }
    for (int i = 0; i < n; i += PIM_PER_STEP) {        /* per step: 4 copies x 32 B = 2 cache lines */
        const char *v = (const char *)&pimvec[pim_vec_pos(i)];
        pim_fence_cl(v);
        pim_fence_cl(v + 64);
    }
    x_len = n;
}

/* ---- y = W x ---- */

#define PIM_NDESC (6 * PIM_PARTS(DIM) + PIM_PARTS(FFN))   /* pim.gemv per layer: 26 */
static struct pim_gemv_desc desc[PIM_NDESC];             /* one per pim.gemv, as GPT-3 */
static int desc_next;

/* PIM writes FP16 results at out_base + 2j, one slab of W->out per part, pim_gap apart. Most: w2's 8 x (3072 + 32). */
#ifndef PIM_GAP
#define PIM_GAP 32                       /* 64 B: w1/w3's 16 KB slabs would share one set of the 16 KB 2-way L1 */
#endif
#define PIM_GAP_MAX 32
int pim_gap __attribute__((section(".sdata"))) = PIM_GAP;   /* a data word: -DPIM_GAP=0 builds the same instructions */
#define PIM_OUT_ELEMS (PIM_PARTS(DIM) * (FFN + PIM_GAP_MAX) > PIM_PARTS(FFN) * (DIM + PIM_GAP_MAX) ? PIM_PARTS(DIM) * (FFN + PIM_GAP_MAX) : PIM_PARTS(FFN) * (DIM + PIM_GAP_MAX))
static _Float16 pimout[PIM_OUT_ELEMS] __attribute__((aligned(64)));   /* out_base % 8; 64 = whole lines to invalidate */

/* One pim.gemv per part of the input, each waited for; then read the results back and add the parts. */
void matvec(const struct mat *W, float *y)
{
    if (W->in != x_len) { fprintf(stderr, "matvec: %d numbers loaded, W needs %d\n", x_len, W->in); exit(1); }
    const int parts = PIM_PARTS(W->in);
    if (desc_next + parts > PIM_NDESC) desc_next = 0;    /* free again: every earlier job was waited for */
    const uint64_t slab = (uint64_t)W->out + (uint64_t)pim_gap;   /* elements from one part's results to the next */

    for (int p = 0; p < parts; p++) {
        int len = W->in - p * PIM_MAX_IN < PIM_MAX_IN ? W->in - p * PIM_MAX_IN : PIM_MAX_IN;
        struct pim_gemv_desc *d = &desc[desc_next++];
        d->w_base   = (uint64_t)((_Float16 *)W->w + pim_pos(W->out, 0, p * PIM_MAX_IN));   /* part p's first weight */
        d->v_base   = (uint64_t)(pimvec + pim_vec_pos(p * PIM_MAX_IN));                     /* its first input */
        d->out_base = (uint64_t)(pimout + p * slab);                                         /* its results */
        pim_fence_cl(d);                                 /* descriptor -> DRAM */
        pim_wait(pim_gemv(d, W->out, len / PIM_PER_STEP));   /* the sequencer runs one job at a time */
    }

    for (int p = 0; p < parts; p++) {                    /* drop stale lines: PIM wrote DRAM behind the caches */
        const char *o = (const char *)(pimout + p * slab);
        for (uint64_t b = 0; b < (uint64_t)W->out * sizeof(_Float16); b += 64) pim_fence_inv(o + b);   /* not the gap */
    }

    for (int j = 0; j < W->out; j++) {                   /* output by output, as GPT-3's read-back */
        float sum = 0.0f;
        for (int p = 0; p < parts; p++) sum += (float)pimout[p * slab + j];
        y[j] = sum;
    }
}

/* ---- attention: on the CPU with OpenBLAS's kernels, the same code as backend_blas.c ---- */

int sgemv_t(long, long, long, float, float *, long, float *, long, float *, long, float *);
int sgemv_n(long, long, long, float, float *, long, float *, long, float *, long, float *);
static float blas_buf[4096];               /* the kernels' last argument, as in GPT-3 */

/* One head's cache rows are the columns of a 128 x L matrix, KV_DIM apart: no copy. */
void att_scores(const float *q, const float *k, int L, float scale, float *s)
{
    for (int t = 0; t < L; t++) s[t] = 0.0f;           /* the kernel adds into s */
    sgemv_t(HEAD_DIM, L, 0, scale, (float *)k, KV_DIM, (float *)q, 1, s, 1, blas_buf);
}

void att_sum(const float *p, const float *v, int L, float *o)
{
    for (int d = 0; d < HEAD_DIM; d++) o[d] = 0.0f;    /* the kernel adds into o */
    sgemv_n(HEAD_DIM, L, 0, 1.0f, (float *)v, KV_DIM, (float *)p, 1, o, 1, blas_buf);
}
