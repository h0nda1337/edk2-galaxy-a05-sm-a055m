// Link the same AArch64 EDK II objects that went into the QEMU lab application.
// One case per fixed-size stdin record. No paths, device handles or MMIO.
#include <Library/A05StrobeLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  UINT32  Map[3];
  UINT32  Top;
  UINT32  Source;
  UINT32  Fault;
  UINT32  At;
  UINT32  Byte;
} INPUT;

typedef struct {
  INPUT         Test;
  EMMC_EXT_CSD  Reply;
  UINT32        Calls;
  UINT32        Seen[3];
  UINT32        Checks[8];
} MODEL;

static EFI_STATUS EFIAPI
Synthetic (VOID *Context, UINT32 Word, EMMC_EXT_CSD *Response)
{
  MODEL *m = Context;
  INPUT *a = &m->Test;
  UINT32 k = m->Calls++;
  UINT32 tap = (Word >> 10) & 31;
  UINT32 stage = k / 32;

  if (k >= 104 || ((Word ^ a->Top) & ~0x7c00U))
    exit(3);
  if (stage < 3) {
    if (m->Seen[stage] & (1U << tap))
      exit(4);
    m->Seen[stage] |= 1U << tap;
    if (!(a->Map[stage] & (1U << tap)))
      return EFI_CRC_ERROR;
  } else {
    m->Checks[k-96] = tap;
  }
  if (k == a->At) {
    switch (a->Fault) {
    case 1: return EFI_CRC_ERROR;
    case 2: return EFI_TIMEOUT;
    case 3: return EFI_DEVICE_ERROR;
    case 4: return EFI_WARN_STALE_DATA;
    case 5: memcpy(Response, &m->Reply, a->Byte); return EFI_SUCCESS;
    }
  }
  memcpy(Response, &m->Reply, sizeof(*Response));
  if (k == a->At && a->Fault == 6)
    ((UINT8 *)Response)[a->Byte] ^= 1;
  return EFI_SUCCESS;
}

static void
Run (MODEL *m)
{
  INPUT *a = &m->Test;
  A05_HS400_LINK link = { a->Source, 1800000, 700000, 8, a->Top, 0, 0 };
  A05_STROBE out;
  EMMC_EXT_CSD ref;
  const UINT32 sectors = 122142720;
  memset(&ref, 0, sizeof(ref));
  memcpy(ref.SecCount, &sectors, sizeof(sectors));
  ref.ExtCsdRev = 8;
  ref.HsTiming = 0x22;
  ref.DeviceType = 0x57;
  ref.PartitionConfig = 0x48;
  ref.BusWidth = 0xa5;
  switch (a->Fault) {
  case 7: ref.DeviceType = a->Byte; break;
  case 8: ref.ExtCsdRev = a->Byte; break;
  case 9: ref.HsTiming = a->Byte; break;
  case 10: ref.SecCount[3] ^= 1; break;
  case 11: ref.DataSectorSize = 1; break;
  case 12: ref.PartitionConfig |= 1; break;
  case 13: ref.ModeConfig = 1; break;
  case 14: ref.Reserved[15] = 1; break;
  case 15: link.SignalUv = a->At; break;
  case 16: link.CoreUv = a->At; break;
  case 17: link.Bits = a->Byte; break;
  }
  m->Reply = ref;
  m->Reply.HsTiming = (ref.HsTiming & 0xf0) | 3;
  m->Reply.BusWidth = 0;
  memset(&out, 0xff, sizeof(out));
  EFI_STATUS s = A05QualifyStrobe(&link, &ref, Synthetic, m, &out);
  if (s != EFI_SUCCESS && memcmp(&out, &(A05_STROBE){0}, sizeof(out)))
    exit(5);
  if (s == EFI_SUCCESS && memcmp(a->Map, out.Pass, sizeof(out.Pass)))
    exit(6);
  printf("%llu %u %u %u %u %u %u %u %u", (unsigned long long)s, m->Calls,
         out.CardHz, out.Divisor, out.Common, out.First, out.Count, out.Center, out.FinalDs);
  for (int j = 0; j < 8; j++)
    printf(" %u", m->Checks[j]);
  putchar('\n');
}

int main(void)
{
  for (;;) {
    MODEL model = {0};
    size_t n = fread(&model.Test, 1, sizeof(INPUT), stdin);
    if (n == 0)
      return ferror(stdin) ? 1 : 0;
    if (n != sizeof(INPUT) || model.Test.Byte >= 512)
      return 2;
    Run(&model);
  }
}
