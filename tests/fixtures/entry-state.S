// QEMU-only caller. No bytes from this file are put into an A05 image.
// The test host supplies Image, DTB and requested SCTLR bits at offset 64.
.text
.Lstart:
    msr daifset, #0xf
    adr x5, .Lstart
    b .Lprepare

    .org 0x40
    .quad 0, 0, 0
    .org 0x80
    .quad 0, 0, 0, 0, 0
    .org 0x100
.Lprepare:
    ldp x7, x0, [x5, #0x40]
    ldr x6, [x5, #0x50]
    mrs x4, CurrentEL
    add x8, x5, #0x1000
    mov x9, #0x44                 // Attr0 = Normal, non-cacheable
    mov x10, #25                  // 39-bit VA, start at level 1, 4 KiB granule
    orr x10, x10, #(1 << 23)
    dsb sy
    cmp x4, #4
    b.eq .Lel1
    cmp x4, #8
    b.ne .Lhalt

    tbz x6, #0, .Lcontrol2
    orr x10, x10, #(1 << 31)
    msr ttbr0_el2, x8
    msr mair_el2, x9
    msr tcr_el2, x10
    isb
.Lcontrol2:
    mrs x11, sctlr_el2
    bic x11, x11, #7
    bic x11, x11, #(1 << 12)
    orr x11, x11, x6
    msr sctlr_el2, x11
    isb
    mrs x11, sctlr_el2
    b .Ljump

.Lel1:
    tbz x6, #0, .Lcontrol1
    msr ttbr0_el1, x8
    msr mair_el1, x9
    msr tcr_el1, x10
    isb
.Lcontrol1:
    mrs x11, sctlr_el1
    bic x11, x11, #7
    bic x11, x11, #(1 << 12)
    orr x11, x11, x6
    msr sctlr_el1, x11
    isb
    mrs x11, sctlr_el1

.Ljump:
    mrs x12, daif
    stp x4, x11, [x5, #0x80]
    stp x7, x0, [x5, #0x90]
    str x12, [x5, #0xa0]
    dsb sy
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    br x7

.Lhalt:
    wfe
    b .Lhalt

    // One identity-mapped 1 GiB block covers the caller, Image and DTB.
    // Only negative tests start with translation already enabled.
    .org 0x1000
    .quad 0
    .quad 0x40000701
    .org 0x2000
