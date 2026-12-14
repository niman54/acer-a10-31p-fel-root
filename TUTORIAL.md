# Tutorial — rooting the Acer Iconia Tab A10-31P (Allwinner A333) via FEL, step by step

This is the follow-along version of the write-up in
[README.md](README.md). The README explains *why*; this document is
the *how*: every step in order, with the exact commands, the expected
result, and the point at which you stop. It assumes you are competent
with a Linux shell and Android tooling, and that you have read the
README's safety model (§11) at least once.

The method, in one paragraph: the bootloader cannot be unlocked by any
standard route, so we enter the SoC's mask-ROM FEL mode, run a tiny
bare-metal eMMC driver from SRAM, dump the tablet's own `init_boot_a`,
patch that dump with Magisk, write a bootloader-unlock into the eMMC's
Secure Storage area (reverse-engineered from the tablet's own U-Boot),
flash the patched image back, and boot with the stock vbmeta
untouched. Userdata is never written, so nothing on the tablet is
lost.

## What you need

- An Acer Iconia Tab A10-31P (Allwinner A333). The reference unit ran
  Android 15, build `AP3A.241105.008`. A different build is not
  automatically a problem — but *every* offset, partition LBA, and
  bootloader behaviour below must then be re-derived from your own
  unit, exactly as this tutorial keeps instructing. Nothing here is
  transferable to other models by analogy.
- A host computer. A native Linux machine is the smoothest option;
  the other two proven patterns (Windows + WSL2 + usbipd, Android
  phone + Termux) are documented in
  [docs/host-setup.md](docs/host-setup.md).
- A USB data cable, plugged into a **motherboard/onboard USB port**
  of the host. (On the machine this was developed on, an add-in USB
  card caused avoidable grief; onboard ports just worked.)
- Software you will build or download along the way: `xfel`,
  `gcc-arm-none-eabi`, Android platform-tools (`adb`), and the
  official Magisk APK (v31.1 was used here) from
  <https://github.com/topjohnwu/Magisk/releases> — official releases
  only, and check the APK's sha256 against the digest in the release
  metadata.
- A few GB of free disk for backups, and time. The backup step is not
  optional and is not quick.

## ⚠️ Warnings — read all of these before touching anything

1. **EXT_CSD is read-modify-write only, forever.** Never write
   PARTITION_CONFIG wholesale, and never zero BOOT_PARTITION_ENABLE:
   that permanently disables eMMC boot. The driver in this repo
   already honours this; do not "simplify" its boot-partition code.
2. **Never read an unmapped or unknown address over FEL.** A bad read
   (e.g. `0x0`, `0x70000` on this SoC) wedges the FEL session — the
   endpoint hangs until a physical power cut and re-entry. Probe only
   justified addresses, smallest reads first.
3. **Keep the stock vbmeta exactly as-is (flags `0x00`).** Do not
   patch vbmeta, do not set `PATCHVBMETAFLAG`, do not flash a
   flags-`0x02` vbmeta: on this bootloader family that hard-halts the
   boot with a "device corrupt" error. With the Secure Storage unlock
   in place, stock vbmeta gives a warn-and-continue boot instead.
4. **Patch only your own unit's dumped `init_boot`.** Never flash an
   image built from a downloaded dump — not even a "stock" one from
   the same model and build. On this project, two units of the same
   build differed by 310 bytes in `init_boot`; the pre-built image
   was retired and re-patched from the unit's own dump. And never
   flash a stranger's already-patched image.
5. **Slot B stays 100% stock.** Only slot A is ever modified. Slot B
   is your recovery path.
6. **Full backups before any write.** Nothing in steps 0–6 writes to
   the tablet's storage (they are read-only against the eMMC, or
   touch SRAM only). The first write of any kind happens in step 7,
   into a scratch partition, and only after step 4's backups exist
   and are hash-verified.
7. **Every write is verified by reading it back** and comparing
   hashes before you rely on it. A write command reporting success
   is not verification.
