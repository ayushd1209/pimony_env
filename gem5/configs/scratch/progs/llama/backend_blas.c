/* gem5 CPU baseline: OpenBLAS with FP16 weights, the precision PIM stores. Same calls as GPT-3's gpt3_blas_scrub.c. */

#include <stdio.h>
#include <stdlib.h>
#include <cblas.h>
#include "llama.h"

/* Without zfh in -march, OpenBLAS makes hfloat16 a uint16_t and every FP16 cast silently truncates. */
_Static_assert(_Generic((hfloat16)0, _Float16: 1, default: 0), "hfloat16 is not _Float16: add zfh to -march");

/* In the library but missing from cblas.h; types from OpenBLAS interface/sbgemv.c. */
void cblas_shgemv(enum CBLAS_ORDER order, enum CBLAS_TRANSPOSE trans, blasint m, blasint n,
                  float alpha, hfloat16 *a, blasint lda, hfloat16 *x, blasint incx,
                  float beta, float *y, blasint incy);

/* OpenBLAS's FP32 kernels, called directly like GPT-3's attention: sgemv_t y += a A^T x, sgemv_n y += a A x. */
int sgemv_t(long, long, long, float, float *, long, float *, long, float *, long, float *);
int sgemv_n(long, long, long, float, float *, long, float *, long, float *, long, float *);
static float blas_buf[4096];               /* the kernels' last argument, as in GPT-3 */

void backend_init(void) {}                 /* nothing to warm up: these three routines allocate nothing */

/* The same random numbers as backend_loop.c, stored as FP16. */
void mat_make(struct mat *W)
{
    size_t n = (size_t)W->out * W->in;
    hfloat16 *w = aligned_alloc(64, n * sizeof(hfloat16));   /* every row starts on a cache line */
    if (!w) { fprintf(stderr, "out of memory\n"); exit(1); }
    const float scale = 1.0f / __builtin_sqrtf((float)W->in);
    for (size_t i = 0; i < n; i++) w[i] = (hfloat16)(rng_uniform() * scale);
    W->w = w;
}

static hfloat16 x16[FFN];                  /* the loaded input in FP16; the widest is w2's */
static int x_len;

/* x is narrowed to FP16 once per input, inside the timed part, as PIM's side does too. */
void matvec_input(const float *x, int n)
{
    for (int i = 0; i < n; i++) x16[i] = (hfloat16)x[i];
    x_len = n;
}

/* y = W x: FP16 in, FP32 sums and out. */
void matvec(const struct mat *W, float *y)
{
    if (W->in != x_len) { fprintf(stderr, "matvec: %d numbers loaded, W needs %d\n", x_len, W->in); exit(1); }
    cblas_shgemv(CblasRowMajor, CblasNoTrans, W->out, W->in,
                 1.0f, W->w, W->in, x16, 1, 0.0f, y, 1);
}

/* ---- KV cache: every head in FP32, row t = token t, head kvh in columns kvh*HEAD_DIM.. ---- */

static float k_cache[CTX + 1][KV_DIM];
static float v_cache[CTX + 1][KV_DIM];

void kv_store_k(int t, const float *k) { for (int i = 0; i < KV_DIM; i++) k_cache[t][i] = k[i]; }
void kv_store_v(int t, const float *v) { for (int i = 0; i < KV_DIM; i++) v_cache[t][i] = v[i]; }

/* One head's cache rows are the columns of a 128 x L matrix, KV_DIM apart: no copy. */
void att_scores(const float *q, int kvh, int L, float scale, float *s)
{
    for (int t = 0; t < L; t++) s[t] = 0.0f;           /* the kernel adds into s */
    sgemv_t(HEAD_DIM, L, 0, scale, &k_cache[0][kvh * HEAD_DIM], KV_DIM, (float *)q, 1, s, 1, blas_buf);
}

void att_sum(const float *p, int kvh, int L, float *o)
{
    for (int d = 0; d < HEAD_DIM; d++) o[d] = 0.0f;    /* the kernel adds into o */
    sgemv_n(HEAD_DIM, L, 0, 1.0f, &v_cache[0][kvh * HEAD_DIM], KV_DIM, (float *)p, 1, o, 1, blas_buf);
}
