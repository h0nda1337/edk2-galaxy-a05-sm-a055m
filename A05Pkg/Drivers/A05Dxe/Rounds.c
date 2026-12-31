// A05P9. Three short read rounds matching the One UI benchmark. Report
// nothing as a measurement until every row and host restoration succeed.
#include "ReadTest.h"
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>
#include <Library/TimerLib.h>

typedef struct {
  CONST CHAR8  *Label;
  UINT32       Bytes;
  UINT32       Count;
  BOOLEAN      Random;
} READ_PLAN;

typedef struct {
  UINT64  MilliMBs;
  UINT64  P50Ns;
  UINT64  P95Ns;
} READ_RESULT;

STATIC CONST READ_PLAN  Plan[] = {
  { "SEQ 1M",   SIZE_1MB,   16, FALSE },
  { "SEQ 128K", SIZE_128KB, 128, FALSE },
  { "RND 4K",   SIZE_4KB,   256, TRUE }
};

STATIC READ_RESULT  Results[3][ARRAY_SIZE (Plan)];
#ifdef A05_MSDC_OBSERVE
STATIC UINT32       CounterHz;
#ifdef A05_MSDC_PLL
STATIC CHAR8        PllText[2][16];
#endif
#endif

STATIC
UINT64
Median (
  IN UINT64  A,
  IN UINT64  B,
  IN UINT64  C
  )
{
  return MAX (MIN (A, B), MIN (MAX (A, B), C));
}

