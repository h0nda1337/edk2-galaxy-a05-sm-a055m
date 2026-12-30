// Direct Linux arm64 Image entry. The FD header put the image base in x1.
// All writable state before stack selection stays inside the loaded image.
#include <AsmMacroLib.h>

ASM_FUNC(_ModuleEntryPoint)
  msr   daifset, #0xf
  mov   x19, x0
  mov   x20, x1
  mrs   x8, CurrentEL
  cmp   x8, #4
  b.eq  .Lel1
  cmp   x8, #8
  b.ne  .Lreject
  mrs   x9, sctlr_el2
  b     .Lcheck
.Lel1:
  mrs   x9, sctlr_el1
.Lcheck:
  // Reject an active translation regime or data cache without changing it.
  tbnz  x9, #0, .Lreject
  tbnz  x9, #2, .Lreject
  mrs   x10, mpidr_el1
  tst   x10, #0xffffff
  b.ne  .Lreject
  ubfx  x10, x10, #32, #8
  cbnz  x10, .Lreject

  // A TE section inside the FV may start at a non-vector-aligned offset.
  // One full aligned vector table fits in the 4 KiB branch area below.
  adr   x10, .Lvectors
  add   x10, x10, #2047
  and   x10, x10, #-2048
  cmp   x8, #4
  b.eq  .Lvector1
  msr   vbar_el2, x10
  b     .LcheckImage
.Lvector1:
  msr   vbar_el1, x10
.LcheckImage:
  msr   spsel, #1
  msr   tpidr_el0, xzr
  isb
  cbz   x19, .Lreject
  tst   x19, #7
  b.ne  .Lreject
  tst   x20, #4095
  b.ne  .Lreject
  MOV32 (w11, FixedPcdGet32 (PcdFdSize))
  adds  x12, x20, x11
  b.cs  .Lreject
  ldr   w13, [x20, #0x38]
  MOV32 (w14, 0x644d5241)
  cmp   w13, w14
  b.ne  .Lreject
  ldr   x13, [x20, #16]
  cmp   x13, x11
  b.ne  .Lreject
  ldr   w13, [x19]
  MOV32 (w14, 0xedfe0dd0)
  cmp   w13, w14
  b.ne  .Lreject
  ldr   w13, [x19, #4]
  rev   w13, w13
  cmp   w13, #40
  b.lo  .Lreject
  cmp   w13, #0x200000
  b.hi  .Lreject
  adds  x13, x19, x13
  b.cs  .Lreject
  cmp   x13, x20
  b.ls  .Lstart
  cmp   x19, x12
  b.lo  .Lreject

.Lstart:
  MOV32 (w13, FixedPcdGet32 (PcdFvSize))
  sub   x21, x12, x13
  mov   sp, x21
  mov   x29, xzr
  bl    ArmEnableVFP
  mov   x0, x21
  adr   x1, PeCoffLoaderImageReadFromMemory
  bl    ASM_PFX(A05RelocateSec)
  cbnz  x0, .Lreject
  // Preserve the display range and inventory on the old stack inside the FD.
  sub   sp, sp, #48
  mov   x22, sp
  mov   x0, x19
  mov   x1, x20
  mov   x2, x22
  bl    ASM_PFX(A05SelectPool)
  cbz   x0, .Lreject
  MOV32 (w3, FixedPcdGet32 (PcdSystemMemoryUefiRegionSize))
  add   x3, x0, x3
  mov   sp, x3
  mov   x3, x22
  mov   x2, x0
  mov   x1, x20
  mov   x0, x19
  bl    ASM_PFX(A05SecMain)
.Lreject:
  movz  xzr, #0xa051
  movk  xzr, #0xde01, lsl #16
.Lpark:
  wfe
  b     .Lpark
.Lexception:
  movz  xzr, #0xa052
  movk  xzr, #0xde02, lsl #16
  b     .Lpark

.balign 16
.Lvectors:
  .rept 1024
  b     .Lexception
  .endr
