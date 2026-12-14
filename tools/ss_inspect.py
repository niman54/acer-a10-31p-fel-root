#!/usr/bin/env python3
"""ss_inspect.py - inspect and CRC-verify an Allwinner Secure Storage region.

The Secure Storage area (found in the pre-GPT region of the eMMC on
Allwinner tablets like the Acer A10-31P) is a chain of 4096-byte blocks:

  block 0      map (primary)   - "name:size" directory string, magic
                                 0x17253948 at offset 0xFF8, zlib CRC32
                                 of bytes [0:0xFFC] stored at 0xFFC
  block 1      map (backup)    - byte-identical copy of block 0
  block 2+2i   item i (primary)
  block 3+2i   item i (backup) - byte-identical copy of the primary

Item block layout (3176 used bytes, zero-padded to 4096):
  [0:4]      magic 0x17253948
  [4:8]      item ID (0 in every item observed)
  [8:72]     name, NUL-padded
  [72:76]    re-encrypt flag
  [76:80]    version
  [80:84]    writer tag (bootloader-specific; the reader ignores it)
  [96:100]   payload length (payload capacity is 3072 bytes)
  [100:...]  payload
  [3172:3176] zlib CRC32 of bytes [0:3172]

Usage:
  ss_inspect.py REGION.bin [--base-sector 12288] [--offset 0]
                           [--show-values]

REGION.bin is a dump that starts at the map block (for example the
region carved out of a pre-GPT dump). --base-sector is the eMMC sector
the region starts at on the device, used only to print absolute sector
numbers. --offset skips that many bytes into the file first, so a full
pre-GPT dump can be inspected directly (the region sits at byte
0x600000 in the dump from the tablet this was developed on - find yours
by searching for the map magic, do not assume).

By default item payload VALUES are not printed: they are device-unique
(serial numbers, MAC addresses, key material). --show-values prints
them, for inspecting your own dump (e.g. to check the lock-state items
after an unlock write).

Exit status is 0 only if the map and every item verify.
"""

import argparse
import struct
import sys
import zlib

MAGIC = 0x17253948
BLOCK = 4096
ITEM_SIZE = 3176
ITEM_CRC_OFF = 3172
PAYLOAD_LEN_OFF = 96
PAYLOAD_OFF = 100
PAYLOAD_CAPACITY = 3072
MAP_MAGIC_OFF = 0xFF8
MAP_CRC_OFF = 0xFFC


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def parse_map(block):
    """Return (entries, crc_ok). entries = [(name, declared_size), ...]."""
    magic, = struct.unpack_from('<I', block, MAP_MAGIC_OFF)
    if magic != MAGIC:
        raise ValueError('map magic mismatch: 0x%08x' % magic)
    stored, = struct.unpack_from('<I', block, MAP_CRC_OFF)
    crc_ok = (stored == crc32(block[:MAP_CRC_OFF]))
    entries = []
    off = 0
    while off < MAP_MAGIC_OFF and block[off] != 0:
        end = block.index(b'\x00', off)
        text = block[off:end].decode('ascii')
        name, sep, size = text.rpartition(':')
        if not sep:
            raise ValueError('malformed map entry: %r' % text)
        entries.append((name, int(size)))
        off = end + 1
    return entries, crc_ok


def parse_item(block):
    """Return a dict describing one item block."""
    magic, = struct.unpack_from('<I', block, 0)
    name = block[8:72].split(b'\x00')[0].decode('ascii', 'replace')
    plen, = struct.unpack_from('<I', block, PAYLOAD_LEN_OFF)
    stored, = struct.unpack_from('<I', block, ITEM_CRC_OFF)
    return {
        'magic_ok': magic == MAGIC,
        'name': name,
        'payload_len': plen,
        'payload': block[PAYLOAD_OFF:PAYLOAD_OFF + plen]
                   if 0 <= plen <= PAYLOAD_CAPACITY else b'',
        'crc_ok': stored == crc32(block[:ITEM_CRC_OFF]),
    }


def get_block(data, idx):
    start = idx * BLOCK
    if start + BLOCK > len(data):
        return None
    return data[start:start + BLOCK]


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Inspect and CRC-verify an Allwinner Secure Storage '
                    'region dump.')
    ap.add_argument('region', help='region dump file (starts at the map '
                                   'block, unless --offset is given)')
    ap.add_argument('--base-sector', type=int, default=12288,
                    help='eMMC sector the region starts at on the device '
                         '(default 12288; used only for display)')
    ap.add_argument('--offset', type=int, default=0,
                    help='byte offset of the region inside the file '
                         '(default 0)')
    ap.add_argument('--show-values', action='store_true',
                    help='print item payload values (device-unique - '
                         'only for your own dump)')
    args = ap.parse_args(argv)

    with open(args.region, 'rb') as f:
        data = f.read()[args.offset:]
    if len(data) < 2 * BLOCK:
        print('ERROR: region too small (%d bytes)' % len(data))
        return 1

    def sector_of(block_idx):
        return args.base_sector + block_idx * (BLOCK // 512)

    ok = True

    map_block = get_block(data, 0)
    try:
        entries, map_crc_ok = parse_map(map_block)
    except ValueError as e:
        print('MAP: INVALID - %s' % e)
        return 1
    print('MAP (block 0, sector %d): %d items, CRC %s'
          % (sector_of(0), len(entries), 'OK' if map_crc_ok else 'BAD'))
    ok = ok and map_crc_ok

    backup_map = get_block(data, 1)
    if backup_map is not None:
        same = backup_map == map_block
        print('MAP BACKUP (block 1, sector %d): %s'
              % (sector_of(1), 'identical to primary' if same else
                 'DIFFERS FROM PRIMARY'))
        ok = ok and same

    for i, (name, declared) in enumerate(entries):
        p_idx, b_idx = 2 + 2 * i, 3 + 2 * i
        p_block = get_block(data, p_idx)
        if p_block is None:
            print('[%2d] %-24s MISSING (file too short)' % (i, name))
            ok = False
            continue
        item = parse_item(p_block)
        status = []
        status.append('magic %s' % ('OK' if item['magic_ok'] else 'BAD'))
        status.append('name %s' % ('OK' if item['name'] == name else
                                   'MISMATCH (%r)' % item['name']))
        status.append('size %s' % ('OK' if declared == ITEM_SIZE else
                                   'declared %d' % declared))
        status.append('CRC %s' % ('OK' if item['crc_ok'] else 'BAD'))
        b_block = get_block(data, b_idx)
        if b_block is not None:
            status.append('backup %s' % ('identical' if b_block == p_block
                                         else 'DIFFERS'))
            ok = ok and (b_block == p_block)
        print('[%2d] %-24s payload %4d bytes, sectors %d/%d: %s'
              % (i, name, item['payload_len'], sector_of(p_idx),
                 sector_of(b_idx), ', '.join(status)))
        ok = ok and item['magic_ok'] and item['name'] == name \
            and item['crc_ok']
        if args.show_values:
            try:
                text = item['payload'].decode('utf-8')
                printable = all(32 <= ord(c) < 127 or c in '\r\n\t'
                                for c in text)
            except UnicodeDecodeError:
                printable = False
            if printable:
                print('     value: %r' % text)
            else:
                print('     value (hex): %s' % item['payload'].hex())

    print('RESULT: %s' % ('ALL CHECKS PASS' if ok else 'FAILURES PRESENT'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
