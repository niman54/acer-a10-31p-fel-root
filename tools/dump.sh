#!/bin/bash
# dump.sh - read eMMC sectors from the tablet over FEL using the ported
# fel-emmc-a333 driver (see ../driver/BUILD.md and
# ../docs/first-light-procedure.md for the protocol).
#
# usage: dump.sh <start_sector> <total_sectors> <outfile>
#
# The driver payload must already be loaded in SRAM for this FEL session:
#     xfel write 0x4C000 fel-emmc-a333-v4.bin
# (load it once after entering FEL; it stays resident across exec calls).
#
# Reads proceed in chunks of at most 96 sectors (the driver's 48 KB data
# buffer at 0x57000). Each chunk: write the 16-byte command block to
# 0x56FF0, exec the payload at 0x4C000, require mailbox state 0xAA at
# 0x6A000, then fetch the data buffer. Any chunk that does not report
# 0xAA aborts the dump - a partial file is never silently accepted.
#
# Environment:
#   XFEL    path to the xfel binary (default: xfel, i.e. from PATH)
#   FELTMP  scratch directory for the command block / chunk files
#           (default: /tmp)
set -u
START=$1; TOTAL=$2; OUT=$3
XFEL=${XFEL:-xfel}
TMPD=${FELTMP:-/tmp}
CMD="$TMPD/fel-cmd-dump.bin"
CHUNK="$TMPD/fel-chunk.bin"
: > "$OUT"
done_sectors=0
while [ $done_sectors -lt $TOTAL ]; do
  n=$(( TOTAL - done_sectors )); [ $n -gt 96 ] && n=96
  s=$(( START + done_sectors ))
  python3 -c "import struct,sys; open(sys.argv[1],'wb').write(struct.pack('<IIII',1,$s,$n,0))" "$CMD"
  $XFEL write 0x56FF0 "$CMD" >/dev/null 2>&1
  $XFEL exec 0x4C000 >/dev/null 2>&1
  st=$($XFEL read32 0x6A000 2>/dev/null | tail -1 | tr -d '\r\n ')
  if [ "$st" != "0x000000aa" ]; then echo "FAIL at sector $s state=$st"; exit 1; fi
  $XFEL read 0x57000 $(( n * 512 )) "$CHUNK" >/dev/null 2>&1
  cat "$CHUNK" >> "$OUT"
  done_sectors=$(( done_sectors + n ))
  echo "progress $done_sectors / $TOTAL"
done
echo "DONE $OUT"
sha256sum "$OUT"
