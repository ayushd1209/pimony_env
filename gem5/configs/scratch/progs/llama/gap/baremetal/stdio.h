/* fprintf(stderr, ...) only, the backends' out-of-memory message; libc.c provides it. */
#ifndef BAREMETAL_STDIO_H
#define BAREMETAL_STDIO_H

#include <stddef.h>

typedef struct FILE FILE;
extern FILE *stderr;
int fprintf(FILE *f, const char *fmt, ...);
size_t fwrite(const void *p, size_t size, size_t n, FILE *f);   /* what GCC turns fprintf of a plain string into */

#endif
