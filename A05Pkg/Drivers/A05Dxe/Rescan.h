// P18. A bounded, in-memory comparison of three reads, never an alternative GPT.
#ifndef A05_RESCAN_H
#define A05_RESCAN_H

#include "ReadTest.h"

CONST UINT8 *
A05TailSaved (
  OUT UINT32  *Fields
  );

BOOLEAN
A05RescanBegin (
  IN CONST UINT8  *Primary,
  IN CONST UINT8  *Backup,
  IN UINT32       Fields
  );

BOOLEAN
A05RescanInspect (
  IN CONST UINT8  *Primary,
  IN CONST UINT8  *Backup,
  IN OUT UINT8    *Scratch
  );

VOID
A05RescanConfirmed (
  VOID
  );

BOOLEAN
A05RescanResult (
  IN OUT A05_CARD  *Card
  );

#ifdef A05_QEMU_SCSI
UINT32
A05VerifiedScsiReads (
  VOID
  );
#endif

VOID
A05RescanShow (
  IN CONST A05_CARD  *Card,
  IN UINT32          Stage,
  IN UINT32          Fault,
  IN BOOLEAN         DataMatch,
  IN UINT32          Fields
  );

#endif
