// Read-only SEC inventory and an image-local UEFI memory map snapshot.
#ifndef A05_MEMORY_REPORT_H
#define A05_MEMORY_REPORT_H

#include <Base.h>

typedef struct {
  UINT64  Banks;
  UINT64  DeclaredBytes;
  UINT64  PoolBase;
  UINT64  PoolSize;
} A05_MEMORY_INVENTORY;

// The self-test fills its parent's report while the test page and the map
// buffer are still allocated. All values describe this one instant.
#define A05_REPORT_SIGNATURE  SIGNATURE_64 ('A','0','5','M','E','M','0','1')
#define A05_MAP_LIMIT         128

typedef struct {
  UINT64  Start;
  UINT64  Pages;
  UINT64  Type;
} A05_MEMORY_ITEM;

typedef struct {
  UINT64                Signature;
  A05_MEMORY_INVENTORY  Inventory;
  UINT64                Count;
  UINT64                FreePages;
  UINT64                LargestFree;
  UINT64                TestPage;
  A05_MEMORY_ITEM       Map[A05_MAP_LIMIT];
} A05_MEMORY_REPORT;

#endif
