using System.Buffers.Binary;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Win32.SafeHandles;

namespace JPUSD.Service;

/// <summary>
/// Optional lab data plane. It attaches only an explicitly configured regular
/// file to a Storport VMiniport. It never opens PhysicalDrive or raw volume paths.
/// </summary>
internal sealed class StorportBlockWorker(ILogger<StorportBlockWorker> logger) : BackgroundService
{
    private const uint IoctlMiniportProcessServiceIrp = 0x0004D038;
    private const uint GenericRead = 0x80000000, GenericWrite = 0x40000000;
    private const uint ShareReadWrite = 3, OpenExisting = 3, FileAttributeNormal = 0x80;
    private const int HeaderBytes = 64, MaxTransfer = 64 * 1024;
    private const uint Version = 2, Attach = 16, Fetch = 17, Complete = 18, Detach = 19;
    private const uint StatusOk = 0, StatusEmpty = 1;
    private const uint OpRead = 1, OpWrite = 2, OpFlush = 3;

    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr security,
        uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DeviceIoControl(SafeFileHandle handle, uint code,
        byte[] input, uint inputLength, byte[] output, uint outputLength, out uint returned, IntPtr overlapped);

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var adapterPath = Environment.GetEnvironmentVariable("JPUSD_STORPORT_PATH");
        var backingPath = Environment.GetEnvironmentVariable("JPUSD_BACKING_FILE");
        var capacityText = Environment.GetEnvironmentVariable("JPUSD_CAPACITY_BYTES");
        var blockText = Environment.GetEnvironmentVariable("JPUSD_BLOCK_SIZE");
        if (string.IsNullOrWhiteSpace(adapterPath) || string.IsNullOrWhiteSpace(backingPath) ||
            !long.TryParse(capacityText, out var capacity) || !int.TryParse(blockText, out var blockSize))
        {
            logger.LogInformation("Storport data plane is not configured. Set JPUSD_STORPORT_PATH, JPUSD_BACKING_FILE, JPUSD_CAPACITY_BYTES and JPUSD_BLOCK_SIZE to enable the isolated file-backed lab target.");
            return;
        }
        if (!Regex.IsMatch(adapterPath, @"^\\\\\.\\Scsi\d+:$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
            throw new InvalidOperationException(@"JPUSD_STORPORT_PATH must be an explicit path such as \\.\Scsi0:.");

        using var store = new DurableFileBlockStore(backingPath, capacity, blockSize);
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                using var adapter = CreateFile(adapterPath, GenericRead | GenericWrite, ShareReadWrite,
                    IntPtr.Zero, OpenExisting, FileAttributeNormal, IntPtr.Zero);
                if (adapter.IsInvalid)
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Cannot open configured Storport adapter.");

                var attach = NewHeader(Attach);
                PutU64(attach, 32, checked((ulong)(capacity / blockSize)));
                PutU32(attach, 52, checked((uint)blockSize));
                var attachResponse = Call(adapter, attach, HeaderBytes, HeaderBytes);
                ValidateHeader(attachResponse, Attach);
                var session = GetU64(attachResponse, 16);
                var attachStatus = GetU32(attachResponse, 12);
                if (attachStatus == 6 /* JPUSD_XFER_STATUS_DISABLED */)
                {
                    logger.LogWarning("Storport refused ATTACH because the lab data plane is disabled in this driver build. No LUN was exposed.");
                    return;
                }
                if (attachStatus != StatusOk || session == 0)
                    throw new IOException($"Storport ATTACH rejected (status {attachStatus}).");
                logger.LogInformation("Attached lab block backend to {AdapterPath}: {CapacityBytes} bytes, {BlockSize}-byte blocks, session {Session}.",
                    adapterPath, capacity, blockSize, session);

                try
                {
                    await Poll(adapter, store, session, stoppingToken);
                }
                finally
                {
                    try
                    {
                        var detach = NewHeader(Detach);
                        PutU64(detach, 16, session);
                        var detached = Call(adapter, detach, HeaderBytes, HeaderBytes);
                        ValidateHeader(detached, Detach);
                    }
                    catch (Exception ex) when (ex is IOException or Win32Exception or InvalidDataException)
                    { logger.LogWarning(ex, "Storport DETACH did not complete cleanly."); }
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception ex) when (ex is IOException or Win32Exception or InvalidDataException or UnauthorizedAccessException)
            {
                logger.LogError(ex, "Storport lab data-plane session failed; retrying after backoff.");
                await Task.Delay(TimeSpan.FromSeconds(3), stoppingToken);
            }
        }
    }

