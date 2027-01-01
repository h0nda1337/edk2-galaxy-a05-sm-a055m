// Synthetic response generator for TimingSim. No board, disk or MMIO API.
#include <Library/A05TimingSim.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  UINT32 Fault, At, Index, Seed, Trace;
} INPUT;

typedef struct {
  INPUT Input;
  EMMC_EXT_CSD Card;
  UINT8 Page[A05_SIM_PAGE];
  UINT32 Count, Width, Cmd21, Strobes;
} MODEL;

_Static_assert(sizeof(INPUT) == 20, "input size");
_Static_assert(sizeof(A05_TIMING_FRAME) == 60, "frame size");

static UINT32
Tap(const A05_SIM_REGS *r)
{
  UINT32 cmd = r->TopCmd, dat = r->TopControl >> 2;
  if ((cmd & 0xfff) != (dat & 0xfff) || !(cmd & 0x800)) abort();
  if (cmd & 0x400) {
    if ((cmd & 0x3e0) != 0x3e0) abort();
    return 32 + (cmd & 31);
  }
  if (cmd & 31) abort();
  return (cmd >> 5) & 31;
}

static int
InWindow(MODEL *m, const A05_TIMING_FRAME *f)
{
  UINT32 tap, center, edge;
  const A05_SIM_REGS *r = &f->Target;
  if (f->Step == A05_FRAME_TUNE) {
    m->Cmd21++;
    tap = Tap(r);
    edge = (r->IoCon >> 1) & 1;
    if (edge != ((r->Patch0 >> 3) & 1) || edge != ((r->Patch2 >> 25) & 1)) abort();
    if (edge == (m->Input.Seed & 1)) return tap >= 8 && tap <= 16;
    return tap >= 38 && tap <= 50;
  }
  if (f->Step == A05_FRAME_STROBE) {
    m->Strobes++;
    center = (m->Input.Seed & 1) ? 19 : 14;
    tap = (r->TopDs >> 10) & 31;
    return tap >= center - 4 && tap <= center + 4;
  }
  return 1;
}

static EFI_STATUS EFIAPI
Observe(VOID *context, const A05_TIMING_FRAME *f, A05_TIMING_ACK *a, VOID *data, UINT32 size)
{
  MODEL *m = context;
  UINT32 cmd = f->Command & 63, v = (f->Arg >> 8) & 255;
  UINT32 i = m->Input.Index, fault = ++m->Count == m->Input.At ? m->Input.Fault : 0;
  if (m->Count > 529 || (f->Command & (1U << 13)) || (!!size != !!data)) abort();
  if (m->Input.Trace && fwrite(f, sizeof(*f), 1, stdout) != 1) abort();
  A05_TIMING_ACK ack = {f->Target, 1, 100000, f->TimeoutUs, cmd ? 0x900 : 0, size, 0};
  if (!InWindow(m, f)) {
    ack.Miss = 1;
    ack.Bytes = 0;
  }
  switch (cmd) {
  case 0:
    if (size || f->Arg || f->Blocks || !f->GatedCfg || f->Command) abort();
    break;
  case 6:
    if (size || f->Command != 0x386 || f->Blocks || f->TimeoutUs != 100000) abort();
    switch (f->Arg) {
      case 0x03b70201: case 0x03b70601: m->Width = v; break;
      case 0x03b90101: case 0x03b90201: case 0x03b90301: m->Card.HsTiming = v; break;
      default: abort();
    }
    break;
  case 13:
    if (f->Command != 0x8d || f->Arg != 65536 || f->Blocks || size) abort();
    break;
  case 8:
    if (size != 512 || f->Command != 0x02000888 || f->Arg || f->Blocks != 1) abort();
    if (!ack.Miss) {
      memcpy(data, &m->Card, size);
      ((UINT8 *)data)[183] = (UINT8)m->Count; // BUS_WIDTH is write-only.
    }
    break;
  case 18:
    if (size != 4096 || f->Command != 0x22001092 || f->Arg != 1490944 || f->Blocks != 8) abort();
    memcpy(data, m->Page, size);
    break;
  case 21:
    if (size != 128 || f->Command != 0x00800895 || f->Arg || f->Blocks != 1) abort();
    if (!ack.Miss) A05TuningPattern(data);
    break;
  default: abort();
  }
  if (cmd && f->GatedCfg) abort();
  switch (fault) {
  case 0: break;
  case 1:
    if (i >= sizeof(ack.Seen) * 8) abort();
    ((UINT8 *)&ack.Seen)[i / 8] ^= 1U << (i % 8);
    break;
  case 2: ack.ElapsedUs++; break;
  case 3: ack.Idle = 0; break;
  case 4: ack.Polls++; break;
  case 5: ack.R1 ^= 128; break;
  case 6: ack.Bytes ^= 1; break;
  case 7: return EFI_WARN_STALE_DATA;
  case 8: return EFI_CRC_ERROR;
  case 9: ack.Miss = 2; break;
  case 10:
    if (i >= size || ack.Miss) abort();
    ((UINT8 *)data)[i] ^= 1;
    break;
  case 11: ack.Polls = 0; break;
  case 12: return EFI_TIMEOUT;
  case 13: ack.Miss = 1; ack.Bytes = 0; break;
  case 14:
    if (i >= sizeof(ack.Seen)) abort();
    ((UINT8 *)&ack.Seen)[i] = ((UINT8 *)&a->Seen)[i];
    break;
  default: abort();
  }
  *a = ack;
  return EFI_SUCCESS;
}

