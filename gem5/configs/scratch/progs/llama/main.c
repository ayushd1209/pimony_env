/* Make the data, time one layer between the stats markers, print the result. Hosted: laptop, gem5 SE. */

#include <stdio.h>
#include <stdlib.h>
#include "llama.h"
#include "m5.h"

static float layer_in[DIM], layer_out[DIM];

/* Read 4 MB, twice the L2, so the caches hold none of the layer's data when the timer starts (as gpt3_blas_scrub.c:384). */
static void cache_scrub(void)
{
    volatile const char *p = malloc(4UL << 20);
    for (unsigned long i = 0; i < (4UL << 20); i += 64) (void)p[i];   /* one load per 64 B line */
}

int main(int argc, char **argv)
{
    (void)argv;
    llama_setup(layer_in);                       /* weights, gains, input, history */
    backend_init();
    cache_scrub();                               /* the last thing before the timer */

    m5_reset_stats();                            /* timer starts */
    llama_layer(layer_in, layer_out);            /* sections [1]-[8] = stats blocks 1-8 */
    m5_dump_reset_stats();                       /* timer stops */

    if (argc > 1) {                              /* --all: every output, one per line      */
        for (int i = 0; i < DIM; i++) printf("%.9g\n", layer_out[i]);
        return 0;
    }

    double sum = 0.0;
    for (int i = 0; i < DIM; i++) sum += layer_out[i];
    printf("out[0..3] = %.6f %.6f %.6f %.6f\n",
           layer_out[0], layer_out[1], layer_out[2], layer_out[3]);
    printf("checksum  = %.6f\n", sum);
    return 0;
}
