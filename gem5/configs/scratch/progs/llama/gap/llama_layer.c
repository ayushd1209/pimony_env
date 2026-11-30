/* One Llama 3.2-3B decoder layer, decode step: one new token, CTX cached tokens.
 * Reference: Meta llama-models model.py (TransformerBlock, Attention, FeedForward).
 * The same in every build; y = W x and the attention dot products come from the backend. */

#include <stdint.h>
#include <math.h>                          /* powf, cosf, sinf: only in rope_init */
#include "llama.h"
#include "m5.h"

/* ---- data ---- */

static struct mat wq = {.out = DIM,    .in = DIM},
                  wk = {.out = KV_DIM, .in = DIM},
                  wv = {.out = KV_DIM, .in = DIM},
                  wo = {.out = DIM,    .in = DIM},
                  w1 = {.out = FFN,    .in = DIM},
                  w3 = {.out = FFN,    .in = DIM},
                  w2 = {.out = DIM,    .in = FFN};     /* .w is set by the backend's mat_make */

static float attn_norm[DIM], ffn_norm[DIM];           /* RMSNorm gains */

static float k_cache[CTX + 1][KV_DIM];                /* 8 k heads per token */
static float v_cache[CTX + 1][KV_DIM];                /* 8 v heads per token */

static float xn[DIM], q[DIM], k[KV_DIM], v[KV_DIM];   /* attention half */
static float o[DIM], a[DIM], h[DIM];
static float hn[DIM], g[FFN], u[FFN], m[FFN], f[DIM]; /* feed-forward half */

static void rmsnorm(const float *x, const float *gain, float *y);
static void rope(float *q, float *k, int pos);
static void kv_append(const float *k, const float *v, int pos);
static void attention(const float *q, float *o);
static void add(const float *a, const float *b, float *y);
static void silu_mul(const float *g, const float *u, float *y);

/* ---- the layer, one line per box of the figure ---- */

/* Ends timed section [n] = stats block n. GPT-3's numbering: the speedup uses 1, 3, 5, 7, the weight matvecs. */
#define SECTION_END() m5_dump_reset_stats()

void llama_layer(const float *x, float *out)
{
    rmsnorm(x, attn_norm, xn);         /* RMSNorm                       */
    matvec_input(xn, DIM);             /* one load serves q, k and v    */
    matvec(&wq, q);                    /* wq  3072 x 3072               */
    matvec(&wk, k);                    /* wk  1024 x 3072               */
    matvec(&wv, v);                    /* wv  1024 x 3072               */
    SECTION_END();                     /* [1] RMSNorm, q k v            */

    rope(q, k, POS);                   /* RoPE: rotate q, k by position */
    kv_append(k, v, POS);              /* KV cache: append k, v         */
    attention(q, o);                   /* 24 q heads over the cache     */
    SECTION_END();                     /* [2] RoPE, cache, attention    */

    matvec_input(o, DIM);
    matvec(&wo, a);                    /* wo  3072 x 3072               */
    SECTION_END();                     /* [3] wo                        */

    add(x, a, h);                      /* +                             */
    rmsnorm(h, ffn_norm, hn);          /* RMSNorm                       */
    SECTION_END();                     /* [4] residual, RMSNorm         */

    matvec_input(hn, DIM);             /* one load serves w1 and w3     */
    matvec(&w1, g);                    /* w1  8192 x 3072               */
    matvec(&w3, u);                    /* w3  8192 x 3072               */
    SECTION_END();                     /* [5] w1, w3                    */

    silu_mul(g, u, m);                 /* silu, multiply                */
    SECTION_END();                     /* [6] silu, multiply            */

    matvec_input(m, FFN);
    matvec(&w2, f);                    /* w2  3072 x 8192               */
    SECTION_END();                     /* [7] w2                        */

    add(h, f, out);                    /* +                             */
    SECTION_END();                     /* [8] residual                  */
}

