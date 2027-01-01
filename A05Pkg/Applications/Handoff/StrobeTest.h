#ifndef A05_STROBE_TEST_H
#define A05_STROBE_TEST_H

#include <Uefi.h>

EFI_STATUS
A05StrobeTest (
  IN EFI_SYSTEM_TABLE  *Table
  );

EFI_STATUS
A05Hs200Test (
  IN EFI_SYSTEM_TABLE  *Table
  );

EFI_STATUS
A05LinkTest (
  IN EFI_SYSTEM_TABLE  *Table
  );

EFI_STATUS
A05TimingTest (
  IN EFI_SYSTEM_TABLE  *Table
  );

#endif
