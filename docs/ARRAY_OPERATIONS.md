Arrays and virtual disks (file-backed reference engine)

Members are regular files. Nothing here opens a physical disk, and Windows does not see these virtual disks.


jp-usd-array --root meta create raid5 m0 m1 m2 --image-bytes 67108864
jp-usd-array --root meta disk create data 33554432
jp-usd-array --root meta disk attach data
jp-usd-array --root meta disk import data backup.tar
jp-usd-array --root meta status            # exit 2 when degraded or failed
jp-usd-array --root meta replace 1 spare   # blank file at least as large
jp-usd-array --root meta rebuild 1         # safe to interrupt and re-run
jp-usd-array --root meta scrub

Behaviour after a restart

If a journalled write cannot be applied without pushing a mirror or parity array past its failure tolerance
(typically because disks are not attached yet), the journal is kept, members are not marked stale, and reads
and writes fail until the disks return.


Limits

Striped and parity arrays cannot be expanded. A span or stripe has no redundancy. Behaviour under real power
loss and on physical disks has not been tested.

