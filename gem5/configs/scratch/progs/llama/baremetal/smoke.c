/* gem5 smoke test of backend_pim.c: one 256 x 2048 matvec (2 waves, 2 pim.gemv) in minutes, before the layer's hours.
 * Passes if gem5 exits by m5_exit: a bad address stops it in pim.gemv's entry check, a lost interrupt hangs it. */

#include "../llama.h"

float rng_uniform(void) { return 0.5f; }         /* the layer's side of the contract; PIM computes no values anyway */

int main(void)
{
    static struct mat W = {.out = 256, .in = 2048};
    static float x[2048], y[256];
    mat_make(&W);
    backend_init();
    matvec_input(x, 2048);
    matvec(&W, y);
    return 0;                                    /* start.S ends the simulation */
}