/* ---- the small blocks (CPU work, no weights) ---- */

#define NORM_EPS 1e-5f                     /* norm_eps, Meta sku_list.py:632 */

/* e^v via 2^n * e^r, r = v - n*ln2, |r| <= ln2/2; degree-6 Taylor on r.
 * Copied from gpt3_scrub64.c:144: no math library, so it also runs bare-metal. */
static float k_expf(float v) {
    if (v >  87.0f) return __builtin_inff();
    if (v < -87.0f) return 0.0f;
    const float LOG2E = 1.4426950408889634f;
    const float LN2   = 0.6931471805599453f;
    float fn = v * LOG2E;
    int n = (int)(fn + (fn >= 0.0f ? 0.5f : -0.5f));
    float r = v - (float)n * LN2;
    float p = 1.0f + r * (1.0f + r * (0.5f + r * (0.16666667f
              + r * (0.041666668f + r * (0.008333334f + r * 0.0013888889f)))));
    union { float f; uint32_t u; } s;
    s.u = (uint32_t)((127 + n) << 23);          /* 2^n */
    return p * s.f;
}

/* RMSNorm: y = x / sqrt(mean of x^2 + eps) * gain. No mean subtraction, no bias. */
static void rmsnorm(const float *x, const float *gain, float *y)
{
    float ss = 0.0f;
    for (int i = 0; i < DIM; i++) ss += x[i] * x[i];
    float inv = 1.0f / __builtin_sqrtf(ss / DIM + NORM_EPS);
    for (int i = 0; i < DIM; i++) y[i] = x[i] * inv * gain[i];
}

/* y = a + b: the residual add (the + circles). */
static void add(const float *a, const float *b, float *y)
{
    for (int i = 0; i < DIM; i++) y[i] = a[i] + b[i];
}

/* y = silu(g) * u, with silu(z) = z / (1 + e^-z): the gate. */
static void silu_mul(const float *g, const float *u, float *y)
{
    for (int i = 0; i < FFN; i++) y[i] = g[i] / (1.0f + k_expf(-g[i])) * u[i];
}

/* ---- RoPE ---- */

/* From Llama 3.2's config (rope_scaling). Meta's model.py:47 still says 8, from Llama 3.1. */
#define ROPE_THETA   500000.0f             /* rope_theta */
#define ROPE_FACTOR  32.0f                 /* factor */
#define ROPE_OLD_CTX 8192.0f               /* original_max_position_embeddings */
#define ROPE_LOW     1.0f                  /* low_freq_factor */
#define ROPE_HIGH    4.0f                  /* high_freq_factor */

static float rope_cos[CTX + 1][HEAD_DIM / 2];         /* [position][pair] */
static float rope_sin[CTX + 1][HEAD_DIM / 2];

/* Angle table, built once before the layer runs: Meta's precompute_freqs_cis + apply_scaling. */
static void rope_init(void)
{
    for (int j = 0; j < HEAD_DIM / 2; j++) {
        float freq = 1.0f / powf(ROPE_THETA, (float)(2 * j) / HEAD_DIM);
        float wavelen = 2.0f * 3.14159265f / freq;
        if (wavelen > ROPE_OLD_CTX / ROPE_LOW)          /* slow pairs: stretched fully */
            freq /= ROPE_FACTOR;
        else if (wavelen >= ROPE_OLD_CTX / ROPE_HIGH) { /* middle pairs: blend */
            float smooth = (ROPE_OLD_CTX / wavelen - ROPE_LOW) / (ROPE_HIGH - ROPE_LOW);
            freq = (1.0f - smooth) * freq / ROPE_FACTOR + smooth * freq;
        }                                               /* fast pairs: unchanged */
        for (int p = 0; p <= CTX; p++) {
            rope_cos[p][j] = cosf(p * freq);
            rope_sin[p][j] = sinf(p * freq);
        }
    }
}

