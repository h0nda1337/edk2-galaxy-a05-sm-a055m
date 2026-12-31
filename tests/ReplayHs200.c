// AArch64 Linux harness for the EDK II objects. No device files or I/O ports.
#include <Library/A05StrobeLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  UINT64  Map[2][3];
  UINT32  Source, Command, Control, Edge;
  UINT32  Fault, At, Byte, BadInput;
} INPUT;
_Static_assert(sizeof(INPUT) == 80, "Vector size");

typedef struct {
  INPUT  Test;
  UINT32 Calls;
  UINT32 Checks[8];
} MODEL;

static UINT8 Pattern[128];
static UINT8 Poison[128];

static EFI_STATUS EFIAPI
Synthetic (VOID *Context, const A05_HS200_PAD *Pad, UINT32 Opcode,
           UINT32 Argument, A05_CMD21_REPLY *Reply)
{
  MODEL *m = Context;
  INPUT *a = &m->Test;
  UINT32 k = m->Calls++;
  UINT32 edge = Pad->Edge;
  UINT32 cmd = Pad->Command & 4095;
  UINT32 tap = cmd & 1024 ? 32 + (cmd & 31) : (cmd >> 5) & 31;

  if (k >= 392 || edge > 1 || Opcode != 21 || Argument != 0)
    exit(3);
  // Decode through separate CMD and DAT fields. Neither bank may retain
  // an inactive delay from the supplied initial register values.
  if ((Pad->Command >> 12) != (a->Command >> 12) || !(cmd & 2048) ||
      (tap < 32 ? (cmd & 31) != 0 : ((cmd >> 5) & 31) != 31) ||
      ((Pad->Control ^ a->Control) & ~0x3ffcU) ||
      ((Pad->Control >> 2) & 4095) != cmd)
    exit(4);
  if (Reply->Bytes || Reply->R1 || memcmp(Reply->Pattern, Poison, 128))
    exit(5);
  if (k < 384) {
    UINT32 i = k % 64;
    UINT32 pass = k / 64 % 3;
    if (edge != k / 192 || (pass == 0 && tap != i) ||
        (pass == 1 && 63 - tap != i) ||
        (pass == 2 && ((tap + 64 - 7) * 5 % 64) != i))
      exit(6);
    if (!(a->Map[edge][pass] & (1ULL << tap)))
      return EFI_CRC_ERROR;
  } else {
    m->Checks[k-384] = edge * 64 + tap;
  }

  Reply->R1 = 0x900;
  Reply->Bytes = 128;
  if (k == a->At) {
    switch (a->Fault) {
    case 1: return EFI_CRC_ERROR;
    case 2: return EFI_TIMEOUT;
    case 3: return EFI_DEVICE_ERROR;
    case 4: return EFI_WARN_STALE_DATA;
    case 5: memcpy(Reply->Pattern, Pattern, a->Byte); return EFI_SUCCESS;
    case 7: Reply->R1 ^= 1U << (a->Byte & 31); break;
    case 8: Reply->Bytes = a->Byte; break;
    case 9: Reply->Bytes = 129; break;
    case 10: return EFI_NO_MEDIA;
    }
  }
  memcpy(Reply->Pattern, Pattern, 128);
  if (k == a->At && a->Fault == 6)
    Reply->Pattern[a->Byte] ^= 1;
  return EFI_SUCCESS;
}

static void
Run (MODEL *m)
{
  INPUT *a = &m->Test;
  A05_HS400_LINK link = { a->Source, 1800000, 700000, 8, 0x12814, 0, 0 };
  A05_HS200_PAD pad = { a->Command, a->Control, a->Edge };
  A05_HS200_RESULT out;
  EMMC_EXT_CSD ref;
  const UINT32 sectors = 122142720;
  memset(&ref, 0, sizeof(ref));
  memcpy(ref.SecCount, &sectors, sizeof(sectors));
  ref.ExtCsdRev = 8;
  ref.DeviceType = 0x57;
  ref.HsTiming = 2;
  if (a->BadInput == 6) ref.HsTiming = 1;
  if (a->BadInput == 7) link.Bits = 4;
  if (a->BadInput == 8) ref.PartitionConfig = 1;
  if (a->BadInput == 9) ref.ModeConfig = 1;
  if (a->BadInput == 10) ref.DeviceType &= ~0x10;
  memset(&out, 0xff, sizeof(out));
  EFI_STATUS s = A05QualifyHs200(a->BadInput == 1 ? NULL : &link,
                                 a->BadInput == 2 ? NULL : &ref,
                                 a->BadInput == 3 ? NULL : &pad,
                                 a->BadInput == 4 ? NULL : Synthetic,
                                 m, a->BadInput == 5 ? NULL : &out);
  if (a->BadInput == 5)
    memset(&out, 0, sizeof(out));
  if (s && memcmp(&out, &(A05_HS200_RESULT){0}, sizeof(out)))
    exit(7);
  printf("%llu %u %u %u %llu %llu %u %u %u %u %u %u", (unsigned long long)s, m->Calls,
         out.CardHz, out.Divisor, (unsigned long long)out.Common[0],
         (unsigned long long)out.Common[1], out.First, out.Count, out.Center,
         out.Selected.Edge, out.Selected.Command, out.Selected.Control);
  for (int j = 0; j < 8; j++)
    printf(" %u", m->Checks[j]);
  putchar('\n');
}

int main(void)
{
  A05TuningPattern(Pattern);
  for (int i = 0; i < 128; i++)
    Poison[i] = ~Pattern[i];
  if (fwrite(Pattern, 1, sizeof(Pattern), stdout) != sizeof(Pattern))
    return 1;
  for (;;) {
    MODEL model = {0};
    size_t n = fread(&model.Test, 1, sizeof(INPUT), stdin);
    if (!n)
      return ferror(stdin) ? 1 : 0;
    if (n != sizeof(INPUT) || model.Test.Byte >= 128)
      return 2;
    Run(&model);
  }
}
