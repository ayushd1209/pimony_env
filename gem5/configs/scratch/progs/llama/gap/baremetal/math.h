/* The three libm functions rope_init calls; bare-metal has no C library, libm.c provides them. */
#ifndef BAREMETAL_MATH_H
#define BAREMETAL_MATH_H

float powf(float x, float y);
float sinf(float x);
float cosf(float x);

#endif
