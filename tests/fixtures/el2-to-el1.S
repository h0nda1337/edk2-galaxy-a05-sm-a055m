// Only the QEMU harness loads this prefix, never the packaged firmware.
// Keep virtualization enabled for SMC PSCI and hand off at EL1h as a
// bootloader with an idle EL2 would. The normal entry records CurrentEL.
.text
    mov     x9, #(1 << 31)
    msr     hcr_el2, x9
    isb
    mov     x9, #3
    msr     cnthctl_el2, x9
    msr     cntvoff_el2, xzr
    mov     x9, #0x33ff
    msr     cptr_el2, x9
    mrs     x9, icc_sre_el2
    orr     x9, x9, #8
    orr     x9, x9, #1
    msr     icc_sre_el2, x9
    isb
    mov     x9, #0x0800
    movk    x9, #0x30d0, lsl #16
    msr     sctlr_el1, x9
    mov     x9, #0x3c5
    msr     spsr_el2, x9
    adr     x9, .Lentry
    msr     elr_el2, x9
    mov     x9, xzr
    eret
.Lentry:
