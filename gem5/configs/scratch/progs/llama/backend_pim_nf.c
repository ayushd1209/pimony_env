/* Fence-cost controls (thesis 6.5): backend_pim.c with gpt3_scrub64.c's switches; without them it builds llama_pim's image.
 * -DNO_PIM_FENCE drops every fence (O3); -DNO_PIM_FENCE_DATA keeps the descriptor cleans (Minor aborts without them). */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "llama.h"
#include "pim_layout.h"

/* ---- the instructions (custom-0 opcode), as gpt3_scrub64.c:389-483 ---- */

/* A pim.gemv's three addresses don't fit in the instruction, so rs1 points here. 32 B = one DRAM read. */
struct pim_gemv_desc { uint64_t w_base, v_base, out_base; } __attribute__((aligned(32)));

/* A dropped fence keeps its "memory" clobber, else -O3 folds pimout to zeros and deletes the read-back (gpt3_scrub64.c:401). */
#ifdef NO_PIM_FENCE
#define PIM_CMO(word) ""
#else
#define PIM_CMO(word) word
#endif
#if defined(NO_PIM_FENCE) || defined(NO_PIM_FENCE_DATA)
#define PIM_CMO_DATA(word) ""
#else
#define PIM_CMO_DATA(word) word
#endif

/* pim.fence.cl: write the 64 B line at p back to DRAM, so PIM reads what the CPU stored. Here: a descriptor. */
static inline void pim_fence_cl(const void *p)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)p;
    __asm__ volatile(PIM_CMO(".word 0x0005100B") :: "r"(a0) : "memory");
}

/* The same instruction for data: staged inputs and K/V appends. */
static inline void pim_fence_cl_data(const void *p)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)p;
    __asm__ volatile(PIM_CMO_DATA(".word 0x0005100B") :: "r"(a0) : "memory");
}

/* pim.fence.inv: drop the line at p from the caches, so the CPU reads what PIM wrote to DRAM. */
static inline void pim_fence_inv(const void *p)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)p;
    __asm__ volatile(PIM_CMO_DATA(".word 0x0005200B") :: "r"(a0) : "memory");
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

volatile uint64_t handler_calls = 0;       /* one per pim.gemv: 26 + 6 per PIM group; kept so the handler is GPT-3's */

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
        pim_fence_cl_data(v);
        pim_fence_cl_data(v + 64);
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
int pim_gap __attribute__((section(".sdata"))) = PIM_GAP;   /* a data word, as in the A/B (experiments/llama_gap) */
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

/* ---- attention: K/V groups [0, pim_kv_groups) on PIM, the rest on the CPU (gpt3_kvown.c:810-1148) ---- */

/* A group = k/v head g + its q heads 3g..3g+2, so every head's history is kept in one place only. */
#ifndef PIM_KV_GROUPS
#define PIM_KV_GROUPS 0                     /* the speedup runs: all of attention on the CPU */
#endif
_Static_assert(PIM_KV_GROUPS >= 0 && PIM_KV_GROUPS <= N_KV_HEADS, "PIM_KV_GROUPS outside [0, N_KV_HEADS]");
_Static_assert(CTX + 1 <= PIM_MAX_IN, "a head's history must fit one pim.gemv row");

/* A variable, not a constant: builds differ in this word only; .sdata even when 0 (gpt3_kvown.c:840). */
int pim_kv_groups __attribute__((section(".sdata"))) = PIM_KV_GROUPS;

/* CPU groups: OpenBLAS's kernels on an FP32 history, the same code as backend_blas.c. */
int sgemv_t(long, long, long, float, float *, long, float *, long, float *, long, float *);
int sgemv_n(long, long, long, float, float *, long, float *, long, float *, long, float *);
static float blas_buf[4096];               /* the kernels' last argument, as in GPT-3 */

static float k_cache[CTX + 1][KV_DIM];    /* row t = token t; a PIM group's columns stay unused */
static float v_cache[CTX + 1][KV_DIM];

/* PIM groups: FP16 history in PIM layout. K = (token t, dim d) of a 257 x 128 matrix, V = (d, t) of 128 x 257. */
#define PIM_K_ELEMS ((uint64_t)PIM_WAVES(CTX + 1) * PIM_S_ROW)    /* 3 rows, 768 KB */
#define PIM_V_ELEMS ((uint64_t)PIM_WAVES(HEAD_DIM) * PIM_S_ROW)   /* 1 row, 256 KB */
static _Float16 pim_k[N_KV_HEADS][PIM_K_ELEMS] __attribute__((aligned(1 << 18)));   /* whole rows: pim.gemv's entry check */
static _Float16 pim_v[N_KV_HEADS][PIM_V_ELEMS] __attribute__((aligned(1 << 18)));

