/* Memory map (skip: plumbing): program at the DRAM base, then stack, heap and a 4 MB scrub area, all in the first 1 GB.
 * Same layout idea as gpt3_bm.ld, which explains the single segment and __global_pointer$. */

OUTPUT_ARCH(riscv)
ENTRY(_start)

PHDRS
{
  all PT_LOAD FLAGS(7);            /* one segment: gem5 zero-fills .bss after the file bytes */
}

SECTIONS
{
  . = 0x80000000;                  /* DRAM base */

  .text   : { *(.text._start) *(.text*) } :all
  .rodata : { *(.rodata*) *(.srodata*) } :all
  .data   : { *(.data*) } :all
  .sdata  : {
    __global_pointer$ = . + 0x800;  /* gp reaches +-2 KB around it */
    *(.sdata*)
  } :all
  .sbss   : { *(.sbss*) *(.scommon) } :all
  .bss    : { *(.bss*) *(COMMON) } :all

  . = ALIGN(16);
  _stack_top   = . + 0x10000;                /* 64 KB stack, growing down */
  _heap_start  = ALIGN(_stack_top, 64);      /* malloc hands out from here ... */
  _scrub_start = 0xBFC00000;                 /* ... up to the last 4 MB of the first 1 GB, read by the cache scrub */
  _heap_end    = _scrub_start;
}