STATIC
BOOLEAN
Measure (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  IN CONST READ_PLAN        *Row,
  OUT UINT8                 *Buffer,
  IN CONST UINT8            *Reference,
  OUT READ_RESULT           *Result
  )
{
  UINT64  Start;
  UINT64  Begin;
  UINT64  Total;
  UINT64  Freq;
  UINT64  Elapsed;
  UINT64  Ticks[256];
  UINT32  Count;
  UINT32  Page;
  UINT32  Offset;
  UINT32  I;
  UINT32  J;

  Count = Row->Count;
  Freq  = Card->Frequency;
  if ((Count == 0) || (Count > ARRAY_SIZE (Ticks)) || (Freq < 1000000) || (Freq > 1000000000)) {
    Card->Failure = "READ PLAN";
    return FALSE;
  }
#ifdef A05_MSDC_SYSTEM
  if (!A05StageRow (Card, Buffer, Row->Bytes, Count, TRUE)) {
    return FALSE;
  }
#endif
  Page  = 8191;
  Start = GetPerformanceCounter ();
  for (I = 0; I < Count; I++) {
    Page   = (Page * 1664525U + 1013904223U) & 0xFFFFU;
    Offset = Row->Random ? Page * SIZE_4KB : I * Row->Bytes;
    Begin  = GetPerformanceCounter ();
#ifdef A05_MSDC_SYSTEM
    if (EFI_ERROR (Window->ReadBlocks (Window, Window->Media->MediaId,
                                      Offset / SECTOR_BYTES, Row->Bytes, Buffer + I * Row->Bytes))) {
#else
    if (EFI_ERROR (Window->ReadBlocks (Window, Window->Media->MediaId,
                                      Offset / SECTOR_BYTES, Row->Bytes, Buffer))) {
#endif
      return FALSE;
    }
    Elapsed = GetPerformanceCounter () - Begin;
    if ((Elapsed == 0) || (Elapsed > Freq) || (GetPerformanceCounter () - Start > 4 * Freq)) {
      Card->Failure = "TIMING LIMIT";
      return FALSE;
    }
#ifndef A05_MSDC_SYSTEM
    if ((Offset == 0) && (CompareMem (Buffer, Reference, SIZE_4KB) != 0)) {
      Card->Failure = "UNSTABLE READ";
      return FALSE;
    }
#endif
    Ticks[I] = Elapsed;
  }

  Total = GetPerformanceCounter () - Start;
  if ((Total == 0) || (Total > 5 * Freq)) {
    Card->Failure = "NO TIME";
    return FALSE;
  }
#ifdef A05_MSDC_SYSTEM
  if (!A05StageRow (Card, Buffer, Row->Bytes, Count, FALSE)) {
    return FALSE;
  }
#endif
  for (I = 1; I < Count; I++) {
    Elapsed = Ticks[I];
    for (J = I; (J != 0) && (Ticks[J - 1] > Elapsed); J--) {
      Ticks[J] = Ticks[J - 1];
    }
    Ticks[J] = Elapsed;
  }

  // Round throughput down and latency up. The 1 GHz counter bound and
  // one-second request bound keep both multiplications inside UINT64.
  Result->MilliMBs = ((UINT64)Row->Bytes * Count * Freq) / (Total * 1000U);
  Result->P50Ns    = (Ticks[(Count - 1) / 2] * 1000000000ULL + Freq - 1) / Freq;
  Result->P95Ns    = (Ticks[(Count * 95 + 99) / 100 - 1] * 1000000000ULL + Freq - 1) / Freq;
  return TRUE;
}

BOOLEAN
A05MeasureRounds (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  OUT UINT8                 *Buffer,
  IN CONST UINT8            *Reference
  )
{
  UINT32  Pass;
  UINT32  Row;
  CHAR8   Text[48];
  UINT64  Start;

  Start = GetPerformanceCounter ();
  for (Pass = 0; Pass < ARRAY_SIZE (Results); Pass++) {
    // Profile 9 supplies the first page in its caller. Profile 10 reads
    // another reference after the complete untimed verification pass.
#ifndef A05_MSDC_VERIFY
    if (Pass != 0)
#endif
    {
      if (EFI_ERROR (Window->ReadBlocks (Window, Window->Media->MediaId, 0, SIZE_4KB, Buffer))) {
        return FALSE;
      }
      if (CompareMem (Buffer, Reference, SIZE_4KB) != 0) {
        Card->Failure = "DMA MISMATCH";
        return FALSE;
      }
    }
    for (Row = 0; Row < ARRAY_SIZE (Plan); Row++) {
      AsciiSPrint (Text, sizeof (Text), "ROUND %u/3  %a", Pass + 1, Plan[Row].Label);
      A05Show (1, Text);
      if (!Measure (Card, Window, &Plan[Row], Buffer, Reference, &Results[Pass][Row])) {
        return FALSE;
      }
      if (GetPerformanceCounter () - Start > 12 * Card->Frequency) {
        Card->Failure = "ROUNDS LIMIT";
        return FALSE;
      }
    }
  }
#ifdef A05_MSDC_OBSERVE
  // Measure accepted the same 1 MHz..1 GHz counter for all three rounds.
  CounterHz = (UINT32)Card->Frequency;
#ifdef A05_MSDC_PLL
  AsciiSPrint (PllText[0], sizeof (PllText[0]), " K%08X", Card->PllWord);
  AsciiSPrint (PllText[1], sizeof (PllText[1]), " D%u Z%u", Card->OtherDivider, Card->HeaderBytes);
#endif
#endif
  return TRUE;
}

VOID
A05ReportRounds (
  VOID
  )
{
#ifdef A05_MSDC_OBSERVE
  CHAR8   Panel[ARRAY_SIZE (Plan)][64];
  CHAR8   *Text;
  UINTN   Length;
#else
  CHAR8   Text[64];
#endif
  UINT32  Row;
  UINT64  Rate;
  UINT64  P50;
  UINT64  P95;

  for (Row = 0; Row < ARRAY_SIZE (Plan); Row++) {
    Rate = Median (Results[0][Row].MilliMBs, Results[1][Row].MilliMBs, Results[2][Row].MilliMBs);
    P50  = Median (Results[0][Row].P50Ns, Results[1][Row].P50Ns, Results[2][Row].P50Ns);
    P95  = Median (Results[0][Row].P95Ns, Results[1][Row].P95Ns, Results[2][Row].P95Ns);
#ifdef A05_MSDC_OBSERVE
    Text = Panel[Row];
#endif
    AsciiSPrint (Text, 64, "%a %Lu.%03Lu MB/S P50 %Lu P95 %Lu NS",
                 Plan[Row].Label, Rate / 1000, Rate % 1000, P50, P95);
#ifdef A05_MSDC_OBSERVE
    // Append the timer rate to the shortest row. A truncated frequency
    // would change the interpretation of every result. Publish all or none.
    Length = AsciiStrLen (Text);
#ifdef A05_MSDC_PLL
    if (Row < ARRAY_SIZE (PllText)) {
      if (Length + AsciiStrLen (PllText[Row]) > 58U) {
        A05Show (1, "STOP  PANEL RANGE");
        return;
      }
      AsciiSPrint (Text + Length, sizeof (Panel[Row]) - Length, "%a", PllText[Row]);
    }
#endif
    if (Length > ((Row == 2) ? 48U : 58U)) {
      A05Show (1, "STOP  PANEL RANGE");
      return;
    }
    if (Row == 2) {
      AsciiSPrint (Text + Length, sizeof (Panel[Row]) - Length, " F%08X", CounterHz);
    }
#else
    A05Show (Row + 1, Text);
#endif
  }
#ifdef A05_MSDC_OBSERVE
  for (Row = 0; Row < ARRAY_SIZE (Panel); Row++) {
    A05Show (Row + 1, Panel[Row]);
  }
#endif
}
