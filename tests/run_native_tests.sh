#!/usr/bin/env sh
# Host (Linux/gcc or clang) build and run of the portable native code.
set -eu
cd "$(dirname "$0")/.."
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
CC=${CC:-gcc}; S=windows/JPUSD.Storport; D=windows/JPUSD.Driver
F="-std=c11 -Wall -Wextra -Werror -Wno-unknown-pragmas -Wno-multichar -g -fsanitize=address,undefined -fno-sanitize-recover=all"
$CC $F -I$D tests/scsi_protocol_tests.c $D/JPUSD.ScsiProtocol.c -o "$out/scsi"
$CC $F -I$S tests/storport_service_protocol_tests.c -o "$out/protocol"
$CC $F -DJPUSD_REQUEST_ENGINE_USER_TEST -Itests/shim -I$S tests/storport_request_engine_tests.c $S/JPUSD.RequestEngine.c -o "$out/engine"
$CC $F -DJPUSD_REQUEST_ENGINE_USER_TEST -Itests/shim tests/transport_tests.c $S/JPUSD.Transport.c $S/JPUSD.RequestEngine.c -o "$out/transport"
# Full request-path simulation explicitly compiles the lab-enabled branch.
$CC $F -DJPUSD_ENABLE_LAB_DATA_PLANE=1 -Itests/kshim -I$S tests/miniport_tests.c $S/JPUSD.Transport.c $S/JPUSD.RequestEngine.c $S/JPUSD.Target.c $D/JPUSD.ScsiProtocol.c -o "$out/miniport"
# The default compile must refuse ATTACH and leave capacity/session unpublished.
$CC $F -Itests/kshim -I$S tests/miniport_failclosed_tests.c $S/JPUSD.Transport.c $S/JPUSD.RequestEngine.c $S/JPUSD.Target.c $D/JPUSD.ScsiProtocol.c -o "$out/miniport-failclosed"
# Block RAID core: model comparison, degraded/rebuild, crash recovery, fencing.
$CC $F -Iwindows/JPUSD.BlockRaid tests/blockraid_tests.c windows/JPUSD.BlockRaid/JPUSD.BlockRaid.c -o "$out/blockraid"
for t in scsi protocol engine transport miniport miniport-failclosed blockraid; do "$out/$t"; done
