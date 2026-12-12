# Partition recovery (`jp-usd-recover`)

Use when a drive shows as RAW, "Not Initialized", or without its partitions.

**Do not** click Initialize or Format, and do not run `DriveManager.ps1 -Action Initialize` on that disk:
a damaged partition table also reads as RAW, and initializing destroys what is left.

1. `jp-usd-recover diagnose \\.\PhysicalDrive2` (Linux: `/dev/sdX`). Read-only; needs administrator/root.
2. `jp-usd-recover plan <drive>` shows the action, the byte ranges and a plan ID.
3. `jp-usd-recover apply <drive> --confirm <plan id> --undo-file E:\undo.json` (undo file on another drive).
4. Reconnect the drive. To reverse: `jp-usd-recover undo <drive> --undo-file E:\undo.json`.

Actions: `restore-gpt`, `restore-boot` (NTFS, exFAT, FAT32 backup boot records), `rebuild-table`.

Limits: the lost-volume scan checks 1 MiB boundaries and sector 63, finds NTFS/exFAT/FAT16/FAT32/ext,
and can take hours on a large drive. It cannot decrypt BitLocker/LUKS, repair failing hardware,
or rebuild file tables. Image a drive with read errors before writing to it.
Tested on disk images only, not yet on physical hardware or Windows.
