/* The C-library calls the build makes: malloc, aligned_alloc, fprintf, exit from the backends' setup; fwrite and memset from the compiler. */

#include <stdint.h>
#include <stdio.h>                       /* baremetal/stdio.h, stdlib.h, string.h when built with -Ibaremetal */
#include <stdlib.h>
#include <string.h>

extern char _heap_start[], _heap_end[];  /* from link.ld */
static char *heap_next = _heap_start;

/* Bump allocator: each block starts on a multiple of align (a power of 2); nothing is ever freed. */
void *aligned_alloc(size_t align, size_t n)
{
    char *p = (char *)(((uintptr_t)heap_next + align - 1) & ~(uintptr_t)(align - 1));
    if (p > _heap_end || n > (size_t)(_heap_end - p)) return NULL;
    heap_next = p + n;
    return p;
}

void *malloc(size_t n) { return aligned_alloc(64, n); }    /* every block on a 64 B cache line */

FILE *stderr;

/* No console: messages are dropped. GCC turns fprintf of a plain string into fwrite. */
int fprintf(FILE *f, const char *fmt, ...) { (void)f; (void)fmt; return 0; }
size_t fwrite(const void *p, size_t size, size_t n, FILE *f) { (void)p; (void)size; (void)f; return n; }

/* GCC turns zeroing loops into memset calls, also in the layer (att_sum); this flag stops it calling itself. */
__attribute__((optimize("no-tree-loop-distribute-patterns")))
void *memset(void *d, int c, size_t n)
{
    unsigned char *p = d;
    while (n--) *p++ = (unsigned char)c;
    return d;
}

/* gem5 stops with "m5_fail instruction encountered", so a failed run never looks like a finished one. */
void exit(int code)
{
    register uint64_t a0 __asm__("a0") = 0, a1 __asm__("a1") = (uint64_t)code;   /* delay, code */
    __asm__ volatile(".word 0x4400007B" :: "r"(a0), "r"(a1) : "memory");
    for (;;) {}
}
