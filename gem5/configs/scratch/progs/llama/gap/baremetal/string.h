/* memset only, which GCC calls for zeroing loops; libc.c provides it. */
#ifndef BAREMETAL_STRING_H
#define BAREMETAL_STRING_H

#include <stddef.h>

void *memset(void *d, int c, size_t n);

#endif
