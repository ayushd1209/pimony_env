/* The contract between the layer and a backend.
 * A build links llama_layer.c + main.c + exactly one backend_*.c. */
#ifndef LLAMA_H
#define LLAMA_H

/* Llama 3.2-3B sizes (Meta sku_list.py:623-635) */
#define DIM        3072                    /* vector length */
#define N_HEADS    24                      /* q heads */
#define N_KV_HEADS 8                       /* k/v heads, each shared by 3 q heads */
#define HEAD_DIM   (DIM / N_HEADS)         /* 128 */
#define KV_DIM     (N_KV_HEADS * HEAD_DIM) /* 1024 */
#define FFN        8192                    /* feed-forward width */
#define CTX        256                     /* tokens already in the cache */
#define POS        CTX                     /* position of the new token */

/* A weight matrix: its size (out x in) and where the backend keeps its numbers. */
struct mat { int out, in; void *w; };

/* ---- every backend provides these ---- */
void backend_init(void);                                  /* once, before the layer runs */
void mat_make(struct mat *W);                             /* store W's random numbers, the backend's way */
void matvec_input(const float *x, int n);                 /* load x (n numbers): the input of the matvecs that follow */
void matvec(const struct mat *W, float *y);               /* y = W x, x = the last loaded input; W->in must be n */
/* The KV cache lives in the backend, one copy per k/v head, in the format of whoever computes that head. */
void kv_store_k(int t, const float *k);                   /* token t's k: 8 k heads, KV_DIM numbers */
void kv_store_v(int t, const float *v);                   /* token t's v: 8 v heads, KV_DIM numbers */
void att_scores(const float *q, int kvh, int L, float scale,
                float *s);                                /* s[t] = scale * q . k_t of k/v head kvh, t < L */
void att_sum(const float *p, int kvh, int L, float *o);   /* o = sum of p[t] * v_t of k/v head kvh, t < L */

/* ---- llama_layer.c provides these ---- */
float rng_uniform(void);                                  /* the shared random numbers */
void llama_setup(float *x);                               /* weights, gains, input x, history */
void llama_layer(const float *x, float *out);             /* one layer: x -> out */

#endif
