/* The stdlib calls the backends make; libc.c provides them. */
#ifndef BAREMETAL_STDLIB_H
#define BAREMETAL_STDLIB_H

#include <stddef.h>

void *malloc(size_t n);
void *aligned_alloc(size_t align, size_t n);
_Noreturn void exit(int code);

#endif
