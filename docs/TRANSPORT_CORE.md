# Bounded async transport core (host-verified; not yet wired into the miniport)

`windows/JPUSD.Storport/JPUSD.Transport.{h,c}` is a portable policy layer on top of `JPUSD.RequestEngine`:
a fixed 64-slot table, FIFO of undispatched requests, service `Pull`/`Complete`, SRB cancellation,
timeout sweep and adapter reset by generation. It allocates nothing, performs no I/O, takes no locks
(caller serializes with one lock) and reclaims each SRB through a callback exactly once.

## Verified
`tests/transport_tests.c` (Linux host build with `tests/shim/windows.h`, `-fsanitize=address,undefined`) covers
round trip, wrong-generation and duplicate completion rejection, bounded-queue FULL, invalid parameters,
cancel, timeout, late-completion rejection, reset + generation bump, and a 300,000-step deterministic
randomized model check that every SRB is reclaimed exactly once. Result: passed.

Run: `gcc -std=c11 -Wall -Wextra -DJPUSD_REQUEST_ENGINE_USER_TEST=1 -Itests/shim tests/transport_tests.c windows/JPUSD.Storport/JPUSD.Transport.c windows/JPUSD.Storport/JPUSD.RequestEngine.c && ./a.out`

## Not done
Not referenced by `JPUSD.Storport.vcxproj`; not compiled with the WDK; no spinlock/DPC timer; no IOCTL
pull/complete wire messages or payload buffer path; no kernel-mode test. The miniport still completes every
SRB as NO_DEVICE and exposes no disk.