8. **FEL is mask ROM — it cannot be bricked away.** Whatever goes
   wrong after you start writing, you can always re-enter FEL
   (step 2) and restore your backups (step 11). Keep the backups.

---

## Step 0 — confirm your device

With the tablet booted normally and USB debugging enabled:

```sh
adb shell getprop ro.soc.model              # A333
adb shell getprop ro.build.fingerprint      # acer/A10-31P/A10P2:15/AP3A.241105.008/...:user/release-keys
adb shell getprop ro.boot.slot_suffix       # _a
adb shell getprop ro.boot.flash.locked      # 1
adb shell getprop ro.boot.verifiedbootstate # green
```

**Expected:** an Allwinner A333 (`sun65iw1`), active slot `_a`,
locked, green. Early assumptions about this model's silicon were
wrong in this project's history (it is not MediaTek — `mtkclient`
cannot talk to it at all), which is why this step exists.

**Stop if:** `ro.soc.model` is not `A333`. Nothing after this point
applies to your tablet.

## Step 1 — host setup and xfel

Set up the host per [docs/host-setup.md](docs/host-setup.md), then
build xfel from source:

```sh
sudo apt install libusb-1.0-0-dev pkg-config git
git clone https://github.com/xboot/xfel
cd xfel && make
```

You can run `./xfel` from the build directory or install it; the
scripts in `tools/` find it via the `XFEL` environment variable
(default: `xfel` from `PATH`).

**Warning:** upstream xfel supports this chip natively — but its
`sid` command is **wrong** for the A333 (it reads an address copied
from the A523 chip file). Never use `xfel sid` here. The SID lives at
`0x03408000`, chip ID at `0x03408200`, if you ever genuinely need it.

**Stop if:** xfel does not build or cannot see USB devices on your
host — fix the host first; do not improvise around transport problems
later.

## Step 2 — enter FEL and prove the handshake

The button sequence (proven repeatedly on this tablet):

1. Tablet **fully off**, cable **unplugged**. If the tablet is in any
   hung or half-awake state, force it off first: hold **Power a full
   15 seconds** (PMIC force-off), then wait a few seconds.
2. Hold **Volume Down** continuously.
3. Press **Power** for ~2 s, release Power.
4. Tap **Power** three more times.
5. The screen stays black. Plug in the USB cable.
6. Keep holding Volume Down for ~10 s, then release.

The device enumerates as **VID `1f3a`, PID `efe8`** (`lsusb`). Prove
the transport before anything else:

```sh
xfel version
# AWUSBFEX ID=0x00191900(A537/A333) dflag=0x44 dlength=0x08 scratchpad=0x00069000
```

**Expected:** exactly that handshake line. FEL persists while cabled;
unplugging exits FEL and the tablet boots normally.

**Hung-payload recovery:** if a previous session left a payload
spinning in SRAM, the tablet enumerates as FEL but `xfel version`
fails with USB bulk-send errors — and a mere unplug/replug does *not*
clear it (the SoC runs off the battery; the tell-tale is the USB
device number *not* changing on re-enumeration). The fix is a true
power cut: unplug, hold Power a full 15 s, count to 10, then redo the
sequence above into an onboard USB port.

**Stop if:** the handshake does not answer. That is a transport
problem (cable, port, host setup), not a driver problem.

## Step 3 — build the driver, run INFO, read the GPT

Build the v4 driver (full recipe, size gate, and the pre-flight grep
gate are in [driver/BUILD.md](driver/BUILD.md) — run all of them):

```sh
arm-none-eabi-gcc -nostdlib -nostartfiles -ffreestanding -O2 \
  -DSPEED_1BIT_FAST \
  -march=armv7-a -Wl,-Ttext=0x4C000 -o fel-emmc-a333-v4.elf fel-emmc-a333-v4.c
arm-none-eabi-objcopy -O binary fel-emmc-a333-v4.elf fel-emmc-a333-v4.bin
stat -c %s fel-emmc-a333-v4.bin    # ≈ 6 KB; must be ≤ 49072 (0xBFF0)
```

