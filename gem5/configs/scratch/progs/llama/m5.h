/* gem5 stats markers. Each dump writes one block of stats.txt. No-ops off RISC-V, so the laptop build is unchanged. */
#ifndef M5_H
#define M5_H

#include <stdint.h>

#ifdef __riscv
/* a0 = delay, a1 = period, both 0 = now and once; encodings as in gpt3_blas_scrub.c:49-57 */
static inline void m5_reset_stats(void)          /* zero the stats: the timer starts */
{
    register uint64_t a0 __asm__("a0") = 0, a1 __asm__("a1") = 0;
    __asm__ volatile(".word 0x8000007B" :: "r"(a0), "r"(a1) : "memory");
}
static inline void m5_dump_reset_stats(void)     /* write one stats block, then zero */
{
    register uint64_t a0 __asm__("a0") = 0, a1 __asm__("a1") = 0;
    __asm__ volatile(".word 0x8400007B" :: "r"(a0), "r"(a1) : "memory");
}
#else
static inline void m5_reset_stats(void) {}
static inline void m5_dump_reset_stats(void) {}
#endif

#endif