/* Rotate each pair (x[2j], x[2j+1]) of every head by the angle for this position. */
static void rotate(float *x, int n_heads, int pos)
{
    for (int hd = 0; hd < n_heads; hd++)
        for (int j = 0; j < HEAD_DIM / 2; j++) {
            float *p = x + hd * HEAD_DIM + 2 * j;
            float c = rope_cos[pos][j], s = rope_sin[pos][j];
            float a = p[0], b = p[1];
            p[0] = a * c - b * s;
            p[1] = a * s + b * c;
        }
}

static void rope(float *q, float *k, int pos)
{
    rotate(q, N_HEADS, pos);           /* 24 q heads */
    rotate(k, N_KV_HEADS, pos);        /* 8 k heads, same angles */
}

/* ---- KV cache and attention ---- */

#define N_REP (N_HEADS / N_KV_HEADS)       /* 3 q heads share one k/v head */

/* Store this token's k and v at its position: the cache now holds pos + 1 tokens. */
static void kv_append(const float *k, const float *v, int pos)
{
    for (int i = 0; i < KV_DIM; i++) {
        k_cache[pos][i] = k[i];
        v_cache[pos][i] = v[i];
    }
}

static float score[POS + 1];               /* one per cached token */

/* Per q head: score every cached token, softmax, weighted sum of the cached v's.
 * q head hq reads k/v head hq / 3, which is what Meta's repeat_kv does. */
static void attention(const float *q, float *o)
{
    const int L = POS + 1;                 /* cached tokens, the new one included */
    const float scale = 1.0f / __builtin_sqrtf((float)HEAD_DIM);

    for (int hq = 0; hq < N_HEADS; hq++) {
        const int kv = (hq / N_REP) * HEAD_DIM;         /* its k/v head's columns */

        att_scores(q + hq * HEAD_DIM, &k_cache[0][kv], L, scale, score);   /* backend */

        float mx = score[0];                            /* softmax */
        for (int t = 1; t < L; t++) if (score[t] > mx) mx = score[t];
        float sum = 0.0f;
        for (int t = 0; t < L; t++) { score[t] = k_expf(score[t] - mx); sum += score[t]; }
        for (int t = 0; t < L; t++) score[t] /= sum;

        att_sum(score, &v_cache[0][kv], L, o + hq * HEAD_DIM);             /* backend */
    }
}

/* ---- random numbers and setup ---- */

/* GPT-3's random generator (gpt3_scrub64.c:196-206), same seed, range fixed:
 * GPT-3's has an extra * 2.0f, which gives [-1, 3) instead of [-1, 1). */
#define SEED 20260816u

static uint32_t rng_state = SEED;

static uint32_t rng_u32(void) {
    rng_state = rng_state * 1664525u + 1013904223u;
    return rng_state;
}

/* uniform in [-1, 1); exact in float */
float rng_uniform(void) {
    return (float)(rng_u32() >> 8) / 8388608.0f - 1.0f;
}

static void fill(float *p, long n, float scale) {
    for (long i = 0; i < n; i++) p[i] = rng_uniform() * scale;
}

/* Every number the layer uses, in a fixed order: the same data in every build. */
void llama_setup(float *x)
{
    mat_make(&wq); mat_make(&wk); mat_make(&wv); mat_make(&wo);
    mat_make(&w1); mat_make(&w3); mat_make(&w2);
    fill(attn_norm, DIM, 0.1f);                  /* gains: 1 +- 0.1 */
    for (int i = 0; i < DIM; i++) attn_norm[i] += 1.0f;
    fill(ffn_norm, DIM, 0.1f);
    for (int i = 0; i < DIM; i++) ffn_norm[i] += 1.0f;
    fill(x, DIM, 1.0f);                          /* the new token */
    fill(&k_cache[0][0], (long)CTX * KV_DIM, 1.0f);   /* 256 tokens of history */
    fill(&v_cache[0][0], (long)CTX * KV_DIM, 1.0f);
    rope_init();
}
