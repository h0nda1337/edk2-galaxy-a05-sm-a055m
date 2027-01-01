// The tail decoder has no register, file or block device interface.
#ifndef A05_TAIL_H
#define A05_TAIL_H

#include "ReadTest.h"

BOOLEAN
A05TailHeader (
  IN     CONST UINT8  *Primary,
  IN     UINT8        *Sector,
  OUT    UINT32       *Start,
  OUT    UINT32       *Span,
  IN OUT A05_CARD     *Card
  );

BOOLEAN
A05TailEntries (
  IN     CONST UINT8  *Primary,
  IN     CONST UINT8  *Entries,
  IN OUT A05_CARD     *Card
  );

BOOLEAN
A05TailRepeat (
  IN     CONST UINT8  *Copy,
  IN     BOOLEAN      Header,
  IN OUT A05_CARD     *Card
  );

BOOLEAN
A05TailResult (
  IN OUT A05_CARD  *Card
  );

VOID
A05TailShow (
  IN CONST A05_CARD  *Card,
  IN CONST UINT8     *Primary,
  IN UINT32          Stage,
  IN UINT32          Fault,
  IN BOOLEAN         DataMatch
  );

#endif
