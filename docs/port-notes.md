# Port notes — A523 (sun55iw3) → A333 (sun65iw1)

How the upstream `fel-emmc.c` became the driver in `driver/`. The port
starts from the A523 original; everything not listed here is unchanged
— the whole SMHC command engine, the FIFO/PIO sector I/O, the card-init
sequence (CMD0 → CMD1 → CMD2 → CMD3 → CMD7 → CMD6), all five upstream
quirk fixes, the 400 kHz init clock and the 12 MHz speed upgrade with
400 kHz fallback, and the EXT_CSD safety design (read-modify-write
only; no code path may ever write PARTITION_CONFIG wholesale — a zeroed
BOOT_PARTITION_ENABLE permanently disables eMMC boot).

## SRAM layout (measured map wins over the original layout)

The A333's usable FEL SRAM was measured with a write/read sweep before
the layout was chosen: writable continuous `0x44000–0x65FFF`, writable
islands `0x6A000–0x6BFFF`; dead holes at `0x40000–0x43FFF`,
`0x66000–0x68FFF`, `0x6C000–0x6F000`; `0x69000` is the BROM scratchpad
(never target it); `0x70000` is unmapped and **wedges the FEL session**
(never touch it).

| Region | A523 original | A333 port | Notes |
|---|---|---|---|
| Code (load/exec) | 0x20000 | **0x4C000** | Start of the FEL payload window |
| Command block (16 B) | 0x2FFF0 | **0x56FF0** | Last 16 B before the data buffer |
| Data buffer | 0x30000, 128 KB | **0x57000–0x62FFF (48 KB)** | Must end below the 0x66000 hole |
| **MAX_SECTORS** | 128 | **96** | 48 KB ÷ 512 B; keep host chunks ≤ 96 |
| Stack top | 0x58000 | **0x66000** | Grows down into 0x63000–0x65FFF |
| Status mailbox | RTC_GP @ 0x07090100 | **0x6A000** (SRAM island) | 8 words: state, progress, diag0, diag1, write checkpoint, 3 spare |

The mailbox move matters: the original reports status through RTC
general-purpose registers, but the sun65iw1 RTC variant's GP offset is
unverified — the measured-writable SRAM island avoids the question
entirely. The provisional layout in early planning put the mailbox at
0x67000, which the sweep proved is a dead hole; the measured map won.

The BROM-SP preservation stub is unchanged apart from the SP constant:
save BROM SP, load our SP, call the work function, restore, return.

## Change table

