#!/usr/bin/env python3
"""build_unlock.py - build the Secure Storage bootloader-unlock write
images for an Allwinner tablet (developed on the Acer A10-31P / A333).

The bootloader on this family keeps its unlock state in the eMMC's
Secure Storage area as two items:

    fastboot_status_flag = "unlocked"
    device_unlock        = "unlocked"

This tool constructs the three 4096-byte blocks that create those
items - item A (fastboot_status_flag), item B (device_unlock), and the
updated map - from YOUR OWN region dump, following the byte-level
format the tablet's own U-Boot writes (item size 3176, writer tag
0x8AD3820F, zlib CRC32):

  item block:  [0:4]     magic 0x17253948
               [4:8]     item ID 0
               [8:72]    name, NUL-padded
               [72:76]   re-encrypt flag 0
               [76:80]   version 1
               [80:84]   writer tag 0x8AD3820F
               [96:100]  payload length (8)
               [100:108] payload "unlocked"
               [3172:3176] zlib CRC32 of bytes [0:3172]
               rest zero, block padded to 4096
  map block:   existing map with "fastboot_status_flag:3176" and
               "device_unlock:3176" appended to the directory string,
               magic at 0xFF8, CRC32 of [0:0xFFC] recomputed at 0xFFC

IMPORTANT: the values above ("unlocked", item size 3176, the tag) were
reverse-engineered from one tablet's own U-Boot. Confirm them against
YOUR bootloader before writing anything - see TUTORIAL.md step 6.
Another boot chain may use a different string or size, and this tool
cannot know.

Safety behaviour:
  * The existing map and EVERY existing item (primary and backup) are
    CRC-verified first. If anything fails, the tool refuses to build.
  * It refuses if the unlock items already exist, or if the target
    item blocks are not empty (all zero) in your dump.
  * The assembled result is re-parsed and fully re-verified, and every
    pre-existing block is checked byte-identical, before any file is
    written.
  * Nothing is written to any device by this tool. It only writes
    itemA.bin, itemB.bin and map.bin to the output directory; flashing
    them (in the crash-safe order printed at the end) is a separate,
    deliberate step done with write.sh.

Usage:
  build_unlock.py REGION.bin [--base-sector 12288] [--offset 0]
                             [--outdir unlock-out]
"""

import argparse
import os
import struct
import sys
import zlib

MAGIC = 0x17253948
BLOCK = 4096
ITEM_SIZE = 3176
ITEM_CRC_OFF = 3172
MAP_MAGIC_OFF = 0xFF8
MAP_CRC_OFF = 0xFFC
WRITER_TAG = 0x8AD3820F
UNLOCK_VALUE = b'unlocked'
NEW_ITEMS = [('fastboot_status_flag', UNLOCK_VALUE),
             ('device_unlock', UNLOCK_VALUE)]


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def parse_map(block):
    """Return (entries, dir_end_offset, crc_ok)."""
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
    return entries, off, crc_ok


def item_crc_ok(block):
    stored, = struct.unpack_from('<I', block, ITEM_CRC_OFF)
    return stored == crc32(block[:ITEM_CRC_OFF])


def get_block(data, idx):
    start = idx * BLOCK
    if start + BLOCK > len(data):
        return None
    return data[start:start + BLOCK]


