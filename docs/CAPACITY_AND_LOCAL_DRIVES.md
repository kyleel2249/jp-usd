# True capacity, extending space, and local drives

## True capacity
Console: **Drives and true capacity**. Command line: `jp-usd-capacity write|verify|clean E:\`.

- Writes patterned files into free space, reads them back with the OS cache bypassed, then reports
  advertised bytes, proven bytes, bad, missing and wrapped-around (counterfeit) bytes.
- Only free space is tested. Empty the drive (after backup) to test more of it.
- A full test of a large slow drive takes hours. A size limit gives a partial result only.
- A counterfeit drive can corrupt existing files while being filled. Back up first.
- For the strongest result, eject, reconnect, then **Verify again**.

## Extending space
No software can raise a drive's physical capacity. Real options, using the installed `tools` folder
(all are dry runs without `-Execute`):

| Goal | Command |
| --- | --- |
| Use unallocated space | `.\CapacityManager.ps1 -Action Find`, then `-Action UseFreeSpace` |
| Grow a partition into adjacent free space | `.\DriveManager.ps1 -Action Resize -Letter D` |
| Add another disk to a Storage Spaces pool (erases that disk) | `.\CapacityManager.ps1 -Action ExpandPool` |

Back up before any partition or pool change. No tool can rule out hardware or power failure.

## Removable drive as a local disk
```powershell
.\LocalDrive.ps1 -Action Status
.\LocalDrive.ps1 -Action MakeLocal -SourceLetter E -Letter J            # preview
.\LocalDrive.ps1 -Action MakeLocal -SourceLetter E -Letter J -Execute
.\LocalDrive.ps1 -Action Detach -Name local-E -Execute                  # before unplugging
.\LocalDrive.ps1 -Action Attach -Name local-E -Execute                  # after reconnecting
```
- `J:` is reported by Windows as a fixed local disk. It lives in `E:\JPUSD\local-E.vhdx`.
- The source drive must be NTFS or ReFS. Existing files stay.
- Unplugging without `Detach` can corrupt the virtual disk.
- A background task reattaches it after a restart or replug. `Detach` pauses that task.
- A drive with no file system, a phone (MTP) or an optical disc cannot host it.
