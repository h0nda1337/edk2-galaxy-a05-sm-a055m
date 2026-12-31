// AArch64 userspace harness for the EDK II library objects. All data is synthetic.
#include <Library/A05LinkSim.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  UINT32 Source, Start, Timeout, Fault, At, Byte;
  UINT32 Pcw, PostCode, EntryDivisor;
  UINT32 FastHz, LowHz, EntryHz;  // Independently calculated by the oracle.
} INPUT;

typedef struct {
  INPUT Test;
  EMMC_EXT_CSD Card;
  UINT8 Page[A05_SIM_PAGE];
  UINT32 Mode, Hz, Width, Fast, Pending;
  UINT32 Steps, Cmd21, Strobe, Calls;
  UINT32 Log[35][6];
} MODEL;

_Static_assert(sizeof(INPUT) == 48, "Input vector");

static UINT32
Fault(MODEL *m)
{
  ++m->Calls;
  return m->Calls == m->Test.At ? m->Test.Fault : 0;
}

static EFI_STATUS
Transport(UINT32 fault)
{
  if (fault == 1) return EFI_TIMEOUT;
  if (fault == 2) return EFI_WARN_STALE_DATA;
  return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI
Step(VOID *context, const A05_SIM_REQUEST *request, A05_SIM_REPLY *reply)
{
  MODEL *m = context;
  UINT32 f = Fault(m), event = request->Event, value = request->Value;
  // A bad HS400 page followed by a second, fatal error during the return.
  if (m->Test.Fault == 12 && event == A05SimPage && m->Mode == A05SimHs400) f = 9;
  if (f == 12) f = 1;
  if (m->Steps >= 35 || (m->Pending && event != A05SimHost)) abort();
  UINT32 *row = m->Log[m->Steps++];
  row[0] = event;
  row[1] = value;
  row[2] = request->Hertz;
  row[3] = request->TimeoutUs;
  row[4] = m->Cmd21;
  row[5] = m->Strobe;
  if (Transport(f) != EFI_SUCCESS) return Transport(f);
  reply->R1 = 0x900U;
  reply->Idle = 1;
  reply->ElapsedUs = request->TimeoutUs;
  reply->Bytes = 0;
  switch (event) {
  case A05SimHost:
    m->Mode = value;
    m->Hz = request->Hertz;
    if (value == A05SimHs400) {
      if (m->Width != 6 || m->Card.HsTiming != 3 || m->Cmd21 != 392) abort();
    } else if (value == A05SimHs200) {
      if (m->Width != 2 || m->Card.HsTiming != 2) abort();
    } else if (m->Width != (value == A05SimSdr ? 2U : 6U) || m->Card.HsTiming != 1) {
      abort();
    }
    m->Pending = 0;
    break;
  case A05SimTiming:
    if ((value == 3 && m->Width != 6) || (value == 2 && m->Width != 2)) abort();
    m->Card.HsTiming = value;
    m->Pending = 1;
    break;
  case A05SimWidth:
    if (m->Card.HsTiming != 1 || m->Hz != m->Test.LowHz) abort();
    m->Width = value;
    m->Pending = 1;
    break;
  case A05SimStatus:
    break;
  case A05SimExt:
  case A05SimPage: {
    const UINT8 *source = event == A05SimExt ? (const UINT8 *)&m->Card : m->Page;
    reply->Bytes = event == A05SimExt ? sizeof(m->Card) : sizeof(m->Page);
    if ((f == 9 || f == 10) && m->Test.Byte >= reply->Bytes) abort();
    if (f == 10) {
      // Leave exactly one byte untouched but claim a complete reply.
      memcpy(reply->Data, source, m->Test.Byte);
      memcpy(reply->Data + m->Test.Byte + 1, source + m->Test.Byte + 1,
             reply->Bytes - m->Test.Byte - 1);
    } else {
      memcpy(reply->Data, source, reply->Bytes);
      if (f == 9) reply->Data[m->Test.Byte] ^= 1U;
    }
    break;
  }
  default:
    abort();
  }
  reply->Mode = m->Mode;
  reply->Hertz = m->Hz;
  if (f == 3) reply->Idle = 0;
  if (f == 4) reply->R1 ^= 0x80;
  if (f == 5) reply->Mode ^= 1;
  if (f == 6) reply->Hertz++;
  if (f == 7) reply->Bytes ^= 1;
  if (f == 8) reply->ElapsedUs++;
  return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI
Tune(VOID *context, const A05_HS200_PAD *pad, UINT32 cmd, UINT32 arg, A05_CMD21_REPLY *reply)
{
  MODEL *m = context;
  UINT32 f = Fault(m);
  if (m->Pending || m->Mode != A05SimHs200 || m->Hz != m->Fast || m->Strobe ||
      m->Cmd21 >= 392 || cmd != 21 || arg || pad->Edge > 1) abort();
  m->Cmd21++;
  if (Transport(f) != EFI_SUCCESS) return Transport(f);
  reply->R1 = 0x900;
  reply->Bytes = A05_CMD21_BYTES;
  A05TuningPattern(reply->Pattern);
  if (f == 9) reply->Pattern[127] ^= 1;
  return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI
Ds(VOID *context, UINT32 word, EMMC_EXT_CSD *reply)
{
  MODEL *m = context;
  UINT32 f = Fault(m);
  if (m->Pending || m->Mode != A05SimHs400 || m->Hz != m->Fast || m->Cmd21 != 392 ||
      m->Strobe >= 104 || (word & ~A05_DS_MASK) != 0x10014) abort();
  m->Strobe++;
  if (Transport(f) != EFI_SUCCESS) return Transport(f);
  memcpy(reply, &m->Card, sizeof(*reply));
  if (f == 9) reply->DeviceType ^= 1;
  return EFI_SUCCESS;
}

static void
Run(INPUT *a)
{
  MODEL m = {0};
  A05_SIM_MODEL ops = { Step, Tune, Ds, &m, a->EntryDivisor };
  A05_HS400_LINK link = { a->Source, 1800000, 700000, 8, 0x12814, a->Pcw, a->PostCode };
  A05_HS200_PAD pad = { 0xacf05001, 0x80000003, 0 };
  A05_SIM_RESULT out;
  BOOLEAN restored = TRUE;
  EMMC_EXT_CSD ref = {0};
  UINT32 sectors = 122142720;
  m.Test = *a;
  m.Mode = a->Start;
  m.Width = a->Start == A05SimSdr ? 2 : 6;
  m.Fast = a->FastHz;
  m.Hz = a->EntryHz;
  ref.ExtCsdRev = 8;
  ref.HsTiming = 1;
  ref.DeviceType = 0x57;
  ref.GenericCmd6Time = a->Timeout;
  memcpy(ref.SecCount, &sectors, sizeof(sectors));
  if (a->Fault == 11) {
    switch (a->Byte) {
    case 0: link.SignalUv = 0; break;
    case 1: link.Bits = 4; break;
    case 2: link.CoreUv--; break;
    case 3: ref.DeviceType &= ~0x40; break;
    case 4: ref.HsTiming = 2; break;
    case 5: ref.HsTiming |= 0x10; break;
    case 6: ref.ModeConfig = 1; break;
    case 7: ref.Reserved[15] = 1; break;
    case 8: ref.CmdSet = 1; break;
    case 9: ref.PartitionConfig = 1; break;
    case 10: pad.Edge = 2; break;
    case 11: pad.Control |= 0x4000; break;
    case 12: ref.SecCount[0] ^= 1; break;
    case 13: link.TopDs ^= 1; break;
    case 14: ops.Ext = NULL; break;
    case 15: ops.Cmd21 = NULL; break;
    case 16: ops.Step = NULL; break;
    default: abort();
    }
  }
  m.Card = ref;
  for (UINT32 i = 0; i < sizeof(m.Page); i++) m.Page[i] = (UINT8)(i * 37 + (i >> 7));
  UINT8 reference[A05_SIM_PAGE];
  memcpy(reference, m.Page, sizeof(reference));
  memset(&out, 0xA5, sizeof(out));
  EFI_STATUS status = A05SimulateLink(&link, &ref, a->Start, &pad, reference, &ops, &out, &restored);
  if (status != EFI_SUCCESS) {
    for (size_t i = 0; i < sizeof(out); ++i) if (((UINT8 *)&out)[i]) abort();
  }
  if (status == EFI_SUCCESS && (out.EntryHz != a->EntryHz || out.LowHz != a->LowHz)) abort();
  if (restored && (m.Mode != a->Start || m.Card.HsTiming != 1 || m.Hz != a->EntryHz ||
                   m.Width != (a->Start == A05SimSdr ? 2U : 6U) || m.Pending ||
                   memcmp(reference, m.Page, sizeof(m.Page)) || memcmp(&m.Card, &ref, sizeof(ref)))) abort();
  printf("%llu %u %u %u %u %u %u %u %u %u %u", (unsigned long long)status,
         restored, m.Steps, m.Cmd21, m.Strobe, out.LowHz, out.Hs200.CardHz, out.Hs400.CardHz,
         out.Hs400.Divisor, out.Hs200.Center, out.Hs400.Center);
  if (a->Fault == 0 && status == EFI_SUCCESS) {
    for (UINT32 i = 0; i < m.Steps; ++i)
      for (unsigned j = 0; j < 6; ++j) printf(" %u", m.Log[i][j]);
  }
  putchar('\n');
}

int
main(void)
{
  INPUT a;
  while (fread(&a, 1, sizeof(a), stdin) == sizeof(a)) Run(&a);
  return ferror(stdin) || !feof(stdin) || ferror(stdout);
}