def verify_region(data):
    """Fully verify a region image. Return (entries, dir_end) or raise
    ValueError with the reason."""
    map_block = get_block(data, 0)
    if map_block is None:
        raise ValueError('region too small for a map block')
    entries, dir_end, map_crc_ok = parse_map(map_block)
    if not map_crc_ok:
        raise ValueError('map CRC does not verify')
    backup_map = get_block(data, 1)
    if backup_map is not None and backup_map != map_block:
        raise ValueError('backup map differs from primary map')
    for i, (name, declared) in enumerate(entries):
        if declared != ITEM_SIZE:
            raise ValueError('item %d (%s): declared size %d, expected %d'
                             % (i, name, declared, ITEM_SIZE))
        p_block = get_block(data, 2 + 2 * i)
        b_block = get_block(data, 3 + 2 * i)
        if p_block is None:
            raise ValueError('item %d (%s): primary block missing '
                             '(region dump too short)' % (i, name))
        magic, = struct.unpack_from('<I', p_block, 0)
        if magic != MAGIC:
            raise ValueError('item %d (%s): bad magic' % (i, name))
        iname = p_block[8:72].split(b'\x00')[0].decode('ascii', 'replace')
        if iname != name:
            raise ValueError('item %d: map name %r != item name %r'
                             % (i, name, iname))
        if not item_crc_ok(p_block):
            raise ValueError('item %d (%s): primary CRC does not verify'
                             % (i, name))
        if b_block is not None:
            if b_block != p_block:
                raise ValueError('item %d (%s): backup differs from '
                                 'primary' % (i, name))
    return entries, dir_end


def build_item(name, payload):
    block = bytearray(BLOCK)
    struct.pack_into('<I', block, 0, MAGIC)          # magic
    struct.pack_into('<I', block, 4, 0)              # item ID
    raw = name.encode('ascii')
    block[8:8 + len(raw)] = raw                      # name, NUL-padded
    struct.pack_into('<I', block, 72, 0)             # re-encrypt flag
    struct.pack_into('<I', block, 76, 1)             # version
    struct.pack_into('<I', block, 80, WRITER_TAG)    # writer tag
    struct.pack_into('<I', block, 96, len(payload))  # payload length
    block[100:100 + len(payload)] = payload
    struct.pack_into('<I', block, ITEM_CRC_OFF,
                     crc32(bytes(block[:ITEM_CRC_OFF])))
    return bytes(block)