The protocol in one breath (full detail in
[docs/first-light-procedure.md](docs/first-light-procedure.md)):
payload code at `0x4C000`, 16-byte command block at `0x56FF0`
(cmd, sector, count, flags — little-endian u32s), data buffer at
`0x57000` (max 96 sectors per command), status mailbox at `0x6A000`
(word 0 = state, 1 = progress, 2 = diag0, 3 = diag1).

Load the payload (once per FEL session — it stays resident), then run
the INFO command, which initialises the card and writes **nothing**
to it:

```sh
xfel write 0x4C000 fel-emmc-a333-v4.bin
printf '\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00' > /tmp/cmd.bin
xfel write 0x56FF0 /tmp/cmd.bin
xfel exec 0x4C000
xfel read32 0x6A000   # state:    expect 0x000000aa
xfel read32 0x6A004   # progress: expect 1
xfel read 0x57000 512 /tmp/info.bin
```

**Expected:** state `0xAA`, progress `1`. In `/tmp/info.bin` (CID in
bytes 0–15, EXT_CSD in bytes 16–527): EXT_CSD[212..215] (SEC_COUNT)
reads **122,159,104** for the 64 GB part, and EXT_CSD[179]
(PARTITION_CONFIG) reads `0x00` — which is *correct* on Allwinner
(the BROM boots boot0 from the user area; the hardware boot
partitions are unused). Do not try to "fix" it.

**Failure:** state `0xEE` / progress `0xF0` means diag0 holds a
sub-code and diag1 the last init stage entered — decode them with the
tables in
[docs/first-light-procedure.md](docs/first-light-procedure.md). The
historically important one: sub-code 2 at stage `0xA5` (CMD1 never
answered) was caused by the wrong pin-mux constant; the shipped v4
already carries the fix (`SDC2_MUX = 2` on `sun65iw1` — see
[docs/port-notes.md](docs/port-notes.md)).

**Stop if:** INFO does not return `0xAA`/1. Do not proceed to reads,
let alone writes, on a driver that cannot initialise the card.

Now read the GPT — every later offset comes from *your* tablet's GPT,
never from another model's (or another unit's) layout:

```sh
tools/dump.sh 0 34 gpt.bin        # sectors 0-33: protective MBR + GPT
```

(The `tools/` scripts assume the payload is already loaded, as
above.) Check sector 0 ends with `55 AA` and sector 1 starts with
`EFI PART`, then parse the entries (any GPT parser works, e.g.
`sgdisk -p` on a loop-mounted copy, or a few lines of Python). On the
reference unit: 28 partitions, and `init_boot_a` at **LBA
599040..615423** (16,384 sectors, 8 MiB). Write down the start LBA and
sector count of every partition — step 4 uses them.

## Step 4 — back up everything

Still read-only. Dump, in this order:

```sh
mkdir -p backups && cd backups
tools/dump.sh 0 73728 pregpt.bin          # the whole pre-GPT region:
                                          # boot0, the TOC1 package with
                                          # U-Boot, and Secure Storage
tools/dump.sh 599040 16384 init_boot_a-1.bin
tools/dump.sh 599040 16384 init_boot_a-2.bin
sha256sum init_boot_a-1.bin init_boot_a-2.bin   # MUST be identical -
                                                # this proves the read
                                                # path is bit-exact
```

