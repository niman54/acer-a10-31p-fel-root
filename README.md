# Rooting the Acer Iconia Tab A10-31P (Allwinner A333) via FEL

A start-to-finish technical write-up of obtaining Magisk root on an Acer
Iconia Tab A10-31P whose bootloader cannot be unlocked by any standard
method, by porting a bare-metal eMMC driver that runs in the SoC's mask-ROM
FEL mode.

> **Result (2026-12-14): root proven.** The tablet booted the patched
> `init_boot_a` first try, `verifiedbootstate` flipped green → orange,
> `flash.locked` flipped 1 → 0, and `adb shell su -c id` returned
> `uid=0(root) … context=u:r:magisk:s0`. Userdata was never written, so no
> data was lost — unlike a normal bootloader unlock, which factory-wipes.
> Slot B and the stock vbmeta were never touched.

> **Do it yourself:** [TUTORIAL.md](TUTORIAL.md) is the numbered,
> follow-along version of this write-up — every command, every check,
> every stop condition, in execution order. The scripts it uses
> (FEL dump/write tools, the Secure Storage inspector, and the unlock
> image builder) are in [tools/](tools/).

---

## 1. The device

Everything in this table was read from the device itself (ADB properties,
recovery logs, its own device tree, and later its own eMMC), not from
marketing material or model-number guesswork. That distinction mattered:
early assumptions about this tablet's silicon were wrong (see §2).

| | |
|---|---|
| Model | Acer Iconia Tab A10-31P |
| Codename / board | A10P2 / "earth" |
| SoC | Allwinner A333 (`sun65iw1p1`), 5-core (1× Cortex-A73 + 4× Cortex-A53 @ 1.8 GHz) |
| RAM / storage | 4 GB LPDDR4X / 64 GB eMMC |
| Android | 15, build `AP3A.241105.008`, `user/release-keys`, security patch 2025-06-05 |
| Kernel | `6.6.66-android15-8` (GKI) |
| Layout | A/B, no separate recovery partition; active slot `_a` |
| Bootloader state (stock) | `flash.locked=1`, vbmeta `device_state=locked`, `verifiedbootstate=green` |

The partition layout is the standard Android 15 GKI arrangement: `boot_a/b`,
`vendor_boot_a/b`, `init_boot_a/b`, `super`, six `vbmeta` partitions, `dtbo`,
and so on — 28 GPT entries in total. On this layout the generic ramdisk lives
in **`init_boot`**, which makes `init_boot_a` the Magisk target. Patching
`boot` instead is the classic bootloop error on this generation.

One red herring worth recording: `sys.oem_unlock_allowed` reads `1` on this
device. It means nothing — see the fastboot verdict below.

## 2. Why every standard route is a dead end

Each of these was tested or checked against evidence, not assumed:

- **mtkclient — wrong silicon.** mtkclient speaks MediaTek BROM protocol.
  This tablet is Allwinner (`ro.soc.model` = A333). There is no MediaTek
  BROM, no seccfg, nothing for mtkclient to talk to. (An early unverified
  "MediaTek-based" premise cost an evening. Confirm the chip from the device
  before tooling up.)
- **Fastboot unlock — refused by design.** The tablet does enumerate in
  bootloader fastboot, but `getvar all` is refused with
  `FAILED (remote: ':secure mode, fastboot limited used')`. On this
  Allwinner family the standard `flashing unlock` mechanism is ignored;
  the unlock state lives in a proprietary Secure Storage area on the eMMC
  (see §10), not in anything fastboot can reach. The OEM-unlock toggle
  being on changes none of this.
- **PhoenixSuit — nothing to flash.** Allwinner's own tool only flashes
  complete, signed vendor firmware packages, and it wipes the device.
  Acer publishes no firmware image for the A10-31P (its support page offers
  documents and manuals only), so there is no package to feed it.
- **Public guides / firmware — none exist.** No XDA or forum root guide, no
  published firmware for this model. The commercial EFT tool lists the
  A10P2 for MTP FRP reset only — not root, not flashing. (One community
  partition dump of this exact build does exist; it became a reference
  source — and a cautionary tale — in §9.)

That leaves exactly one door: the mask-ROM recovery mode every Allwinner
chip ships with.

## 3. The FEL route and the reference method

Allwinner BROMs expose **FEL**: a USB recovery protocol (device enumerates
as VID:PID `1f3a:efe8`) that can read/write SRAM and execute small payloads
there. FEL lives in mask ROM, so it cannot be bricked or patched away by
anything written to the eMMC — it is always available as a recovery path.

