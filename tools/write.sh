#!/bin/bash
# write.sh - write a file to eMMC sectors on the tablet over FEL using
# the ported fel-emmc-a333 driver (see ../driver/BUILD.md and
# ../docs/first-light-procedure.md for the protocol).
#
# usage: write.sh <start_sector> <infile>
#        writes infile at start_sector, in chunks of at most 96 sectors;
#        a final partial sector is zero-padded to a full 512 bytes.
#
# The driver payload must already be loaded in SRAM for this FEL session:
#     xfel write 0x4C000 fel-emmc-a333-v4.bin
# (load it once after entering FEL; it stays resident across exec calls).
#
# Each chunk: stage the data at 0x57000, write the 16-byte command block
# to 0x56FF0, exec the payload at 0x4C000, require mailbox state 0xAA at
# 0x6A000. Any chunk that does not report 0xAA aborts the write.
# A successful return from this script is NOT verification - always read
# the target back with dump.sh and compare hashes before booting.
#
# Environment:
#   XFEL    path to the xfel binary (default: xfel, i.e. from PATH)
#   FELTMP  scratch directory for the command block / chunk files
#           (default: /tmp)
set -u
START=$1; IN=$2
XFEL=${XFEL:-xfel}
TMPD=${FELTMP:-/tmp}
CMD="$TMPD/fel-cmd-write.bin"
WCHUNK="$TMPD/fel-wchunk.bin"
SIZE=$(stat -c %s "$IN")
TOTAL=$(( (SIZE + 511) / 512 ))
done_sectors=0
while [ $done_sectors -lt $TOTAL ]; do
  n=$(( TOTAL - done_sectors )); [ $n -gt 96 ] && n=96
  s=$(( START + done_sectors ))
  dd if="$IN" of="$WCHUNK" bs=512 skip=$done_sectors count=$n status=none
  # pad final chunk to full sectors if file size was not sector-aligned
  csz=$(stat -c %s "$WCHUNK")
  if [ $csz -lt $(( n * 512 )) ]; then truncate -s $(( n * 512 )) "$WCHUNK"; fi
  $XFEL write 0x57000 "$WCHUNK" >/dev/null 2>&1
  python3 -c "import struct,sys; open(sys.argv[1],'wb').write(struct.pack('<IIII',2,$s,$n,0))" "$CMD"
  $XFEL write 0x56FF0 "$CMD" >/dev/null 2>&1
  $XFEL exec 0x4C000 >/dev/null 2>&1
  st=$($XFEL read32 0x6A000 2>/dev/null | tail -1 | tr -d '\r\n ')
  pg=$($XFEL read32 0x6A004 2>/dev/null | tail -1 | tr -d '\r\n ')
  if [ "$st" != "0x000000aa" ]; then echo "FAIL at sector $s state=$st progress=$pg"; exit 1; fi
  done_sectors=$(( done_sectors + n ))
  echo "written $done_sectors / $TOTAL"
done
echo "WRITE-DONE $IN at sector $START"
