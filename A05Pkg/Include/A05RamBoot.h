// This RAM source is only for the isolated QEMU experiment. The kernel
// staging address is synthetic. LK provided the original A05 initrd range.
#ifndef A05_RAM_BOOT_H
#define A05_RAM_BOOT_H

#define A05_RAM_KERNEL_BASE  0x41000000ULL
#define A05_RAM_KERNEL_SIZE  0x01FD5A00ULL
#define A05_LK_INITRD_BASE   0x47C80000ULL
#define A05_LK_INITRD_SIZE   0x00BDC515ULL

#endif
