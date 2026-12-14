# BUILD — fel-emmc-a333 driver

The driver is a single-file, no-`#include` bare-metal FEL payload for the
Allwinner A333 (sun65iw1), ported from the A523/T527 (sun55iw3) driver in
[chrislennon/A523-root](https://github.com/chrislennon/A523-root). It is
loaded into SRAM by xfel and executed in place; it is never installed
anywhere.

## Toolchain

- `gcc-arm-none-eabi` (provides `arm-none-eabi-gcc` and
  `arm-none-eabi-objcopy`). On Debian/Ubuntu: `sudo apt install
  gcc-arm-none-eabi`. Any reasonably recent release works.
- Version history of the shipped builds: **v1 was built with
  arm-none-eabi-gcc 13.2.1** (the distro package); **v2–v4 were built
  with arm-none-eabi-gcc 12.3.1** (a standalone toolchain install).
  Same recipe and flags throughout; the version difference produced no
  behavioural difference.

## Build line

```sh
arm-none-eabi-gcc -nostdlib -nostartfiles -ffreestanding -O2 \
  -DSPEED_1BIT_FAST \
  -march=armv7-a -Wl,-Ttext=0x4C000 -o fel-emmc-a333-v4.elf fel-emmc-a333-v4.c
arm-none-eabi-objcopy -O binary fel-emmc-a333-v4.elf fel-emmc-a333-v4.bin
```

(Substitute the version you are building; the recipe is identical for
v1–v4.)

The only expected diagnostic is the linker warning
`cannot find entry symbol _start; defaulting to 0004c000` — that is
correct for FEL, which jumps to the first byte of the loaded binary.

Notes on the flags:

- `-Wl,-Ttext=0x4C000` links the payload at the start of the measured
  FEL window on this SoC. The entry stub must be the first thing in the
  image.
- `-march=armv7-a`: FEL payloads on this family execute in AArch32 even
  though the cores are Cortex-A73/A53. This matches the proven upstream
  build; do not "fix" it to armv8.
- `-DSPEED_1BIT_FAST` selects the 1-bit fast data path the port was
  validated with.

## Size gate

The payload loads at `0x4C000` and the host-written command block sits
at `0x56FF0`. **The binary must stay ≤ 0xBFF0 bytes** — it must never
reach the command block. All four shipped builds are ≈ 5.7–6.0 KB, far
below the gate. Check before any hardware session:

```sh
stat -c %s fel-emmc-a333-v4.bin    # must be ≤ 49072 (0xBFF0)
```

## Pre-flight sanity greps

Run these against the ported source before building. Every one must
return **zero hits** — each pattern is a leftover of the A523 original
(or an address this driver must never touch) and any hit means the
port is incomplete:

```sh
grep -c '04022'   fel-emmc-a333-v4.c   # A523 SMHC base literals (re-based to 0400A0xx)
grep -c '0200183' fel-emmc-a333-v4.c   # A523 CCU clock address
grep -c '0200184' fel-emmc-a333-v4.c   # A523 CCU gate/reset address
grep -c '0709010' fel-emmc-a333-v4.c   # A523 RTC_GP status channel
grep -c '020500'  fel-emmc-a333-v4.c   # A523 watchdog addresses
grep -c 'RTC_GP'  fel-emmc-a333-v4.c   # old status-channel macro
grep -c '0x69000' fel-emmc-a333-v4.c   # BROM scratchpad — never target it
grep -c '0x70000' fel-emmc-a333-v4.c   # unmapped — wedges the FEL session
grep -c '2FFF0'   fel-emmc-a333-v4.c   # A523 command-block address
grep -c '0x58000' fel-emmc-a333-v4.c   # A523 stack top
```

The `04022` grep deserves emphasis: `read_sector()` in the original
does **not** use the register macros — it hardcodes raw SMHC literals.
Every one of them must be re-based to the sun65iw1 SMHC2 base
(`0x0400A000`), or reads will silently poke the A523 address, which on
this SoC is unmapped/elsewhere and a wedge risk. This is the single
easiest place for the port to go wrong.

## Entry stub check

Disassemble the built ELF (`arm-none-eabi-objdump -d`) and verify the
first instructions at `0x4C000` are the BROM stack-pointer preservation
stub, byte-for-byte in structure:

```
mov  r4, sp
mov  sp, #0x66000
push {r4, lr}
bl   work
pop  {r4, lr}
mov  sp, r4
bx   lr
```

The payload borrows the BROM's stack on entry; clobbering it (or
returning with a different SP) hangs the FEL session. Only the SP
constant (`0x66000`) differs from the A523 original.
