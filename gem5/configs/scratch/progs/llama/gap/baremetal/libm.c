/* powf, sinf, cosf for the bare-metal build: worked in double, rounded once to float, like a hosted libm. */

#include <stdint.h>
#include <math.h>                          /* baremetal/math.h when built with -Ibaremetal */

#define LN2  0.69314718055994530942
#define PIO2 1.57079632679489661923        /* pi / 2 */

/* Nearest integer, without libm's round(). */
static long nearest(double v) { return (long)(v + (v >= 0 ? 0.5 : -0.5)); }

/* e^y = 2^n e^r with |r| <= ln2/2; Taylor series in r. */
static double exp_d(double y)
{
    long n = nearest(y / LN2);
    double r = y - n * LN2, term = 1.0, sum = 1.0;
    for (int i = 1; i <= 14; i++) { term *= r / i; sum += term; }
    union { double d; uint64_t u; } two_n = { .u = (uint64_t)(1023 + n) << 52 };
    return sum * two_n.d;
}

/* ln x for x > 0: x = 2^e m with m in [sqrt(1/2), sqrt(2)), ln m = 2 atanh((m-1)/(m+1)). */
static double log_d(double x)
{
    union { double d; uint64_t u; } v = { .d = x };
    long e = (long)((v.u >> 52) & 0x7ff) - 1023;
    v.u = (v.u & 0x000fffffffffffffULL) | 0x3ff0000000000000ULL;    /* m in [1, 2) */
    if (v.d > 1.41421356237309504880) { v.d *= 0.5; e++; }
    double z = (v.d - 1.0) / (v.d + 1.0), z2 = z * z, term = z, sum = 0.0;
    for (int k = 1; k <= 25; k += 2) { sum += term / k; term *= z2; }
    return e * LN2 + 2.0 * sum;
}

/* x = q pi/2 + r with |r| <= pi/4: Taylor series for sin r and cos r, then turn by the quadrant q. */
static void sincos_d(double x, double *s, double *c)
{
    long q = nearest(x / PIO2);
    double r = x - q * PIO2, r2 = r * r;
    double ts = r, tc = 1.0, sn = r, cs = 1.0;
    for (int i = 1; i <= 10; i++) {
        ts *= -r2 / ((2 * i) * (2 * i + 1));  sn += ts;
        tc *= -r2 / ((2 * i - 1) * (2 * i));  cs += tc;
    }
    switch (q & 3) {
    case 0:  *s =  sn; *c =  cs; break;
    case 1:  *s =  cs; *c = -sn; break;
    case 2:  *s = -sn; *c = -cs; break;
    default: *s = -cs; *c =  sn; break;
    }
}

float powf(float x, float y) { return (float)exp_d((double)y * log_d((double)x)); }   /* x > 0 only */

float sinf(float x) { double s, c; sincos_d(x, &s, &c); return (float)s; }
float cosf(float x) { double s, c; sincos_d(x, &s, &c); return (float)c; }
