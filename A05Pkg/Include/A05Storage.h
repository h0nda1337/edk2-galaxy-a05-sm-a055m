#ifndef A05_STORAGE_H
#define A05_STORAGE_H

// SM-A055M TCE A055MUBUGDZB2. Only the first host page is used.
#define A05_MSDC0_BASE    0x11230000U
#define A05_MSDC0_SIZE    0x10000U
#define A05_MSDC0_TOP     0x11CD0000U

// Only the clock profile uses these two adjacent, read-only status pages.
#define A05_TOPCKGEN      0x10000000U
#define A05_INFRACFG_AO   0x10001000U
#define A05_CLOCK_PAGES   (2 * SIZE_4KB)

#ifdef A05_MSDC_PLL
#define A05_APMIXED       0x1000C000U
#endif

#endif
