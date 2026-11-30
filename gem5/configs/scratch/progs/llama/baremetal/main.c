/* Bare-metal main: the same steps as ../main.c without an operating system. start.S calls it in S-mode. */

#include <stdint.h>
#include "../llama.h"
#include "../m5.h"

static float layer_in[DIM], layer_out[DIM];

extern char _scrub_start[];                      /* 4 MB nothing else uses, from link.ld */

/* Read 4 MB, twice the L2, so the caches hold none of the layer's data when the timer starts. */
static void cache_scrub(void)
{
    volatile const char *p = _scrub_start;
    for (unsigned long i = 0; i < (4UL << 20); i += 64) (void)p[i];   /* one load per 64 B line */
}

/* gem5 copies len bytes at buf into m5out/<run>/<name>: how results leave a machine with no console. */
static void m5_write_file(const void *buf, uint64_t len, const char *name)
{
    register uint64_t a0 __asm__("a0") = (uint64_t)buf, a1 __asm__("a1") = len;
    register uint64_t a2 __asm__("a2") = 0, a3 __asm__("a3") = (uint64_t)name;   /* a2 = file offset */
    __asm__ volatile(".word 0x9E00007B" : "+r"(a0) : "r"(a1), "r"(a2), "r"(a3) : "memory");
}

int main(void)
{
    llama_setup(layer_in);                       /* weights, gains, input, history */
    backend_init();
    cache_scrub();                               /* the last thing before the timer */

    m5_reset_stats();                            /* timer starts */
    llama_layer(layer_in, layer_out);            /* sections [1]-[8] = stats blocks 1-8 */
    m5_dump_reset_stats();                       /* timer stops */

    m5_write_file(layer_out, sizeof layer_out, "llama_out.bin");   /* the 3072 outputs, float32 */
    return 0;                                    /* start.S ends the simulation */
}