static _Float16 attvec[PIM_VEC_ELEMS(CTX + 1)] __attribute__((aligned(1 << 18)));   /* staged q or p: one row */
#define ATT_RESULTS ((CTX + 1 + 3) / 4 * 4)                       /* one command writes 4 results: 257 -> 260 */
static _Float16 attout[(ATT_RESULTS + 31) / 32 * 32] __attribute__((aligned(64)));   /* whole lines to invalidate */
static struct pim_gemv_desc att_desc[2];                          /* 0 = scores, 1 = sums */

/* Token t's k: the PIM groups' columns [0, np) as FP16 into their copies, each touched line cleaned; the rest FP32. */
void kv_store_k(int t, const float *k)
{
    const int np = pim_kv_groups * HEAD_DIM;
    for (int c = 0; c < np; c++) pim_k[c / HEAD_DIM][pim_pos(CTX + 1, t, c % HEAD_DIM)] = (_Float16)k[c];
    for (int c = 0; c < np; c += PIM_PER_STEP)          /* one 32 B step per line: 8 lines per head */
        pim_fence_cl_data(&pim_k[c / HEAD_DIM][pim_pos(CTX + 1, t, c % HEAD_DIM)]);
    for (int c = np; c < KV_DIM; c++) k_cache[t][c] = k[c];
}

void kv_store_v(int t, const float *v)
{
    const int np = pim_kv_groups * HEAD_DIM;
    for (int c = 0; c < np; c++) pim_v[c / HEAD_DIM][pim_pos(HEAD_DIM, c % HEAD_DIM, t)] = (_Float16)v[c];
    for (int c = 0; c < np; c++)                        /* channels 0+1 and 2+3 share a line: 64 lines per head */
        if (c % HEAD_DIM / 4 % 2 == 0) pim_fence_cl_data(&pim_v[c / HEAD_DIM][pim_pos(HEAD_DIM, c % HEAD_DIM, t)]);
    for (int c = np; c < KV_DIM; c++) v_cache[t][c] = v[c];
}

/* Stage n values, zero-padded to whole steps, as FP16 in attvec's 4 channel copies; clean. Returns the dot steps. */
static uint32_t att_stage(const float *x, int n)
{
    const int steps = (n + PIM_PER_STEP - 1) / PIM_PER_STEP;
    for (int i = 0; i < steps * PIM_PER_STEP; i++) {
        _Float16 e = i < n ? (_Float16)x[i] : (_Float16)0;    /* zero tail: no stale inputs */
        for (int ch = 0; ch < 4; ch++) attvec[pim_vec_pos(i) + ch * PIM_S_CH] = e;
    }
    for (int s = 0; s < steps; s++) {                          /* 4 copies x 32 B = 2 lines per step */
        const char *v = (const char *)&attvec[s * PIM_S_STEP];
        pim_fence_cl_data(v);
        pim_fence_cl_data(v + 64);
    }
    return (uint32_t)steps;
}

/* One pim.gemv on a head's copy W with the staged vector, waited for; then its results' lines dropped. */
static void att_gemv(struct pim_gemv_desc *d, const _Float16 *W, uint32_t outputs, uint32_t steps)
{
    d->w_base   = (uint64_t)W;
    d->v_base   = (uint64_t)attvec;
    d->out_base = (uint64_t)attout;
    pim_fence_cl(d);                                           /* descriptor -> DRAM */
    pim_wait(pim_gemv(d, outputs, steps));
    for (uint64_t b = 0; b < outputs * sizeof(_Float16); b += 64) pim_fence_inv((const char *)attout + b);
}

/* PIM: scores = K q (257 outputs, 8 steps), scaled on the CPU as sgemv_t's alpha. CPU: one head's rows, KV_DIM apart. */
void att_scores(const float *q, int kvh, int L, float scale, float *s)
{
    if (kvh < pim_kv_groups) {
        att_gemv(&att_desc[0], pim_k[kvh], L, att_stage(q, HEAD_DIM));
        for (int t = 0; t < L; t++) s[t] = (float)attout[t] * scale;
        return;
    }
    for (int t = 0; t < L; t++) s[t] = 0.0f;           /* the kernel adds into s */
    sgemv_t(HEAD_DIM, L, 0, scale, &k_cache[0][kvh * HEAD_DIM], KV_DIM, (float *)q, 1, s, 1, blas_buf);
}

/* PIM: o = V^T p (128 outputs, 17 steps: 257 weights zero-padded to 272). */
void att_sum(const float *p, int kvh, int L, float *o)
{
    if (kvh < pim_kv_groups) {
        att_gemv(&att_desc[1], pim_v[kvh], HEAD_DIM, att_stage(p, L));
        for (int d = 0; d < HEAD_DIM; d++) o[d] = (float)attout[d];
        return;
    }
    for (int d = 0; d < HEAD_DIM; d++) o[d] = 0.0f;    /* the kernel adds into o */
    sgemv_n(HEAD_DIM, L, 0, 1.0f, &v_cache[0][kvh * HEAD_DIM], KV_DIM, (float *)p, 1, o, 1, blas_buf);
}