    private async Task Poll(SafeFileHandle adapter, DurableFileBlockStore store, ulong session, CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            var fetch = NewHeader(Fetch);
            PutU64(fetch, 16, session);
            var response = Call(adapter, fetch, HeaderBytes, HeaderBytes + MaxTransfer);
            ValidateHeader(response, Fetch);
            if (GetU64(response, 16) != session)
                throw new InvalidDataException("Storport FETCH returned a different session identifier.");
            var status = GetU32(response, 12);
            if (status == StatusEmpty || status == 2 /* stale request reclaimed by timeout/reset */)
            {
                await Task.Delay(10, token);
                continue;
            }
            if (status != StatusOk) throw new IOException($"Storport FETCH rejected (status {status}).");

            var requestId = GetU64(response, 24);
            var generation = GetU64(response, 32);
            var lba = GetU64(response, 40);
            var length = checked((int)GetU32(response, 48));
            var operation = GetU32(response, 56);
            if (requestId == 0 || generation == 0 || length <= 0 && operation != OpFlush ||
                length < 0 || length > MaxTransfer ||
                (operation != OpFlush && (length == 0 || length % store.BlockSize != 0)) ||
                (operation == OpFlush && length != 0) ||
                (operation != OpRead && operation != OpWrite && operation != OpFlush))
                throw new InvalidDataException("Storport FETCH returned invalid request metadata.");
            var expectedFetchBytes = operation == OpWrite ? HeaderBytes + length : HeaderBytes;
            if (response.Length != expectedFetchBytes)
                throw new InvalidDataException("Storport FETCH returned an unexpected payload length.");
            byte[]? readPayload = null;
            uint completionStatus = StatusOk;
            try
            {
                switch (operation)
                {
                    case OpRead:
                        readPayload = store.Read(lba, length);
                        break;
                    case OpWrite:
                        if (response.Length != HeaderBytes + length)
                            throw new InvalidDataException("Storport WRITE payload length mismatch.");
                        store.Write(lba, response.AsSpan(HeaderBytes, length).ToArray());
                        break;
                    case OpFlush:
                        store.Flush();
                        break;
                    default:
                        throw new InvalidDataException("Storport request operation is unsupported.");
                }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or OverflowException)
            {
                logger.LogError(ex, "Backend operation failed for request {RequestId}.", requestId);
                completionStatus = 5; // JPUSD_XFER_STATUS_IO_ERROR
            }

            var complete = NewHeader(Complete);
            PutU32(complete, 12, completionStatus);
            PutU64(complete, 16, session);
            PutU64(complete, 24, requestId);
            PutU64(complete, 32, generation);
            if (readPayload is not null) PutU32(complete, 48, checked((uint)readPayload.Length));
            var input = readPayload is null ? complete : complete.Concat(readPayload).ToArray();
            var completed = Call(adapter, input, checked((uint)input.Length), HeaderBytes);
            ValidateHeader(completed, Complete);
            if (GetU64(completed, 16) != session)
                throw new InvalidDataException("Storport COMPLETE response changed the session identifier.");
        }
    }

    private static byte[] Call(SafeFileHandle adapter, byte[] input, int outputLength) =>
        Call(adapter, input, checked((uint)input.Length), checked((uint)outputLength));

    private static byte[] Call(SafeFileHandle adapter, byte[] input, uint inputLength, uint outputLength)
    {
        var output = new byte[outputLength];
        if (!DeviceIoControl(adapter, IoctlMiniportProcessServiceIrp, input, inputLength,
            output, outputLength, out var returned, IntPtr.Zero))
            throw new Win32Exception(Marshal.GetLastWin32Error(), "Storport block transport IOCTL failed.");
        if (returned < HeaderBytes || returned > outputLength)
            throw new InvalidDataException($"Storport returned an invalid response length ({returned}).");
        return output.AsSpan(0, checked((int)returned)).ToArray();
    }

    private static void ValidateHeader(byte[] header, uint expectedOperation)
    {
        if (header.Length < HeaderBytes || GetU32(header, 0) != HeaderBytes ||
            GetU32(header, 4) != Version || GetU32(header, 8) != expectedOperation ||
            GetU32(header, 60) != 0)
            throw new InvalidDataException("Storport returned an invalid v2 transfer header.");
    }

    private static byte[] NewHeader(uint operation)
    {
        var b = new byte[HeaderBytes];
        PutU32(b, 0, HeaderBytes); PutU32(b, 4, Version); PutU32(b, 8, operation);
        return b;
    }
    private static uint GetU32(byte[] b, int offset) => BinaryPrimitives.ReadUInt32LittleEndian(b.AsSpan(offset, 4));
    private static ulong GetU64(byte[] b, int offset) => BinaryPrimitives.ReadUInt64LittleEndian(b.AsSpan(offset, 8));
    private static void PutU32(byte[] b, int offset, uint value) => BinaryPrimitives.WriteUInt32LittleEndian(b.AsSpan(offset, 4), value);
    private static void PutU64(byte[] b, int offset, ulong value) => BinaryPrimitives.WriteUInt64LittleEndian(b.AsSpan(offset, 8), value);
}