def build_map(map_block, dir_end, entries_to_add):
    block = bytearray(map_block)
    off = dir_end
    for name, size in entries_to_add:
        entry = ('%s:%d' % (name, size)).encode('ascii') + b'\x00'
        if off + len(entry) > MAP_MAGIC_OFF:
            raise ValueError('map directory would overflow the block')
        if any(block[off:off + len(entry)]):
            raise ValueError('map directory tail is not empty at offset '
                             '%d - refusing to overwrite' % off)
        block[off:off + len(entry)] = entry
        off += len(entry)
    struct.pack_into('<I', block, MAP_MAGIC_OFF, MAGIC)
    struct.pack_into('<I', block, MAP_CRC_OFF,
                     crc32(bytes(block[:MAP_CRC_OFF])))
    return bytes(block)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Build Secure Storage unlock write images from your '
                    'own region dump (verifies everything first).')
    ap.add_argument('region', help='region dump file (starts at the map '
                                   'block, unless --offset is given)')
    ap.add_argument('--base-sector', type=int, default=12288,
                    help='eMMC sector the region starts at on the device '
                         '(default 12288)')
    ap.add_argument('--offset', type=int, default=0,
                    help='byte offset of the region inside the file '
                         '(default 0)')
    ap.add_argument('--outdir', default='unlock-out',
                    help='where to write itemA.bin, itemB.bin, map.bin '
                         '(default: ./unlock-out)')
    args = ap.parse_args(argv)

    with open(args.region, 'rb') as f:
        data = f.read()[args.offset:]

    # Gate 1: the existing region must verify completely.
    try:
        entries, dir_end = verify_region(data)
    except ValueError as e:
        print('REFUSING: existing region does not verify: %s' % e)
        return 1
    print('Existing region verified: map + %d items, all CRCs OK.'
          % len(entries))

    names = [n for n, _ in entries]
    for name, _ in NEW_ITEMS:
        if name in names:
            print('REFUSING: item %r already exists - nothing to build.'
                  % name)
            return 1

    n = len(entries)
    a_p, a_b = 2 + 2 * n, 3 + 2 * n
    b_p, b_b = 2 + 2 * (n + 1), 3 + 2 * (n + 1)

    # Gate 2: the target item blocks must be empty (or beyond the dump).
    for idx in (a_p, a_b, b_p, b_b):
        blk = get_block(data, idx)
        if blk is not None and any(blk):
            print('REFUSING: target block %d is not empty in your dump.'
                  % idx)
            return 1

    item_a = build_item(*NEW_ITEMS[0])
    item_b = build_item(*NEW_ITEMS[1])
    new_map = build_map(get_block(data, 0), dir_end,
                        [(name, ITEM_SIZE) for name, _ in NEW_ITEMS])

    # Gate 3: assemble the would-be region and re-verify it end to end.
    total_blocks = b_b + 1
    assembled = bytearray(total_blocks * BLOCK)
    assembled[:len(data)] = data[:len(assembled)] \
        if len(data) <= len(assembled) else data[:len(assembled)]
    assembled[0:BLOCK] = new_map
    if len(data) >= 2 * BLOCK:
        assembled[BLOCK:2 * BLOCK] = new_map
    assembled[a_p * BLOCK:(a_p + 1) * BLOCK] = item_a
    assembled[a_b * BLOCK:(a_b + 1) * BLOCK] = item_a
    assembled[b_p * BLOCK:(b_p + 1) * BLOCK] = item_b
    assembled[b_b * BLOCK:(b_b + 1) * BLOCK] = item_b
    try:
        new_entries, _ = verify_region(bytes(assembled))
    except ValueError as e:
        print('REFUSING: assembled region fails verification: %s' % e)
        return 1
    if len(new_entries) != n + 2:
        print('REFUSING: assembled region has %d items, expected %d'
              % (len(new_entries), n + 2))
        return 1
    for i in range(n):
        for idx in (2 + 2 * i, 3 + 2 * i):
            orig = get_block(data, idx)
            if orig is not None and get_block(bytes(assembled), idx) != orig:
                print('REFUSING: self-check altered existing block %d'
                      % idx)
                return 1
    print('Assembled region self-verified: %d items, all CRCs OK, '
          'existing blocks byte-identical.' % len(new_entries))

    os.makedirs(args.outdir, exist_ok=True)
    for fname, blob in (('itemA.bin', item_a), ('itemB.bin', item_b),
                        ('map.bin', new_map)):
        with open(os.path.join(args.outdir, fname), 'wb') as f:
            f.write(blob)
    print('Wrote itemA.bin, itemB.bin, map.bin to %s' % args.outdir)

    def sector_of(block_idx):
        return args.base_sector + block_idx * (BLOCK // 512)

    print()
    print('Target sectors (region base %d):' % args.base_sector)
    print('  itemA.bin  fastboot_status_flag: primary sector %d, '
          'backup sector %d' % (sector_of(a_p), sector_of(a_b)))
    print('  itemB.bin  device_unlock:        primary sector %d, '
          'backup sector %d' % (sector_of(b_p), sector_of(b_b)))
    print('  map.bin    updated map:          primary sector %d, '
          'backup sector %d' % (sector_of(0), sector_of(1)))
    print()
    print('Write them in this crash-safe order (items first, map last),')
    print('so an interruption can never leave the map pointing at items')
    print('that do not exist yet:')
    print('  tools/write.sh %d %s/itemA.bin' % (sector_of(a_p), args.outdir))
    print('  tools/write.sh %d %s/itemA.bin' % (sector_of(a_b), args.outdir))
    print('  tools/write.sh %d %s/itemB.bin' % (sector_of(b_p), args.outdir))
    print('  tools/write.sh %d %s/itemB.bin' % (sector_of(b_b), args.outdir))
    print('  tools/write.sh %d %s/map.bin'   % (sector_of(0), args.outdir))
    print('  tools/write.sh %d %s/map.bin'   % (sector_of(1), args.outdir))
    print('Then read the region back and re-verify with ss_inspect.py '
          'BEFORE booting.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
