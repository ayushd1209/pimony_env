/* Laptop backend: plain loops, FP32 weights. The reference the others are checked against. */

#include <stdio.h>
#include <stdlib.h>
#include "llama.h"

void backend_init(void) {}

/* Weights uniform in +-1/sqrt(inputs), PyTorch's default for a Linear layer. */
void mat_make(struct mat *W)
{
    float *w = malloc(sizeof(float) * (size_t)W->out * W->in);
    if (!w) { fprintf(stderr, "out of memory\n"); exit(1); }
    const float scale = 1.0f / __builtin_sqrtf((float)W->in);
    for (long i = 0; i < (long)W->out * W->in; i++) w[i] = rng_uniform() * scale;
    W->w = w;
}

static float x_in[FFN];                /* the loaded input; the widest is w2's */
static int x_len;

void matvec_input(const float *x, int n)
{
    for (int i = 0; i < n; i++) x_in[i] = x[i];
    x_len = n;
}

/* y = W x. W is stored row by row: row r holds the W->in weights of output r. */
void matvec(const struct mat *W, float *y)
{
    if (W->in != x_len) { fprintf(stderr, "matvec: %d numbers loaded, W needs %d\n", x_len, W->in); exit(1); }
    for (int r = 0; r < W->out; r++) {
        const float *row = (const float *)W->w + (long)r * W->in;
        float sum = 0.0f;
        for (int i = 0; i < W->in; i++)
            sum += row[i] * x_in[i];   /* one dot product per output */
        y[r] = sum;
    }
}

/* ---- KV cache: every head in FP32, row t = token t, head kvh in columns kvh*HEAD_DIM.. ---- */

static float k_cache[CTX + 1][KV_DIM];
static float v_cache[CTX + 1][KV_DIM];

void kv_store_k(int t, const float *k) { for (int i = 0; i < KV_DIM; i++) k_cache[t][i] = k[i]; }
void kv_store_v(int t, const float *v) { for (int i = 0; i < KV_DIM; i++) v_cache[t][i] = v[i]; }

void att_scores(const float *q, int kvh, int L, float scale, float *s)
{
    const float *k = &k_cache[0][kvh * HEAD_DIM];
    for (int t = 0; t < L; t++) {
        float dot = 0.0f;
        for (int d = 0; d < HEAD_DIM; d++) dot += q[d] * k[(long)t * KV_DIM + d];
        s[t] = dot * scale;
    }
}

void att_sum(const float *p, int kvh, int L, float *o)
{
    const float *v = &v_cache[0][kvh * HEAD_DIM];
    for (int d = 0; d < HEAD_DIM; d++) o[d] = 0.0f;
    for (int t = 0; t < L; t++)
        for (int d = 0; d < HEAD_DIM; d++) o[d] += p[t] * v[(long)t * KV_DIM + d];
}
