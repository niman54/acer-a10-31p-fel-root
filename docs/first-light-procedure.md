# First-light procedure — running the ported driver for the first time

Goal: card-init only, **read-only against the card**. Nothing in this
procedure writes to the eMMC. It proves the port in three steps — INFO,
sector 0, sector 1 — each verified before the next.

Host commands below use the plain `xfel` form (native Linux). On the
other host setups (see `host-setup.md`) the transport differs but the
sequence is identical: substitute your wrapper/attach step wherever
`xfel` is invoked.

## Memory map (the whole protocol in one table)

| Address | Region |
|---|---|
| `0x4C000` | Payload code (load + exec address) |
| `0x56FF0` | Command block (16 bytes, written by the host before each exec) |
| `0x57000` | Data buffer (48 KB = 96 sectors max per command) |
| `0x6A000` | Status mailbox (8 words; word 0 = state, 1 = progress, 2 = diag0, 3 = diag1, 4 = write checkpoint) |

Command block layout — four little-endian u32s:

| Offset | Field | Meaning |
|---|---|---|
| +0 | cmd | `0x01` read, `0x02` write, `0x03` info (also: `0x04` boot-read, `0x05` RPMB-read, `0x06` fix-extcsd — not used at first light) |
| +4 | sector | starting LBA |
| +8 | count | sector count (≤ 96) |
| +12 | flags | reserved, write 0 |

## Step 0 — enter FEL

The button-forced FEL entry that works on this tablet:

1. Tablet fully off, cable **unplugged**.
2. Hold **Volume Down** continuously.
3. Press **Power** for ~2 s, release Power.
4. Tap **Power** three more times.
5. Screen stays black. Plug in the USB cable.
6. Keep holding Volume Down ~10 s, then release.

The device enumerates as **VID 1f3a, PID efe8**. If a previous session
ended badly, start from a true power-off: hold Power a full 15 s
(PMIC force-off) and wait a few seconds before the sequence — a hung
SRAM payload survives a mere unplug/replug because the SoC runs off
the battery; the tell-tale is the USB device number *not* changing on
re-enumeration.

Confirm the transport before anything else:

```sh
xfel version
# AWUSBFEX ID=0x00191900(A537/A333) dflag=0x44 dlength=0x08 scratchpad=0x00069000
```

If `version` fails, stop — that is a transport problem, not a driver
problem. (And never use `xfel sid` on this chip: upstream xfel reads
the wrong SID address for the A333. The real SID base is `0x03408000`,
chip ID at `0x03408200`, if you ever need it.)

Baseline the mailbox before loading anything:

```sh
xfel read32 0x6A000   # any value is fine; the address must read without wedging
```

## Step 1 — INFO (card-init only)

Write the INFO command block (cmd=3, sector=0, count=0, flags=0):

```sh
printf '\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00' > /tmp/cmd.bin
xfel write 0x56FF0 /tmp/cmd.bin
xfel write 0x4C000 fel-emmc-a333-v4.bin
xfel exec 0x4C000
```

`exec` returns when the payload returns to the BROM. A hang here, with
USB timeouts on every later command, means the payload did not return
— recovery is a replug (nothing on the tablet is harmed; the payload
lives in SRAM only).

Read the mailbox:

```sh
xfel read32 0x6A000   # state
xfel read32 0x6A004   # progress
xfel read32 0x6A008   # diag0
xfel read32 0x6A00C   # diag1
```

**Success** = state `0xAA`, progress `1`. Fetch the info block:

```sh
xfel read 0x57000 512 /tmp/info.bin
```

Bytes 0–15 are the CID; bytes 16–527 are EXT_CSD. Verify:

- EXT_CSD[212..215] (**SEC_COUNT**) is non-zero and matches the card:
  122,159,104 sectors for the 64 GB part in this tablet.
- EXT_CSD[179] (**PARTITION_CONFIG**) reads `0x00` on this device —
  that is *correct* for Allwinner: the BROM boots boot0 from the user
  area and the hardware boot partitions are unused. (An early version
  of this checklist expected BOOT_PARTITION_ENABLE to be set; that
  expectation came from other platforms and was wrong here.)
