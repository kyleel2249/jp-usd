using System.Buffers.Binary;
using System.Security.Cryptography;

namespace JPUSD.Service;

/// <summary>
/// Lab-only durable block store over one explicitly configured regular file.
/// It is not a physical-disk allocator. A single checksummed redo record is
/// committed to a sidecar WAL before data is written; recovery replays it.
/// </summary>
internal sealed class DurableFileBlockStore : IDisposable
{
    private static readonly byte[] Magic = "JPUSDBW1"u8.ToArray();
    private const int HeaderBytes = 56;
    private const int MaximumTransferBytes = 64 * 1024;
    private readonly object _gate = new();
    private readonly FileStream _data;
    private readonly FileStream _wal;
    private readonly long _capacity;
    private readonly int _blockSize;

    internal DurableFileBlockStore(string path, long capacityBytes, int blockSize)
    {
        if (string.IsNullOrWhiteSpace(path) || !Path.IsPathFullyQualified(path))
            throw new ArgumentException("Backing file must be an explicit absolute path.", nameof(path));
        if (capacityBytes <= 0 || (blockSize != 512 && blockSize != 4096) || capacityBytes % blockSize != 0)
            throw new ArgumentOutOfRangeException(nameof(capacityBytes), "Capacity must be positive and block aligned.");

        if (OperatingSystem.IsWindows())
        {
            var normalized = path.Replace('/', '\\');
            var localDrivePath = normalized.Length >= 3 &&
                char.IsAsciiLetter(normalized[0]) && normalized[1] == ':' && normalized[2] == '\\';
            if (!localDrivePath || normalized.StartsWith(@"\\.\", StringComparison.OrdinalIgnoreCase) ||
                normalized.StartsWith(@"\\?\GLOBALROOT\Device\", StringComparison.OrdinalIgnoreCase) ||
                normalized.StartsWith(@"\Device\Harddisk", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("Only a local drive-letter regular-file path is accepted; device and volume namespaces are forbidden.", nameof(path));
        }

        var fullPath = Path.GetFullPath(path);
        var labRoot = Path.GetFullPath(Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "JPUSD", "Lab"));
        var labPrefix = labRoot.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        if (!fullPath.StartsWith(labPrefix, StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Lab backing files must be stored beneath ProgramData\\JPUSD\\Lab.", nameof(path));
        Directory.CreateDirectory(labRoot);
        if ((File.GetAttributes(labRoot) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("JP-USD lab directory cannot be a reparse point.");
        var existed = File.Exists(fullPath);
        if (existed && (File.GetAttributes(fullPath) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Backing file cannot be a reparse point.");
        _data = new FileStream(fullPath, existed ? FileMode.Open : FileMode.CreateNew,
            FileAccess.ReadWrite, FileShare.Read, 4096, FileOptions.RandomAccess | FileOptions.WriteThrough);
        try
        {
            if (!existed)
            {
                _data.SetLength(capacityBytes);
                _data.Flush(true);
            }
            else if (_data.Length != capacityBytes)
                throw new IOException("Existing backing file capacity differs from configured capacity.");

            _capacity = capacityBytes;
            _blockSize = blockSize;
            var walPath = fullPath + ".wal";
            if (File.Exists(walPath) && (File.GetAttributes(walPath) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("WAL sidecar cannot be a reparse point.");
            _wal = new FileStream(walPath, FileMode.OpenOrCreate, FileAccess.ReadWrite,
                FileShare.None, 4096, FileOptions.WriteThrough);
            Recover();
        }
        catch
        {
            _wal?.Dispose();
            _data.Dispose();
            throw;
        }
    }

    internal long CapacityBytes => _capacity;
    internal int BlockSize => _blockSize;

    private void ValidateRange(ulong lba, int length)
    {
        if (length < 0 || length > MaximumTransferBytes || length % _blockSize != 0)
            throw new ArgumentOutOfRangeException(nameof(length), "Transfer must be block aligned and no larger than 64 KiB.");
        var offset = checked((long)lba * _blockSize);
        if (offset < 0 || offset > _capacity || length > _capacity - offset)
            throw new IOException("Logical block range is outside the configured virtual disk.");
    }

    private void Recover()
    {
        lock (_gate)
        {
            if (_wal.Length == 0) return;
            if (_wal.Length < HeaderBytes || _wal.Length > HeaderBytes + MaximumTransferBytes)
                throw new IOException("WAL is truncated or exceeds the supported record size.");
            var record = new byte[checked((int)_wal.Length)];
            _wal.Position = 0;
            _wal.ReadExactly(record);
            if (!record.AsSpan(0, 8).SequenceEqual(Magic) ||
                BinaryPrimitives.ReadInt32LittleEndian(record.AsSpan(8, 4)) != 1)
                throw new IOException("WAL magic or version is invalid.");
            var offset = BinaryPrimitives.ReadInt64LittleEndian(record.AsSpan(12, 8));
            var length = BinaryPrimitives.ReadInt32LittleEndian(record.AsSpan(20, 4));
            if (length <= 0 || length > MaximumTransferBytes || record.Length != HeaderBytes + length ||
                offset < 0 || offset > _capacity || length > _capacity - offset || length % _blockSize != 0 ||
                offset % _blockSize != 0)
                throw new IOException("WAL record range or length is invalid.");
            var payload = record.AsSpan(HeaderBytes, length);
            var digest = SHA256.HashData(payload);
            if (!CryptographicOperations.FixedTimeEquals(digest, record.AsSpan(24, 32)))
                throw new IOException("WAL checksum mismatch; refusing unsafe replay.");
            RandomAccess.Write(_data.SafeFileHandle, payload, offset);
            _data.Flush(true);
            _wal.SetLength(0);
            _wal.Flush(true);
        }
    }

    internal byte[] Read(ulong lba, int length)
    {
        lock (_gate)
        {
            ValidateRange(lba, length);
            var offset = checked((long)lba * _blockSize);
            var result = new byte[length];
            var completed = 0;
            while (completed < result.Length)
            {
                var read = RandomAccess.Read(_data.SafeFileHandle, result.AsSpan(completed), offset + completed);
                if (read == 0) throw new EndOfStreamException("Backing file ended before the requested block range.");
                completed += read;
            }
            return result;
        }
    }

    internal void Write(ulong lba, byte[] payload)
    {
        ArgumentNullException.ThrowIfNull(payload);
        lock (_gate)
        {
            ValidateRange(lba, payload.Length);
            var offset = checked((long)lba * _blockSize);
            var record = new byte[HeaderBytes + payload.Length];
            Magic.CopyTo(record, 0);
            BinaryPrimitives.WriteInt32LittleEndian(record.AsSpan(8, 4), 1);
            BinaryPrimitives.WriteInt64LittleEndian(record.AsSpan(12, 8), offset);
            BinaryPrimitives.WriteInt32LittleEndian(record.AsSpan(20, 4), payload.Length);
            SHA256.HashData(payload).CopyTo(record, 24);
            payload.CopyTo(record, HeaderBytes);

            _wal.SetLength(0);
            _wal.Position = 0;
            _wal.Write(record);
            _wal.Flush(true);
            RandomAccess.Write(_data.SafeFileHandle, payload, offset);
            _data.Flush(true);
            _wal.SetLength(0);
            _wal.Flush(true);
        }
    }

    internal void Flush()
    {
        lock (_gate)
        {
            _data.Flush(true);
            _wal.Flush(true);
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            _wal.Dispose();
            _data.Dispose();
        }
    }
}
