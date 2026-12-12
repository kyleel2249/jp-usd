using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.Marshalling;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

namespace JPUSD.Service;

internal static class StorportControlClient
{
    // From ntddscsi.h: CTL_CODE(FILE_DEVICE_CONTROLLER, 0x040e,
    // METHOD_BUFFERED, FILE_READ_ACCESS | FILE_WRITE_ACCESS).
    private const uint IoctlMiniportProcessServiceIrp = 0x0004D038;
    private const uint GenericRead = 0x80000000;
    private const uint GenericWrite = 0x40000000;
    private const uint ShareReadWrite = 0x00000003;
    private const uint OpenExisting = 3;
    private const uint FileAttributeNormal = 0x00000080;
    private const uint ProtocolVersion = 1;
    private const uint QueryStatusOperation = 1;
    private static long _nextRequestId;

    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    private struct ServiceRequest
    {
        public uint Size;
        public uint Version;
        public uint Operation;
        public uint Reserved;
        public ulong RequestId;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    private struct ServiceResponse
    {
        public uint Size;
        public uint Version;
        public uint Status;
        public uint AdapterState;
        public uint Capabilities;
        public uint Reserved;
        public ulong RequestId;
        public ulong Generation;
    }

    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(
        string fileName, uint desiredAccess, uint shareMode, IntPtr securityAttributes,
        uint creationDisposition, uint flagsAndAttributes, IntPtr templateFile);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DeviceIoControl(
        SafeFileHandle device, uint controlCode,
        byte[] inputBuffer, uint inputBufferSize,
        byte[] outputBuffer, uint outputBufferSize,
        out uint bytesReturned, IntPtr overlapped);

    internal static object QueryStatus(string devicePath)
    {
        if (string.IsNullOrWhiteSpace(devicePath) ||
            !Regex.IsMatch(devicePath, @"^\\\\\.\\Scsi\d+:$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
        {
            throw new ArgumentException(
                @"Device path must be an explicit SCSI port path such as \\.\Scsi0:.",
                nameof(devicePath));
        }

        if (Marshal.SizeOf<ServiceRequest>() != 24 || Marshal.SizeOf<ServiceResponse>() != 40)
            throw new InvalidOperationException("Storport control protocol ABI size mismatch.");

        using var device = CreateFile(
            devicePath, GenericRead | GenericWrite, ShareReadWrite, IntPtr.Zero,
            OpenExisting, FileAttributeNormal, IntPtr.Zero);

        if (device.IsInvalid)
            throw new Win32Exception(Marshal.GetLastWin32Error(), $"Cannot open Storport adapter '{devicePath}'.");

        var request = new ServiceRequest
        {
            Size = 24,
            Version = ProtocolVersion,
            Operation = QueryStatusOperation,
            Reserved = 0,
            RequestId = unchecked((ulong)Interlocked.Increment(ref _nextRequestId))
        };

        var input = MemoryMarshal.AsBytes(MemoryMarshal.CreateReadOnlySpan(ref request, 1)).ToArray();
        var output = new byte[40];

        if (!DeviceIoControl(device, IoctlMiniportProcessServiceIrp,
                input, (uint)input.Length, output, (uint)output.Length,
                out var bytesReturned, IntPtr.Zero))
        {
            throw new Win32Exception(Marshal.GetLastWin32Error(),
                $"Storport status request failed for '{devicePath}'.");
        }

        if (bytesReturned != 40)
            throw new InvalidDataException($"Storport returned {bytesReturned} bytes; expected 40.");

        var response = MemoryMarshal.Read<ServiceResponse>(output);
        if (response.Size != 40 || response.Version != ProtocolVersion ||
            response.RequestId != request.RequestId || response.Reserved != 0)
        {
            throw new InvalidDataException("Storport returned an invalid or mismatched status response.");
        }

        if (response.Status != 0)
            throw new Win32Exception(unchecked((int)response.Status),
                "Storport miniport rejected the status request.");

        var state = response.AdapterState switch
        {
            1 => "discovered",
            2 => "running",
            3 => "stopped",
            4 => "removed",
            _ => "unknown"
        };

        return new
        {
            ok = true,
            devicePath,
            protocolVersion = response.Version,
            requestId = response.RequestId,
            adapterState = state,
            backendReady = (response.Capabilities & 1) != 0,
            capabilities = response.Capabilities,
            generation = response.Generation,
            note = "Status-only control channel. No block backend is currently advertised."
        };
    }
}