static void
Run(INPUT input)
{
  MODEL m = {0};
  UINT32 x = input.Seed * 0x9e3779b9U;
  A05_SIM_REGS entry = {0x02200199, x, ~x, x ^ 0xc5a50e6cU,
                        x ^ 0xacf05001U, (x ^ 0x80000003U) & ~0x4000U, 0x12814};
  A05_HS400_LINK link = {0, 1800000, 700000, 8, 0x12814, 0xec4ec, 2};
  A05_SIM_RESULT result;
  BOOLEAN restored = TRUE;
  UINT32 sectors = 122142720;
  EMMC_EXT_CSD ref = {0};
  ref.ExtCsdRev = 8;
  ref.DeviceType = 0x57;
  ref.GenericCmd6Time = 10;
  ref.HsTiming = 1;
  memcpy(ref.SecCount, &sectors, sizeof(sectors));
  if (input.Fault == 15) {
    switch (input.Index) {
      case 0: entry.Cfg ^= 0x80; break;
      case 1: entry.Cfg ^= 0x100; break;
      case 2: entry.TopDs ^= 0x400; break;
      case 3: entry.TopControl |= 0x4000; break;
      case 4: link.Pcw++; break;
      case 5: link.PostCode++; break;
      case 6: link.TopDs ^= 1; break;
      case 7: ref.HsTiming = 2; break;
      case 8: ref.ExtCsdRev = 7; break;
      case 9: ref.GenericCmd6Time--; break;
      case 10: ref.DeviceType ^= 1; break;
      case 11: ref.CmdSet = 1; break;
      case 12: ref.ModeConfig = 1; break;
      case 13: ref.PartitionConfig = 1; break;
      case 14: ref.SecCount[0] ^= 1; break;
      case 15: link.SignalUv = 0; break;
      case 16: link.CoreUv--; break;
      case 17: link.SourceHz = 384000000; break;
      case 18: link.Bits = 4; break;
      case 19: ref.DataSectorSize = 1; break;
      case 20: ref.Reserved[15] = 1; break;
      case 21: entry.Cfg ^= 0x2; break;
      default: abort();
    }
  }
  m.Input = input;
  m.Width = 6;
  m.Card = ref;
  for (UINT32 i = 0; i < sizeof(m.Page); i++) m.Page[i] = (UINT8)(i * 53 + (i >> 7));
  UINT8 page[A05_SIM_PAGE];
  memcpy(page, m.Page, sizeof(page));
  memset(&result, 0xa5, sizeof(result));
  EFI_STATUS s = A05SimulateP15(&link, &ref, &entry, page, Observe, &m, &result, &restored);
  if (s != EFI_SUCCESS) {
    for (size_t i = 0; i < sizeof(result); ++i)
      if (((UINT8 *)&result)[i]) abort();
  }
  if (restored && (m.Width != 6 || m.Count != 529 || m.Cmd21 != 392 || m.Strobes != 104 ||
                   memcmp(&ref, &m.Card, sizeof(ref)) || memcmp(page, m.Page, sizeof(page)))) abort();
  UINT32 out[] = { (UINT32)s, (UINT32)(s >> 32), restored, m.Count, result.EntryHz, result.LowHz,
                   result.Hs200.CardHz, result.Hs400.CardHz, result.Hs200.Selected.Edge,
                   result.Hs200.Center, result.Hs400.Center };
  if (fwrite(out, sizeof(out), 1, stdout) != 1) abort();
}

int
main(void)
{
  INPUT in;
  size_t n;
  while ((n = fread(&in, 1, sizeof(in), stdin)) == sizeof(in)) Run(in);
  return n || ferror(stdin) || !feof(stdin) || ferror(stdout);
}