| # | Change | A523 → A333 | Why |
|---|---|---|---|
| 1 | **SMHC2 base re-based** | `0x04022000` → **`0x0400A000`** | The tablet's own DTS. All macro users follow automatically — but `read_sector()` hardcodes raw literals (`0x04022038`, `0x04022200`, …) that had to be re-based individually. The easiest place for the port to go wrong; the pre-flight grep gate exists because of it. |
| 2 | CCU SMHC2 clock register | `0x02001838` → **`0x03008D20`**, write `0x80000000` | sun65iw1 CCU layout (confirmed against SyterKit's sun65iw1 headers): bit 31 = gate on, source HOSC 24 MHz. |
| 3 | CCU gate/reset (GAR) | `0x0200184C` → **`0x03008D2C`**; bits change: **bit 0 = AHB gate, bit 16 = RST_N** | The A523 bit layout (reset 18, gate 2) does not carry over. Init dance order kept: assert reset → gate off → clock write → gate on → deassert reset. |
| 4 | Pinmux registers | PC_CFG0 `0x02000060` → **`0x03000180`**, PC_CFG1 `0x02000064` → **`0x03000184`** | gpio-v4 layout (port stride 0x80 + base 0x80), not the classic 0x30 stride. CFG1 is read-modify-write: the Acer DTS puts the full SDC2 group on PC0–PC11, so PC8–PC11 are muxed and PC12–PC15 preserved. |
| 5 | Status channel | RTC_GP → **SRAM mailbox at 0x6A000** | See the layout section above. Semantics unchanged (state 0xAA done / 0xEE error, etc.). |
| 6 | Watchdog disable | **Omitted** | The original writes A523 WDT addresses; the sun65iw1 WDT mode-register offset is unverified, and payloads run ≲ 3 s. If a payload ever dies mid-run with the tablet resetting, the WDT is suspect #1. |
| 7 | **SDC2_MUX = 2** (v4) | was **3** in v1–v3 (the A523/A733 family value) | **The key finding of the port.** With mux 3 the pins were never connected to the controller and the card never answered CMD1. 2 is the sun65iw1 value. The constant is isolated as one `#define` precisely so it can be swept. |
| 8 | Pinctrl pull/drive RMW (v3) | PC_PUL0 low-24 = `0x555556`, PC_DRV0 low-24 = `0x55557F` (RMW, PC12–PC15 fields preserved) | Button-forced FEL means the BROM never attempted eMMC boot and never configured the SDC2 pins (they sat in power-on reset state: only PC2/PC3 pulled up). The driver therefore programs the Acer DTS values itself: PC0 pull-down, PC1–PC11 pull-up; PC0–PC2 drive 40, PC3–PC11 drive 20. Necessary hygiene — but note it did *not* fix CMD1 on its own; the mux (change 7) was the blocker. (Parked anomaly: the PC_DRV0 register did not read back the written value on this SoC; drive strength is not a plausible 400 kHz blocker and it was not chased.) |
| 9 | Bounded-poll hardening (v2) | Every init poll bounded **and checked**; new failure sub-codes 4/5/6; stage markers 0xA1–0xA9 in diag1 | v1 *hung* on first light: no single loop was unbounded, but nested worst cases multiplied (≈ 6×10⁸ MMIO polls: CMD1's 1,000 retries × the command layer's 500k no-response poll + 100k reset wait) and three bounded waits ignored exhaustion and marched on in a corrupt state. v2 fails cleanly with a sub-code and stage marker instead. |

## Version history in one paragraph each

- **v1** — the straight port (changes 1–6). Hung on first light.
- **v2** — hardening (change 9). Returned cleanly: state 0xEE,
  sub-code 2 (CMD1 never answered), stage 0xA5.
- **v3** — pull/drive configuration (change 8). Identical failure —
  which falsified the pull theory as the blocker and cleared the way
  to test the mux.
- **v4** — SDC2_MUX 3 → 2 (change 7). **Full pass:** state 0xAA,
  SEC_COUNT exact for the card, sector reads bit-exact. This is the
  working driver.

## Assumptions register

- **A1 — SDC2_MUX (resolved: 2).** No sun65iw1 pin table is public;
  the value was inferred from sibling SoCs (3, wrong) and settled by
  hardware test (2, right). If you port to another sun65iw1 board and
  CMD1 never answers, this constant is the first suspect.
- **A2 — CCU values.** Clock/GAR addresses and bit meanings verified
  in SyterKit's BSP-derived sun65iw1 sources and by clean register
  reads; their *effect* was untested until first light (now proven).
- **A3 — PC11 belongs to the SDC2 group.** From the tablet DTS pin
  groups (PC0–PC11). Harmless if wrong; v1+ runs 1-bit anyway.
- **A4 — SMHC internal register offsets are family-identical.** The
  DTS compatible is the same `sunxi-mmc-v4p6x` the upstream driver
  targets. A variant difference would also present as a CMD1 timeout
  — distinguishable from a mux failure only by trying A1's flip first.
- **A5 — No watchdog disable.** See change 6.
- **A6 — `-march=armv7-a` on an A73/A53 chip.** FEL payloads on this
  family execute in AArch32 (the BROM scratchpad content measured on
  the tablet was an A32 instruction). Kept identical to the proven
  upstream build.
- **A7 — `udelay` calibration.** The busy-loop delay was calibrated on
  the A523's FEL CPU clock; the A333's may differ, so delays are
  approximate. All uses are minimum-waits with generous margins; CMD1
  polling is count-based, not time-based.
- **A8 — SRAM sweep gaps.** The range 0x71000–0x100000 was never swept
  (0x70000 wedged the session and the range above it is completeness
  only). The layout stays entirely inside the *measured* writable
  regions, so the gap doesn't matter — nothing references any address
  ≥ 0x66000 except the mailbox island 0x6A000–0x6BFFF, which was
  measured writable word-by-word.
- **A9 — v2 bound choices.** The command-poll bound (100,000) and the
  CMD1 no-response bail (**50 consecutive transport failures** →
  sub-code 2) are engineering judgements, not datasheet values:
  CMD_DONE on a clocked controller asserts in µs–ms, so 100k MMIO
  polls is generous headroom; and the bail assumes a powered card
  always *answers* CMD1 (busy bit clear) while it initialises, per
  the JEDEC power-up flow — so 50 straight no-responses mean
  mux/clock/power, not a slow card. If a future run shows sub-code 2
  with stage 0xA5 on a card that later proves present, raise the bail
  limit toward the full 1,000 retries and measure per-attempt cost
  (A7) next.