- The CID manufacturer byte is a known eMMC vendor ID (0x15 Samsung,
  0x13 Micron, 0x90 SK hynix, …) — a further sign the read is real.

## Step 2 — sector reads (still read-only)

The payload is still resident; per command you only rewrite the
command block and exec again.

Sector 0 (cmd=1, sector=0, count=1): expect state `0xAA`, progress
`1`, then

```sh
xfel read 0x57000 512 /tmp/s0.bin   # bytes 510–511 must be 55 AA
```

Sector 1: bytes 0–7 must be `EFI PART` — the GPT header. From there,
dump sectors 0–33 and parse the GPT; on this tablet it lists 28
partitions, and every later read/write offset comes from that table —
never from another model's layout.

## Failure decoding

Failure envelope: state `0xEE`, progress `0xF0`, **diag0 = sub-code**,
**diag1 = stage marker** (the last init stage entered).

Sub-codes (diag0):

| Code | Meaning | First suspects |
|---|---|---|
| 1 | A clock/update step failed inside init | CCU values |
| 2 | CMD1 never answered / no-response bail | **SDC2_MUX value** (this was the actual blocker — see `port-notes.md`), then card power/clock, then GAR bit meanings |
| 3 | Bus-width CMD6 failed | Controller variant offsets |
| 4 | Controller (GCTRL) reset never self-cleared | SMHC2 AHB gate/reset, stalled bus access |
| 5 | SEND_INIT_SEQ START bit never cleared | Same as 4, plus the clock-update path |
| 6 | Card still busy (DAT0) after the CMD6 1-bit reset | Controller variant offsets |

Sub-code 2 has two flavours, distinguishable by return speed and the
stage marker: a *fast* return with diag1 = `0xA5` is the no-response
bail (the driver gives up after 50 consecutive transport failures —
mux/clock/power, not a slow card); a slow return means the card
answered but never became ready.

Stage markers (diag1), written *before* each stage:

| Marker | Stage |
|---|---|
| 0xA1 | Pinctrl (pin mux + pull/drive writes) |
| 0xA2 | CCU clock/reset dance |
| 0xA3 | Controller reset + init registers + 400 kHz clock + HWRST pulse + 80 init clocks |
| 0xA4 | CMD0 |
| 0xA5 | CMD1 loop |
| 0xA6 | CMD2 / CMD3 / CMD7 |
| 0xA7 | CMD6 1-bit reset + busy wait |
| 0xA8 | Speed upgrade (12 MHz attempt / 400 kHz fallback) |
| 0xA9 | Init complete |

Other failure shapes:

- **State stuck at `0x01`** (init started, never ready, no `0xEE`):
  treat like sub-code 2.
- **State never changes from the pre-load baseline, exec returned
  cleanly:** the payload ran but wrote nothing visible — suspect the
  mailbox address (verify `0x6A000` writability with a manual
  write32/read32/restore of one word) or the bad-command path (state
  `0xEE` / progress `0xE0` means the command block did not land at
  `0x56FF0`).
- **`exec` or a read wedges the session** (timeouts on everything):
  do not retry blindly. Replug, re-enter FEL, and record exactly
  which step wedged before trying anything else. A wedge at the exec
  step specifically points at the payload touching an unmapped
  address — audit the source for leftover A523 SMHC literals first
  (see `driver/BUILD.md`).
- **Reading the mailbox of a hung payload:** SRAM survives a USB
  replug on battery but not a force-off. If you replug without
  power-cycling, read `0x6A00C` first — the stage marker names the
  stage the payload died in. Note the INFO success path overwrites
  diag1 with CID[1] after init; on read/write paths diag1 keeps
  `0xA9`.

## What first light does *not* do

No command in this procedure writes to the eMMC. Write-path testing
belongs in a scratch partition, only after full backups exist, and is
covered in the main write-up.