Then every remaining boot-chain partition (start/count below are the
reference unit's GPT values — **substitute yours**):

```sh
tools/dump.sh 73728   65536 bootloader_a.bin
tools/dump.sh 139264  65536 bootloader_b.bin
tools/dump.sh 204800    512 env_a.bin
tools/dump.sh 205312    512 env_b.bin
tools/dump.sh 205824 131072 boot_a.bin
tools/dump.sh 336896 131072 boot_b.bin
tools/dump.sh 467968  65536 vendor_boot_a.bin
tools/dump.sh 533504  65536 vendor_boot_b.bin
tools/dump.sh 615424  16384 init_boot_b.bin
tools/dump.sh 7971840 32768 misc.bin
tools/dump.sh 8004608   256 vbmeta_a.bin
tools/dump.sh 8004864   256 vbmeta_b.bin
tools/dump.sh 8005120   128 vbmeta_system_a.bin
tools/dump.sh 8005248   128 vbmeta_system_b.bin
tools/dump.sh 8005376   128 vbmeta_vendor_a.bin
tools/dump.sh 8005504   128 vbmeta_vendor_b.bin
tools/dump.sh 8005632  1024 frp.bin
tools/dump.sh 8299520  4096 dtbo_a.bin
tools/dump.sh 8303616  4096 dtbo_b.bin
sha256sum * > SHA256SUMS.txt
```

(`super`, `media_data`, and `userdata` are deliberately skipped:
nothing in this procedure touches them, and they are gigabytes. Dump
them too if you want a full-device archive.)

**Expected:** `dump.sh` prints a running progress count and a final
sha256 for every file, and never prints `FAIL`. Copy the whole
`backups/` directory to a second machine before continuing.

**Stop if:** any dump fails, or the two `init_boot_a` hashes differ.
A read path you cannot trust makes every later step meaningless.

## Step 5 — Magisk-patch YOUR `init_boot_a`

Patch on the host, using Magisk's own `boot_patch.sh` from the
official APK (v31.1 here). The APK ships an x86_64 `magiskboot`, so
this runs natively on an x86_64 Linux host; the payloads that go
*into* the image are the APK's arm64 binaries.

```sh
mkdir -p ~/magisk-work && cd ~/magisk-work
unzip -o /path/to/Magisk-v31.1.apk 'assets/*' 'lib/x86_64/*' 'lib/arm64-v8a/*'
cp assets/boot_patch.sh assets/util_functions.sh .
cp lib/x86_64/libmagiskboot.so magiskboot
cp lib/x86_64/libbusybox.so busybox
cp lib/arm64-v8a/libmagiskinit.so magiskinit
cp lib/arm64-v8a/libmagisk.so magisk
cp lib/arm64-v8a/libinit-ld.so init-ld
chmod +x magiskboot busybox boot_patch.sh

cp ~/backups/init_boot_a-1.bin stock.img     # see the naming warning
BOOTMODE=true sh ./boot_patch.sh stock.img
# output: new-boot.img
```

**Naming warning (this bites):** the input copy must **not** be named
`stock_boot.img`. `boot_patch.sh` itself creates a file of that name
by copying the input — if the input already has that name, the shell
truncates it to 0 bytes before reading it, and the run fails. Stage
it as `stock.img`, exactly as above.

Notes:

- `BOOTMODE=true` just makes the script's messages print to stdout on
  a non-Android host.
- Partway through, the script probes `./magisk --preinit-device`;
  that is an arm64 binary and cannot run on the x86_64 host. The
  failure is harmless — it simply leaves `PREINITDEVICE` unset, the
  same as a device where no pre-init partition is detected.
- Use the script's default patch config. In particular
  `PATCHVBMETAFLAG` stays **false**: vbmeta is *not* patched, ever
  (warning 3).

Verify the output before it goes anywhere near the tablet:

```sh
stat -c %s new-boot.img        # MUST be exactly 8388608 (8 MiB)
mkdir -p verify && cd verify
cp ../magiskboot . && cp ../new-boot.img . && cp ../stock.img .
./magiskboot unpack new-boot.img
./magiskboot cpio ramdisk.cpio test; echo "cpio test exit: $?"
# MUST print 1 (= Magisk-patched). Your stock image prints 0.
mkdir -p rd && cd rd && cpio -id < ../ramdisk.cpio 2>/dev/null; cd ..
cat rd/.backup/.magisk
# KEEPVERITY=false, KEEPFORCEENCRYPT=false, RECOVERYMODE=false,
# VENDORBOOT=false, and a SHA1= line
./magiskboot sha1 stock.img    # MUST equal the SHA1= value above -
                               # this ties the patch to YOUR image
```

Optionally also confirm the ramdisk `init` is byte-identical to the
APK's arm64 `magiskinit`, and that `overlay.d/sbin/magisk.xz`
decompresses to the arm64 `magisk`. Save the result as
`magisk_patched_init_boot.img` next to your backups, with its
sha256 recorded.

**Stop if:** the size is not exactly 8 MiB, `cpio test` does not
report patched, or the SHA1 cross-check fails. Do not flash an image
that fails any check.

## Step 6 — the Secure Storage unlock

The bootloader's unlock state lives in two Secure Storage items that
do not exist yet — `fastboot_status_flag` and `device_unlock`. This
step locates the area on *your* dump, confirms *your* bootloader's
exact format, and builds the write images. Nothing is written to the
tablet in this step.

### 6a. Locate and inspect the region

Search your pre-GPT dump for the map magic `0x17253948`
(little-endian bytes `48 39 25 17`), at 4 KiB-aligned offsets, where
the same magic also appears at +0xFF8:

```sh
python3 - <<'EOF'
d = open('pregpt.bin','rb').read()
m = b'\x48\x39\x25\x17'
hits = [i for i in range(0, len(d) - 0x1000, 4096)
        if d[i:i+4] == m and d[i+0xFF8:i+0x1000] == m]
print(hits)          # byte offsets; sector = offset // 512
EOF
```

On the reference unit this finds byte `0x600000` = **sector 12288**.
Carve the region out (448 sectors gives comfortable margin past the
live blocks; the minimum is 42 blocks = 336 sectors) — or, with the
tablet still in FEL, dump it directly:

```sh
tools/dump.sh 12288 448 ss-region.bin     # substitute YOUR sector
python3 tools/ss_inspect.py ss-region.bin
```

**Expected:** the inspector reports the map and every existing item
with all CRCs OK and every backup identical (18 items on the
reference unit). It prints names, payload lengths, and CRC status
only — item *values* are device-unique (serials, MAC addresses, key
material) and are not printed unless you pass `--show-values` on your
own dump.

**Stop if:** the magic is not found, or any CRC fails. A region you
cannot parse and verify is not a region you may write to.

### 6b. Mine YOUR U-Boot — confirm the format before building anything

The reference unlock tool from the A523 project did **not** match
this tablet's format (different item size, different value), and a
blind port would have written garbage. The authority is your own
bootloader, which lives in the pre-GPT region (TOC0 boot0 + a TOC1
sunxi-package containing U-Boot, uncompressed on this unit):

```sh
strings -a pregpt.bin | grep -E 'fastboot_status_flag|device_unlock'
strings -a pregpt.bin | grep -E 'limited used'     # the fastboot refusal
strings -a pregpt.bin | grep -E 'U-Boot 20'        # the U-Boot banner
```

Both flag names must be present — that proves your boot chain has the
flag parser. Then disassemble the U-Boot image (carve it out of the
sunxi-package; on the reference unit it is a Thumb-2 image) and
confirm, in its Secure Storage writer path (`__ss_write_item` and its
oem-unlock caller):

- the **item size constant** passed to the map updater — **3176** on
  the reference unit (the A523 tool used 3996; its own reader
  hard-checks this field);
- the **exact unlock strings** the oem-unlock path writes — on the
  reference unit **both** items are written as `"unlocked"` (the
  A523 method used `"unlock"` for `device_unlock`; the boot gate
  itself tests `fastboot_status_flag == "unlocked"`);
- the **writer tag** at item bytes [80:84] — `0x8AD3820F` on the
  reference unit (the reader ignores it; include it anyway for
  byte-fidelity with what the bootloader itself would write).

**Stop if:** the flag names are absent, or your bootloader's size /
values differ from the above and you have not pinned down what they
are. `tools/build_unlock.py` encodes the reference unit's values;
adjust its constants only with evidence from *your* U-Boot in hand.

### 6c. Build the write images

```sh
python3 tools/build_unlock.py ss-region.bin --outdir unlock-out
```

The tool re-verifies the existing map and every item CRC before
building (and refuses if anything fails, if the unlock items already
exist, or if the target blocks are not empty), constructs
`itemA.bin`, `itemB.bin`, and the updated `map.bin`, self-validates
the assembled region, and prints the target sectors and the
crash-safe write order. On the reference unit: items land at sectors
12592/12600 and 12608/12616, maps at 12288/12296.

**Stop if:** the tool refuses. Read its reason; do not work around it.

## Step 7 — prove the write path in the `empty` partition

The driver's write path has never touched your tablet. The first
write ever goes into the GPT partition literally named `empty`
(a scratch area; LBA **8006656** on the reference unit — take yours
from your GPT):

```sh
tools/dump.sh 8006656 1 empty-orig.bin        # save what is there
python3 -c "open('pattern.bin','wb').write((b'FEL-WRITE-TEST ' * 40)[:512])"
tools/write.sh 8006656 pattern.bin
tools/dump.sh 8006656 1 empty-readback.bin
cmp pattern.bin empty-readback.bin            # MUST be identical
tools/write.sh 8006656 empty-orig.bin         # restore the original
tools/dump.sh 8006656 1 empty-final.bin
cmp empty-orig.bin empty-final.bin            # MUST be identical
```

**Expected:** `write.sh` reports every chunk written, both `cmp`
checks are silent (identical), and the scratch sector ends exactly
as it started.

**Stop if:** any chunk reports a state other than `0xAA`, or a
read-back differs. Do not write a real target with an unproven write
path.

## Step 8 — write the unlock (items first, map last)

With the tablet in FEL and the payload loaded, write the six blocks
in exactly the order `build_unlock.py` printed (reference-unit
sectors shown):

```sh
tools/write.sh 12592 unlock-out/itemA.bin     # item A primary
tools/write.sh 12600 unlock-out/itemA.bin     # item A backup
tools/write.sh 12608 unlock-out/itemB.bin     # item B primary
tools/write.sh 12616 unlock-out/itemB.bin     # item B backup
tools/write.sh 12288 unlock-out/map.bin       # map primary
tools/write.sh 12296 unlock-out/map.bin       # map backup
```

The order is crash-safe on purpose: the new items exist (in both
copies) *before* the map learns their names, so an interruption
mid-write cannot corrupt the existing storage.

Then read the whole region back and re-verify:

```sh
tools/dump.sh 12288 448 ss-after.bin          # substitute YOUR sector
python3 tools/ss_inspect.py ss-after.bin
python3 tools/ss_inspect.py ss-after.bin --show-values
```

**Expected:** 20 items, all CRCs OK, primary == backup everywhere,
the original items byte-identical — and the `--show-values` pass (on
your own dump) shows both `fastboot_status_flag` and `device_unlock`
reading `"unlocked"`.

**Stop if:** anything fails verification. Do not boot on a bad
unlock — re-enter FEL, diagnose from the read-back, and if necessary
restore the original map/item sectors from `pregpt.bin` (the region
is sectors 12288+ of that dump).

## Step 9 — flash the patched `init_boot_a`

```sh
tools/write.sh 599040 magisk_patched_init_boot.img   # YOUR LBA from the GPT
tools/dump.sh 599040 16384 init_boot_a-after.bin
sha256sum magisk_patched_init_boot.img init_boot_a-after.bin
```

**Expected:** the two sha256 hashes are **identical** — the image on
the tablet is byte-for-byte the image you verified in step 5. Slot B
was never touched; vbmeta was never touched.

**Stop if:** the hashes differ. Re-write and re-read; do not boot a
flash you have not verified.

## Step 10 — boot, finish Magisk setup, prove root

Unplug the cable (exits FEL) and power the tablet on.

**Expected:** an AVB "can't verify" warning screen appears first —
that is the unlock working (warn-and-continue), not an error — then
a normal Android boot, with your data intact (userdata was never
written). Confirm:

```sh
adb shell getprop ro.boot.verifiedbootstate   # orange (was green)
adb shell getprop ro.boot.flash.locked        # 0 (was 1)
```

Patching `init_boot` installs the root engine, not the manager app.
Install the **same** Magisk version's APK you patched with:

```sh
adb install Magisk-v31.1.apk
```

Open the app. It will say it requires additional setup — run
**Install → Direct install (Recommended)** and let it reboot. (It
targets `/dev/block/by-name/init_boot_a` itself and detects the
patched image. After this step `init_boot_a` holds the app's own
re-patch of your image — functionally identical; your step 9 hash
remains the record of the FEL flash.)

Magisk v31 has **no superuser pop-ups** and no access-mode setting:
`adb shell su` gets an instant "Permission denied" until you grant
access *ahead of time*. In the app: **Superuser tab → + → check
Shell** (grant only the apps you deliberately want rooted; leave
system verifier apps unchecked). Then the proof:

```sh
adb shell su -c id
# uid=0(root) gid=0(root) groups=0(root) context=u:r:magisk:s0
```

**Stop / troubleshoot if:** the tablet halts at a "device corrupt"
message — that means vbmeta was modified at some point; restore the
stock vbmeta partitions from your backups via FEL (step 11's method)
and boot with them untouched.

## Step 11 — recovery: restore stock `init_boot_a`

FEL is mask ROM, so the way back is the same door you came in:

1. Re-enter FEL (step 2) and load the payload (step 3).
2. Write your stock backup back and verify it:

   ```sh
   tools/write.sh 599040 backups/init_boot_a-1.bin
   tools/dump.sh 599040 16384 init_boot_a-restored.bin
   sha256sum backups/init_boot_a-1.bin init_boot_a-restored.bin   # identical
   ```

3. Unplug and boot — you are back to the stock (still
   Secure-Storage-unlocked) system. To also undo the unlock, write
   the original Secure Storage sectors back from `pregpt.bin` the
   same way (the region begins at the sector you found in step 6a).

## Troubleshooting

| Symptom | Meaning | Fix |
|---|---|---|
| After `xfel exec`, every command fails with `usb bulk send error` (~12 s timeouts), device still enumerated | The SRAM payload hung and never returned to the BROM. The tablet is unharmed (payload is SRAM-only), but the payload survives unplug/replug on battery power | Unplug, hold Power a full **15 s** (PMIC force-off), wait, re-enter FEL (step 2). Audit the payload before re-running it |
| INFO returns state `0xEE`, progress `0xF0`, diag0 = **2**, diag1 = **0xA5**, fast | CMD1 never answered: the card is not being talked to — mux/clock/power, not a slow card | Confirm the driver has `SDC2_MUX = 2` for `sun65iw1` (v4 does). Do not keep retrying with mux 3 — that was the multi-day blocker in this project |
| Boot halts with a "device corrupt" message | vbmeta was patched or replaced with a flags-`0x02` image | Restore the stock vbmeta partitions from your backups via FEL; boot with stock vbmeta (flags `0x00`) exactly as-is |
| `adb` reports "insufficient permissions for device" | The adb server is owned by the wrong user (typically after mixing plain and `sudo` adb) | `adb kill-server`, then run one adb command with `sudo` so the server restarts root-owned; plain-user clients can then talk through it |
| FEL entry lands in recovery or safe mode instead | The button sequence started from a live/wedged device instead of truly-off | Force off with the 15-second Power hold, then redo step 2 exactly, cable still unplugged at the start |
| `dump.sh` / `write.sh` prints `FAIL at sector …` | A chunk did not report mailbox state `0xAA` | Stop. Check the mailbox words with `xfel read32 0x6A000` (and `0x6A004`/`0x6A008`/`0x6A00C`) and decode per [docs/first-light-procedure.md](docs/first-light-procedure.md) before trying again |

## Ground rules, once more

Backups first, read-only first. Patch your own dump. Slot B stays
stock. vbmeta stays stock. EXT_CSD is read-modify-write only. Verify
every write by reading it back. FEL is always there if you need to
go back.
