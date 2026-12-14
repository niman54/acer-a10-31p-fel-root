# Host setup — three ways to run xfel against the tablet

The FEL host is interchangeable: everything after the handshake is
the same `xfel` commands. Three setups were used over the life of this
project; all three work. In every case you need **xfel built from
source** (https://github.com/xboot/xfel) — it detects the A333
natively (`AWUSBFEX ID=0x00191900(A537/A333)`).

Two warnings that apply everywhere:

- **Use a motherboard/onboard USB port.** A FEL session run through an
  add-in USB controller card behaved measurably worse in this project
  (a hung payload that could not be cleared, stale enumerations). If a
  session misbehaves for no clear reason, moving the cable to an
  onboard port is a legitimate diagnostic step.
- **Never cache device paths or bus IDs across replugs.** USB device
  numbers, `/dev/bus/usb` paths, and usbipd bus IDs all change between
  enumerations. Read them fresh every session — several debugging
  hours in this project trace back to a stale one.

## Pattern 1 — Android phone + Termux (no PC)

A phone running Termux can host FEL by itself, which is how the first
sessions of this project ran. The one non-obvious piece: Android apps
cannot open USB devices by path, so the device file descriptor has to
be handed to the native binary.

- Install Termux and, in it: `pkg install libusb` plus a build
  environment for xfel (or copy in a prebuilt ARM64 xfel).
- `termux-usb -l` lists the device path (e.g. `/dev/bus/usb/00X/00Y`) —
  re-read it every session.
- `termux-usb -r -e "<wrapper>" <path>` requests permission (the `-r`
  flag is what makes the permission dialog appear) and runs the
  wrapper with the open fd. The wrapper execs the real binary through
  libusb's fd-wrapping entry point (`libusb_wrap_sys_device`) so the
  process uses the granted fd instead of trying to open the device
  node. In practice this is a tiny shim program or an xfel build
  patched to accept the fd; wrap both xfel and sunxi-fel this way if
  you use both.
- Quirk: `termux-usb -e` can return before the device is fully ready;
  a short retry loop around the version handshake is normal.

## Pattern 2 — Windows + WSL2 + usbipd

Useful when the only PC at hand is a Windows laptop.

- Install WSL2 with a Linux distribution, and build xfel inside it.
- Install usbipd-win on the Windows side.
- Put the tablet in FEL (see `first-light-procedure.md`), then from an
  **administrator** PowerShell:
  `usbipd list` → note the bus ID for VID 1f3a PID efe8 →
  `usbipd bind --busid <id>` (once per device) →
  `usbipd attach --wsl --busid <id>`.
- Keep a WSL window open for the whole session (the attach drops when
  WSL idles out), then run `xfel` inside WSL, with `sudo` if your
  distribution's udev setup requires it.
- The bus ID changes when the tablet is replugged or moved to another
  port — `usbipd list` again rather than assuming.

## Pattern 3 — Native Linux (the low-drama option)

- Build xfel from source.
- Give your user access to the FEL device with a udev rule, e.g.
  `/etc/udev/rules.d/99-allwinner-fel.rules`:

  ```
  SUBSYSTEM=="usb", ATTR{idVendor}=="1f3a", ATTR{idProduct}=="efe8", MODE="0666"
  ```

  (Tighten the mode or match a group instead if you prefer; the
  essential part is matching VID `1f3a` / PID `efe8`.)
- Reload rules (`udevadm control --reload-rules`), replug, and
  `xfel version` should answer with no `sudo` needed.

This is the setup the project standardised on: fewest layers between
the tool and the device, and `lsusb` shows the enumeration directly
(`ID 1f3a:efe8`) when you need to confirm the tablet is really in FEL
and really re-enumerated.