The method we follow was proven by
**[chrislennon/A523-root](https://github.com/chrislennon/A523-root)**, which
achieved real Magisk root on a sibling chip, the Allwinner A523/T527
(`sun55iw3`), in a locked tablet (a Jeazans KT1016, Android 14). The shape
of the method:

1. Enter FEL.
2. Run a tiny bare-metal eMMC driver from SRAM — FEL code runs as
   Non-Secure SVC, and TrustZone silently drops its DRAM writes, so the
   driver must live entirely in SRAM and talk to the SMHC (SD/MMC host
   controller) directly, in PIO/FIFO mode.
3. Dump `init_boot_a`.
4. Patch the dump with Magisk.
5. Flash the patched image back.
6. Flip the bootloader-unlock state where it actually lives: two items in
   the eMMC's Secure Storage area — `fastboot_status_flag="unlocked"` and
   `device_unlock="unlock"` (the area is identified by map magic
   `0x17253948`; the reference unlock tool refuses to touch a region whose
   magic doesn't match).
7. Boot with the **original vbmeta, flags `0x00`, untouched**. On this
   bootloader family a vbmeta with flags `0x02` (verification disabled)
   hard-halts with a "device corrupt" error instead of helping; with the
   Secure Storage unlock in place, stock vbmeta produces an AVB
   warn-and-continue boot.

The A523 is a generation older than the A333. Every address in the
reference driver is A523-specific, so what follows is a **port**, not a
procedure: the architecture, command engine, and quirk fixes carry over;
every base address, clock register, and pin configuration had to be
re-derived for `sun65iw1` and verified on hardware.

Other credits where the records rely on them:

- **[xfel](https://github.com/xboot/xfel)** (xboot) — the FEL host tool
  used for almost everything below.
- **[SyterKit](https://github.com/YuzukiTsuru/SyterKit)** — its
  BSP-derived `sun65iw1` headers and drivers were the cross-check for the
  CCU and pinctrl register layouts, and later the authority that cleared
  the CCU as a suspect (§8).
- **The community sysdump** (`github.com/m1ndflay3r/a10-31p_sysdump`) — a
  partition dump of this exact model/build, used as reference firmware.
  Its own Magisk-patched image was never used; see §9 for why even its
  *stock* image turned out not to be flashable onto our unit.
- **Magisk** (topjohnwu) — v31.1, patched in via its own `boot_patch.sh`
  (§9).

## 4. Groundwork: what desk research established

### 4.1 xfel already supports this chip — with one trap

Upstream xfel contains `chips/a537_a333.c` and detects the chip natively:
the FEL version handshake reports

```
AWUSBFEX ID=0x00191900(A537/A333) dflag=0x44 dlength=0x08 scratchpad=0x00069000
```

xfel's `read32`/`write32` (implemented with tiny stubs executed at the
BROM scratchpad) give arbitrary MMIO access with no SRAM table and no
`sunxi-fel` `soc_info` entry. (sunxi-fel, by contrast, knows the SoC ID
`0x1919` not at all — it answers `soc=00001919` with no SRAM data.)

**Trap:** xfel's `sid` command reads address `0x03006200` — boilerplate
copied from its A523 chip file, whose memory map does not apply here. On
`sun65iw1` the SID is at `0x03408000`, with the chip ID at `+0x200`. Never
use `xfel sid` on this chip; read `0x03408200` directly. (We did; the chip
ID read back stable and non-zero, and the `secure_status` field at
`0x034080A0` read `0x00000001`. The value of the chip ID itself is a
device-unique identifier and is not reproduced in this write-up.)

### 4.2 The sun65iw1 peripheral map is reorganized

The classic A523/A733 map (PIO `0x02000000`, SMHC2 `0x04022000`, …) does
**not** apply to this generation. The map below is taken from the tablet's
own device tree and independently confirmed by SyterKit's `sun65iw1`
sources:

| Block | sun65iw1 base |
|---|---|
| GPIO / pinctrl | `0x03000000` |
| CCU | `0x03008000` |
| Watchdog | `0x03010000` |
| SYSCTRL | `0x03200000` |
| SID | `0x03408000` |
| SMHC2 (eMMC) | **`0x0400A000`** |
| SDC2 pins | Port C, PC0–PC11 |

SMHC2's clocks in the device tree are CCU indices (module clock #99, bus
gate #100, reset #19); converting them to registers via the sun65iw1 CCU
layout gives: module clock register `0x03008D20` (write `0x80000000` —
gate on, 24 MHz HOSC source), and the gate/reset register (GAR)
`0x03008D2C` with **bit 0 = AHB gate, bit 16 = reset**. Pinctrl uses the
GPIO_V4 layout (0x80 stride per port): `PC_CFG0 = 0x03000180`,
`PC_CFG1 = 0x03000184`, `PC_DRV0 = 0x030001A0`, `PC_PUL0 = 0x030001B0`.
The one value desk research could *not* settle was the pinctrl function
number ("mux") for the `sdc2` function on Port C — inferred as 3 from the
A523 (hardware-proven) and the A733 manual. That inference was wrong, and
finding out cost three driver builds (§8). On `sun65iw1` the value is
**2**.

The tablet's own boot properties later corroborated the eMMC hookup from
a second direction: `ro.boot.boot_devices` lists `400a000.sdmmc`.

### 4.3 The FEL payload window and the measured SRAM map

Two independent sources (the vendor A333 SDK's FEL script and SyterKit's
eFEX defconfig) put the FEL payload window at **0x4C000–0x6F000**
(140 KB), with the BROM scratchpad at `0x69000` inside it.

Before running any payload we mapped SRAM on the real hardware
(write a pattern, read it back, restore the original, 4 KB steps):

- Writable, continuous: **0x44000–0x65FFF**
- Writable islands: **0x6A000–0x6BFFF**
- Writes silently dropped: 0x40000–0x43FFF, 0x66000–0x68FFF, 0x6C000–0x6F000
- `0x69000` is the BROM scratchpad (holds the xfel stub) — never target it.
- **`0x70000` is unmapped: reading it wedges the FEL session.** (Reading
  `0x0` wedges it too. A wedge is not damage — the endpoint hangs until a
  physical replug and FEL re-entry — but it ends the session. Probe only
  justified addresses, smallest reads first.) The range above `0x70000`
  was never swept; nothing in the driver needs it.

Two more hardware probes from this phase: SYSCTRL `SOC_VER` at
`0x03200024` read `0x00000102`, and the watchdog registers at
`0x03010000` read `0x0`/`0x0` — the DTS/SyterKit map reads cleanly on
real silicon.

One expectation failed honestly in this phase: we expected the BROM to
have left SMHC2 clocked and the pins muxed (it must do so to boot from
eMMC), but in a *button-forced* FEL entry the SMHC2 clock, GAR, and
pinctrl registers all read power-on reset values — the BROM had not
attempted an eMMC boot before FEL latched. Consequence: nothing about
the BROM's configuration can be assumed or inherited; the driver has to
set up *everything* itself. This comes back in §8.

## 5. Host setups

Two host arrangements were used; both are worth documenting because the
first is reusable for any Termux USB work.

**Phone host (first FEL sessions).** A phone running Termux can host FEL,
but plain `libusb_init` fails there — Android blocks enumeration of
`/dev/bus/usb`. The working mechanism: `termux-usb -r -e "<cmd>" <path>`
executes the command with the USB device passed as an inherited open fd;
the tool must then use `libusb_init_context` with
`LIBUSB_OPTION_NO_DEVICE_DISCOVERY` and `libusb_wrap_sys_device` on that
fd (found by scanning `/proc/self/fd` for `/dev/bus/usb/*` links). Two
quirks: `termux-usb` only shows its permission dialog with `-r`, the grant
is per-enumeration (every replug needs a fresh one, and the device path
must be re-read from `termux-usb -l` every time), and `termux-usb -e`
appends the fd number as a trailing argv argument, so strict programs
need a wrapper script that drops it. Both sunxi-fel and xfel were patched
with this fd-wrap pattern and built on the phone. The first FEL handshake
and all of §4.3's probing were done from the phone.

**PC stations (later sessions).** A laptop (WSL2 + usbipd-win forwarding
the FEL device into Ubuntu, xfel run with sudo for `/dev/bus/usb`
permissions) and later a native-Linux workstation (udev rule for
`1f3a:efe8`, xfel as a plain user) both reproduce the identical handshake.
Once the driver work started, the PC stations took over — faster
iteration, no permission-dialog fragility.

## 6. FEL entry on this tablet

The button method (from the A523-root and PhoenixSuit documentation,
proven repeatedly on this unit):

1. Tablet fully off, cable unplugged. (If the tablet is in some hung or
   half-awake state, force it off first: hold Power a full 15 s.)
2. Hold **Volume Down** continuously.
3. Press Power ~2 s, release Power, tap Power 3 more times.
4. The screen stays black. Plug in USB; keep holding Volume Down
   ~10 s, then release.
5. The device enumerates as `1f3a:efe8` — it is in FEL.

FEL persists while cabled; unplugging exits FEL and the tablet boots
normally. Starting the sequence from a live or wedged device instead of
truly-off tends to land in recovery or safe mode instead — the forced
15-second power-off is the reliable reset of that state.

## 7. The driver port

The port starts from A523-root's `fel-emmc.c` — a single-file, no-include
bare-metal driver: it initializes the SMHC, runs the card-init sequence
(CMD0 → CMD1 → CMD2 → CMD3 → CMD7 → CMD6 bus-width), and then executes
one host command per invocation (read / write / info / boot-read /
RPMB-read / fix-extcsd) against a 16-byte command block, reporting
through a status channel. Its entry stub preserves the BROM stack
pointer (overwrite the BROM stack and FEL USB dies) — that stub is
carried over unchanged in every version.

### 7.1 SRAM layout (measured map beats the plan)

The original plan's provisional layout put a spare/mailbox region at
0x67000 — inside a measured dead hole. The final layout, per the §4.3
sweep:

| Region | Address | Notes |
|---|---|---|
| Code (load/exec) | `0x4C000` | FEL window start; ~39 KB headroom |
| Command block (16 B) | `0x56FF0` | last 16 B before the data buffer |
| Data buffer | `0x57000–0x62FFF` (48 KB) | must end below the 0x66000 hole |
| **MAX_SECTORS** | **96** (was 128) | 48 KB ÷ 512 B per read command |
| Stack top | `0x66000` | grows down into writable SRAM above the buffer |
| Status mailbox | **`0x6A000`** (island) | 8 words: state, progress, diag0, diag1, write-checkpoint, spares |

The status channel deserves a note: the A523 original reports through
RTC general-purpose registers, but the sun65iw1 RTC GP offset is
unverified — the SRAM mailbox at `0x6A000` (host polls it with
`xfel read32`) avoids the question entirely. Mailbox semantics:
state `0xAA` = done, `0xEE` = error (progress then holds the error code).

### 7.2 Register re-basing

- **SMHC2 base `0x04022000` → `0x0400A000`.** The subtle part:
  `read_sector()` in the original does not use the register macros — it
  hardcodes nine raw `0x040220xx` literals (RINT, FIFO, and friends).
  Every one had to be re-based by hand; a surviving literal would poke
  an unmapped/wrong address on this SoC. A pre-flight grep for `04022`
  (and for every other A523 address family) must return zero before any
  build touches hardware. That grep gate ran on every version.
- **CCU clock register → `0x03008D20`**, write `0x80000000` (same value
  pattern as A523; only the address changes).
- **GAR → `0x03008D2C`**, and the bit meanings do *not* carry over:
  A523's reset bit 18 / gate bit 2 become **bit 16 = reset, bit 0 = AHB
  gate** on sun65iw1. The init dance keeps the original's order (assert
  reset, gate off, write clock, gate on, deassert reset).
- **Pinmux → `PC_CFG0 0x03000180`, `PC_CFG1 0x03000184`.** The Acer DTS
  puts the full sdc2 group on PC0–PC11 (the original wrote only
  PC8–PC10), so CFG1 is written read-modify-write, low half `0x3333`,
  preserving PC12–PC15. The mux value itself is isolated as one named
  constant, `SDC2_MUX`, precisely because it was the top unconfirmed
  assumption (see §8).
- **Watchdog disable: omitted.** The sun65iw1 watchdog block's base is
  known but its mode-register offset for this variant is not verified;
  payloads run ~3 s at most, under the BROM exec timeout. Recorded as
  an assumption, revisited only if resets ever bite.

### 7.3 What deliberately does not change

- The whole SMHC command engine and PIO/FIFO sector I/O — the controller
  is the same `sunxi-mmc-v4p6x` family the original targets (confirmed
  in the tablet's DTS).
- **All five A523 quirk fixes, verbatim:** force bus WIDTH=0 after
  reset; re-assert ACCESS_BY_AHB after every FIFO reset (FIFO reset
  clears it as a hardware side effect); FIFO reset between CMD17s;
  accept data on DATA_OVER despite a spurious END_ERR; and the
  barrier-free raw-access pattern in `read_sector()` (adding dmb/dsb
  there corrupts multi-sector reads — do not "clean this up").
- **EXT_CSD safety:** the boot-read path's PARTITION_CONFIG handling is
  read-modify-write — it preserves BOOT_PARTITION_ENABLE and BOOT_ACK
  and only changes PARTITION_ACCESS. No code path may ever write
  PARTITION_CONFIG wholesale: a zeroed BOOT_PARTITION_ENABLE permanently
  disables eMMC boot. This rule is permanent, not a phase gate.

v1 build: `fel-emmc-a333.bin`, 5,736 bytes at `0x4C000`, entry stub
verified by disassembly, all sanity greps zero. Built with
`arm-none-eabi-gcc -nostdlib -nostartfiles -ffreestanding -O2
-DSPEED_1BIT_FAST -march=armv7-a -Wl,-Ttext=0x4C000` (FEL payloads on
this family execute in AArch32; the BROM scratchpad content measured on
the tablet was an A32 instruction, consistent with that).

## 8. First light, the hang, and the CMD1 diagnosis arc

The first-light procedure is deliberately minimal: load the payload,
issue the INFO command (card-init only — it writes nothing to the card),
read the mailbox. Success = state `0xAA`, progress `1`, then sanity-check
the returned CID + EXT_CSD (SEC_COUNT should be ≈ 122,159,104 sectors
for a 64 GB part).

### 8.1 Attempt 1 (v1): the hang

`xfel exec 0x4C000` returned cleanly — and then every subsequent FEL
operation failed with `usb bulk send error` (~12 s timeouts), while the
device stayed enumerated. The payload had never returned control to the
BROM. It was not a watchdog reset (a reset would have re-entered FEL and
answered `version` again). The INFO path writes nothing to the eMMC and
the payload lives only in SRAM, so the tablet was unharmed — but the
session was dead, and worse, the hung payload *survived* in SRAM: days
later the tablet still enumerated as FEL on another machine and still
answered nothing, because a spinning payload on battery power is not
cleared by unplugging. Only a true PMIC power cut (Power held 15 s)
followed by a fresh FEL entry cleared it.

The audit that followed found no literally unbounded loop in v1. The
hang is three defects multiplying:

1. **Nested worst cases.** The CMD1 loop (1,000 retries) wraps a command
   routine whose no-response path burns a 500,000-iteration status poll
   *plus* a 100,000-iteration controller-reset wait — per retry. Worst
   case ≈ 6×10⁸ MMIO poll iterations before init gives up: minutes of
   spinning, indistinguishable from a hang.
2. **Three bounded waits ignored their own exhaustion** and proceeded
   silently in a corrupt controller state (controller-reset self-clear,
   SEND_INIT_SEQ START bit, CMD6 DAT0-busy).
3. A fragile variable reuse in the command routine's error path
   (harmless in v1 only because of an immediate return).

### 8.2 v2: hardening

v2 changes no command semantics; it makes the payload *always come back
with an answer*:

- Every init-path poll is bounded **and checked**: exhaustion returns
  through the existing failure encoding — state `0xEE`, progress `0xF0`,
  diag0 = sub-code (1 = clock/update step, 2 = CMD1 timeout,
  3 = CMD6 bus-width, and new: 4 = controller reset never self-cleared,
  5 = SEND_INIT_SEQ START stuck, 6 = card still busy after CMD6).
- CMD1 keeps its full 1,000 retries against an *answering* card, but
  **50 consecutive transport failures bail immediately** with sub-code
  2: a present card answers CMD1 (busy) while it powers up, so 50
  straight silences mean mux/clock/power, not a slow card.
- **Stage markers:** before each init stage, the payload writes a
  marker to mailbox diag1 (`0x6A00C`): `0xA1` pinctrl, `0xA2` CCU,
  `0xA3` controller reset + clocks, `0xA4` CMD0, `0xA5` CMD1,
  `0xA6` CMD2/3/7, `0xA7` CMD6, `0xA8` speed upgrade, `0xA9` init
  complete. Even a hypothetical future hang now names its stage.

v2: 5,932 bytes, entry stub byte-identical to v1.

### 8.3 v2 on hardware: a clean, named failure

After the power-cut recovery, v2 ran and returned in seconds — the
hardening working as designed. Mailbox: state `0xEE`, progress `0xF0`,
diag0 **sub-code 2**, diag1 **stage `0xA5`**. Translation: pinctrl, CCU,
controller reset, and CMD0 all passed; the driver died at CMD1 — the
first command that requires the card to *answer*. The card never
answered, once, in 50 tries.

The diagnosis then went suspect by suspect, cheapest evidence first:

- **CCU values — cleared.** SyterKit's `sun65iw1` register header
  independently confirms the clock register offset (`SMHC2_CLK_REG` =
  CCU+0xD20) and the GAR (CCU+0xD2C, AHB gate bit 0, reset bit 16). A
  second gate found in that header (an AHB matrix gate, SMHC2 = bit 15
  of the register at CCU+0x5C0) was read live: bit set, enabled — not
  the problem. Card power was also cleared: the DTS `sdc2` node has no
  supply property, so the eMMC rail is not software-managed.
- **Pin pulls/drive — real defect, falsified as the cause (v3).** Live
  reads showed `PC_PUL0 = 0x00000044`: only PC2/PC3 pulled up, where
  Acer's DTS wants PC0 pull-down and PC1–PC11 pull-up. This is §4.3's
  warning made concrete — button-forced FEL means the BROM configured
  nothing, and the A523 original never writes these registers because
  *its* BROM had. v3 added the DTS-exact pull/drive writes
  (`PC_PUL0` low bits `0x555556`, `PC_DRV0` low bits `0x55557F`,
  read-modify-write preserving PC12–PC15). The write verifiably landed
  (PC_PUL0 read back exactly `0x00555556`) — **and CMD1 still never
  answered**: identical mailbox, `0xEE/0xF0/2/0xA5`. The pulls were
  wrong and needed fixing, but they were not the blocker. (One anomaly
  parked, not chased: PC_DRV0 did not read back as a plain RW register
  — drive strength is not a plausible blocker for a 400 kHz CMD1.)
- **`SDC2_MUX` — the blocker (v4).** The mux value 3, inherited from
  the A523 and backed by the A733 manual, was the last unconfirmed
  assumption standing. v4 = v3 with the single constant flipped to
  **2**. The card answered immediately. On `sun65iw1`, the `sdc2`
  function on Port C is function **2**, not 3 — the sibling chips'
  tables do not carry over, and no public sun65iw1 pin table existed
  to say so. This is the single most useful fact in this write-up for
  the next person.

## 9. First light: results

v4 INFO run: mailbox state **`0xAA`**, progress **`1`** — init complete.
The info block (CID + EXT_CSD, fetched from the data buffer) sanity
checks:

- **SEC_COUNT = 122,159,104 sectors = 62.55 GB** — the exact expected
  value for the 64 GB part. The read path is real.
- PARTITION_CONFIG read `0x00` (BOOT_PARTITION_ENABLE = 0). Our
  checklist had expected it set; that expectation was wrong for
  Allwinner — the BROM boots boot0 from the user area, and the eMMC's
  hardware boot partitions (4 MB each per BOOT_SIZE_MULT) are simply
  unused. Not a fault; the checklist was corrected.
- Sector 0: bytes 510–511 = `55 AA`. Sector 1: **`EFI PART`** — GPT
  header, revision 0x10000, 28 entries.

Then the GPT itself (sectors 0–33) was dumped from the tablet and
parsed. All 28 partitions match the map captured earlier from Android —
and critically, **`init_boot_a` = p9 is now confirmed from the device's
own GPT: LBA 599040..615423 (8 MiB)**. Until that moment, "p9" traced
to the A523 sibling's layout, not to this firmware. The device's own
GPT is the only authority, and now it has spoken.

### 9.1 The hash gate catches a real difference

With a working reader, `init_boot_a` was dumped — twice, bit-identical
both times (the read path is provably exact) — and compared against the
community dump's stock image:

- Our unit: sha256 `177f55970ac377ed…`, 8,388,608 bytes
- Community stock: sha256 `1092ad735754f0b980bc66f101fc85d8a738527d1c2b2eb20e3643388c8669a0`

**They do not match.** The diff is small — only **310 bytes** differ,
in four 4 KiB blocks (offsets `0x0`, `0x1000`, `0x2A5000`, `0x2A6000`),
and the ramdisk size differs by 2 bytes (2,769,996 vs 2,769,998) — the
same build with per-unit variation (the two units' build fingerprints
also carry different incremental timestamps under the same build
number). Same build or not, the rule stands and costs nothing:

> **Patch your own dump. Never flash an image derived from a stranger's
> unit — not even a "stock" one, and never a stranger's patched one.**

The Magisk image that had been prepared in advance from the community
stock was retired on the spot. Magisk gets patched into our own dumped
`init_boot_a` instead, with the identical procedure:

- Magisk **v31.1**'s own `assets/boot_patch.sh`, run unmodified on an
  x86_64 host using the APK's x86_64 `magiskboot`; the payloads inserted
  into the ramdisk are the APK's arm64 `magiskinit` / `magisk` /
  `init-ld`.
- Patch config at the script's defaults; **vbmeta deliberately not
  patched** (stock vbmeta stays untouched, §3 step 7).
- Verification by re-unpacking: header v4 / page size 4096 / ramdisk
  format unchanged, `magiskboot cpio … test` reports the ramdisk as
  Magisk-patched, ramdisk `init` byte-identical to `magiskinit`, the
  compressed `magisk` payload byte-identical after decompression, and
  the final image exactly 8,388,608 bytes — the partition size.

## 10. Secure Storage: located on our own dump

The unlock (§3 step 6) needs the Secure Storage area, and the standing
rule was: locate it on *our own* pre-GPT dump by searching for the map
magic `0x17253948` — never assume the A523's sector. The pre-GPT region
(sectors 0–73727) was dumped in full and searched. The magic is there:
repeating at 4 KiB intervals across roughly sectors 12288–12584,
starting at **sector 12288** (byte `0x600000`) — the same sector the
A523 layout uses, but now established from this device, not borrowed.
The item directory parses as genuine Allwinner Secure Storage (battery
counters, key/certificate items, country, MAC and serial items — values
not reproduced here; they are device-unique). The two unlock items are
not present yet; per the reference method they are *created* by the
unlock write. Before that write happened, the reference unlock logic
had to be verified against our region's exact format — and it did not
match blindly. That verification is §12.1.

## 11. Safety model and gates

These rules governed every step above and govern the steps remaining:

- **Backups first, read-only first.** Nothing was written to the
  tablet's storage until a full, hash-verified backup set existed.
  Every phase before the flash is read-only against the eMMC (the
  INFO/read commands) or touches SRAM only.
- **Verify from the device, not from the internet.** Partition layout
  from the device's own GPT; firmware identity from the device's own
  dump; register maps cross-checked against the device's own DTS.
- **Slot B stays 100% stock.** Only slot A is ever modified; B remains
  the recovery path.
- **Original vbmeta, exactly as-is** (flags `0x00`).
- **EXT_CSD is read-modify-write only, forever** (§7.3).
- **Every payload preserves the BROM stack pointer**, and no payload is
  executed before its source passes the A523-address grep gate and its
  entry stub is verified by disassembly.
- **Never read an unmapped or unjustified address over FEL** — a bad
  read wedges the session (§4.3).
- **The flash phase requires an explicit go at the gate**, separate
  from any general permission for the project.
- FEL itself is mask ROM: whatever the flash phase does, FEL remains
  available to restore the backups.

## 12. The unlock, the flash, and the boot

Everything in this section happened on 2026-12-14, after the full backup
set (19 partitions, hash-listed) was complete. Nothing below was
attempted before that backup existed.

### 12.1 The unlock format does not port blindly — mine your own U-Boot

Our Secure Storage is the same scheme as the A523 reference (4 KiB
blocks from sector 12288, a map block plus a byte-identical backup,
primary/backup item pairs, every CRC verifiable) — but three
divergences stopped a blind port of the reference tool:

1. **Item size constant 3176, not 3996.** The reference tool would have
   written the wrong size; this boot chain's verifying reader
   hard-checks the size field.
2. **Capacity caps.** Our region already held 18 items, past the
   reference tool's hard-coded limits (it would have failed safe).
3. **An unexplained tag word** at item bytes [80:84] on some items.

A first `strings` scan for the flag names came back empty — because it
scanned the GPT `bootloader_a` partition, which on this device is only
a FAT16 resource volume (AVB warning bitmaps, logos, fonts), no code.
The actual boot code lives in the **pre-GPT region**: TOC0 boot0 plus a
TOC1 sunxi-package containing **U-Boot 2018.07 (Allwinner), uncompressed**.
In it: `fastboot_status_flag` and `device_unlock` in a lock-handler
block, a full secure-storage implementation, orange-state templating —
and the literal fastboot refusal string seen live on this tablet. The
flag unlock has a parser in this boot chain; the design matches.

Disassembling that U-Boot's writer path resolved all three gaps:

- The item constructor passes literal **3176**; map entries are
  `name:3176`.
- Bytes [80:84] are a writer struct tag (`0x8AD3820F`) written
  unconditionally by this U-Boot; the reader ignores it. We included it
  anyway, for byte-fidelity.
- **Value correction:** this U-Boot's own oem-unlock writes *both*
  items as `"unlocked"` — `device_unlock = "unlocked"`, not the A523's
  `"unlock"`. The boot gate is `fastboot_status_flag == "unlocked"`;
  `device_unlock` only drives a cosmetic env var in the locked branch.

The patch plan followed from that: two new items in verified-empty
blocks (sectors 12592/12600 and 12608/12616, primary + backup), both
map blocks rebuilt (sectors 12288/12296) with a recomputed CRC — the
CRC method itself was validated first by recomputing the existing map
and item CRCs exactly. Write order was crash-safe: **items first, map
last**, so an interruption mid-write cannot corrupt the existing
storage. The write images were constructed independently twice and
produced identical CRCs before anything touched the device. (One
self-caught error along the way: a first region extract was too short
and silently truncated a target block; it was re-extracted wider and
rebuilt, with all checks re-run.)

### 12.2 Write-path test in `empty`

The driver's write path had never been exercised. First write ever:
one sector of the partition literally named `empty` (p20, LBA
8006656). Original sector read first (all zeros), a known pattern
written via CMD24, mailbox `0xAA` with the driver's own first-word
verify, independent read-back byte-identical, original zeros restored
and re-verified. Only then did any real target get written.

### 12.3 Unlock write and flash, both verified on-device

- **Unlock:** the six 8-sector writes in crash-safe order, every chunk
  returning success. Read-back of the whole region: **20 items, all
  CRCs verify, primary == backup everywhere, the two new flags both
  reading `"unlocked"`, and the original 18 items byte-identical.**
- **Flash:** the Magisk-patched image of *our own* `init_boot_a` dump
  (§9.1) written to `init_boot_a` (LBA 599040, 16,384 sectors), then
  dumped back in full — **sha256 identical to the patched image**,
  byte-for-byte. Slot B untouched; vbmeta untouched, stock, flags
  `0x00`.

### 12.4 Boot test: first try

Unplug (exits FEL), power on. The AVB "can't verify" warning appeared —
unlocked, warn-and-continue, exactly the expected good outcome — then
a normal Android boot. Runtime properties confirm the unlock took:
`ro.boot.verifiedbootstate = orange` (was green),
`ro.boot.flash.locked = 0` (was 1).

Two Magisk v31.1 quirks worth saving the next person:

- **The app is a separate install.** Patching `init_boot` installs the
  root engine, not the manager app; install the same-version APK via
  adb. The app then asks for its finishing step ("Requires additional
  setup") — run **Install → Direct install**. It targeted
  `/dev/block/by-name/init_boot_a` itself, logged "Magisk patched boot
  image detected", and completed cleanly. (Note: after this step,
  `init_boot_a` is the app's own re-patch of the FEL-flashed image —
  functionally identical; the FEL flash hash remains the record of how
  root got there.)
- **v31 removed reactive superuser prompts.** There is no GRANT popup
  and no access-mode setting; `adb shell su` gets an instant
  "Permission denied" with nothing recorded. Root is granted *ahead of
  time*: **Superuser tab → + → check Shell**. Leave system verifier
  apps unchecked; grant only what you deliberately want rooted.

### 12.5 Proof

```
$ adb shell su -c id
uid=0(root) gid=0(root) groups=0(root) context=u:r:magisk:s0
```

Magisk 31.1 (31100), Ramdisk: Yes, no setup nag, and `/data/adb`
listable as root. **Full Magisk root on the Acer A10-31P (Allwinner
A333), via FEL only:** hand-ported SRAM eMMC driver (SDC2_MUX = 2 was
the key fix), the unit's own `init_boot_a` dumped and patched, a
Secure Storage unlock reverse-engineered out of the unit's own U-Boot
and written byte-exact, stock vbmeta untouched, slot B still 100%
stock, and userdata never written — so nothing on the tablet was lost.

## 13. Status

**Done and proven:** FEL entry on three host setups; the sun65iw1
register map on real hardware; a measured SRAM map; the ported driver
(v4) reading *and writing* the eMMC exactly; the hash-gate catch; the
Secure Storage format analysis and U-Boot mining; the unlock write;
the flash; the rooted boot; `su` proof.

**If you replicate this:** FEL is mask ROM, so the recovery path is
always the same door you came in — re-enter FEL and write the stock
backups back. Keep slot B stock, keep vbmeta stock, patch your own
dump, and verify every write by reading it back before you boot it.

## References

- chrislennon/A523-root — the reference method and original driver:
  https://github.com/chrislennon/A523-root
- xfel — https://github.com/xboot/xfel
- SyterKit — https://github.com/YuzukiTsuru/SyterKit
- Community sysdump for this model (reference firmware only):
  https://github.com/m1ndflay3r/a10-31p_sysdump
- Magisk — https://github.com/topjohnwu/Magisk

*Device-unique identifiers (chip ID, serial numbers, MAC addresses,
Secure Storage contents) are deliberately omitted from this write-up,
and a scrub checklist was applied to everything drawn from the raw
lab notes before publication.*
