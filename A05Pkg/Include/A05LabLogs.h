#ifndef A05_LAB_LOGS_H
#define A05_LAB_LOGS_H

#include <Base.h>

// Only the six mapped Samsung log buffers are shared with the guest.
// Their ranges must each be exclusive in the LK handoff and identical in
// the model DTB. No register or device memory is imported from the phone.
STATIC CONST struct {
  CHAR8   Compatible[32];
  UINT32  Base;
  UINT32  Size;
} mA05Logs[] = {
  { "samsung,secdbg-kernel-log",   0x46c00000, 0x200000 },
  { "samsung,secdbg-last-klog",    0x46e00000, 0x200000 },
  { "samsung,secdbg-pmsg-log",     0x47000000, 0x400000 },
  { "samsung,secdbg-auto-comment", 0x47500000, 0x010000 },
  { "samsung,secdbg-extra-info",   0x47610000, 0x1e0000 },
  { "samsung,secdbg-pcpureg",      0x477f0000, 0x010000 }
};

#endif
