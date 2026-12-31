// Lab only. Check the exact rational frequency before reporting nominal
// integer Hz. No lookup, programming or selection of a PLL register.
#ifndef A05_STROBE_PLL_H
#define A05_STROBE_PLL_H

STATIC
BOOLEAN
A05PllRate (
  IN CONST A05_HS400_LINK  *Link,
  IN UINT32                Divisor,
  IN UINT32                Minimum,
  IN UINT32                Maximum,
  OUT UINT32               *Hertz
  )
{
  UINT64  Numerator;
  UINT64  Denominator;

  if ((Link->SourceHz != 0) || (Link->Pcw == 0) || (Link->Pcw >= 0x3FFFFFU) ||
      (Link->PostCode > 7) || (Divisor == 0) || (Divisor > 12)) {
    return FALSE;
  }
  Numerator = 26000000ULL * Link->Pcw;
  if ((Numerator < (1500000000ULL << 14)) || (Numerator > (3800000000ULL << 14))) {
    return FALSE;
  }

  // The largest product is below 2^57 even with a UINT32 frequency limit.
  Denominator = (1ULL << (14 + Link->PostCode)) * Divisor;
  if ((Numerator < Minimum * Denominator) || (Numerator > Maximum * Denominator)) {
    return FALSE;
  }
  *Hertz = (UINT32)((Numerator + Denominator - 1) / Denominator);
  return TRUE;
}

#endif
