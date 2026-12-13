using System.IO.Pipes;
using System.ComponentModel;
using JPUSD.Service;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using Microsoft.Extensions.Hosting;
using Microsoft.Win32;

var builder = Host.CreateApplicationBuilder(args);
if (!string.Equals(Environment.GetEnvironmentVariable("JPUSD_PORTABLE_MODE"), "1", StringComparison.Ordinal))
    builder.Services.AddWindowsService(o => o.ServiceName = "JP-USD Storage Service");
builder.Services.AddHostedService<PipeWorker>();
builder.Services.AddHostedService<StorportBlockWorker>();
await builder.Build().RunAsync();

sealed class PipeWorker(ILogger<PipeWorker> logger) : BackgroundService
{
    private const string PipeName = "JPUSD.Control.v1";
    private const string RegistryPath = @"SOFTWARE\JPUSD";

    protected override async Task ExecuteAsync(CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            try
            {
                using var pipe = NamedPipeServerStreamAcl.Create(
                    PipeName, PipeDirection.InOut, 8, PipeTransmissionMode.Byte,
                    PipeOptions.Asynchronous | PipeOptions.WriteThrough,
                    4096, 4096, CreatePipeSecurity());
                await pipe.WaitForConnectionAsync(token);
                // One stalled client must not block the listener forever.
                using var requestTimeout = CancellationTokenSource.CreateLinkedTokenSource(token);
                requestTimeout.CancelAfter(TimeSpan.FromSeconds(30));
                try { await HandleClient(pipe, requestTimeout.Token); }
                catch (OperationCanceledException) when (!token.IsCancellationRequested)
                { logger.LogWarning("Local request timed out."); }
                catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException or InvalidOperationException or ArgumentException or Win32Exception)
                { logger.LogWarning("Rejected local request: {Reason}", ex.Message); }
            }
            catch (OperationCanceledException) when (token.IsCancellationRequested) { break; }
            catch (Exception ex) { logger.LogError(ex, "Named-pipe listener failure; retrying."); await Task.Delay(1000, token); }
        }
    }

    private static string? ReadOperatorSid()
    {
        if (string.Equals(Environment.GetEnvironmentVariable("JPUSD_PORTABLE_MODE"), "1", StringComparison.Ordinal))
            return WindowsIdentity.GetCurrent().User?.Value;
        using var key = Registry.LocalMachine.OpenSubKey(RegistryPath, writable: false);
        return key?.GetValue("OperatorSid") as string;
    }

    private static PipeSecurity CreatePipeSecurity()
    {
        var security = new PipeSecurity();
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        security.AddAccessRule(new PipeAccessRule(
            new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
            PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
        security.AddAccessRule(new PipeAccessRule(
            new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
            PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
        var operatorSid = ReadOperatorSid();
        if (!string.IsNullOrWhiteSpace(operatorSid))
            security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(operatorSid),
                PipeAccessRights.ReadWrite, AccessControlType.Allow));
        return security;
    }

    private static WindowsIdentity GetClientIdentity(NamedPipeServerStream pipe)
    {
        WindowsIdentity? identity = null;
        pipe.RunAsClient(() => identity = WindowsIdentity.GetCurrent());
        return identity ?? throw new UnauthorizedAccessException("Client identity could not be established.");
    }

    private static bool IsAuthorized(WindowsIdentity identity)
    {
        var sid = identity.User?.Value;
        if (string.IsNullOrWhiteSpace(sid)) return false;
        var configuredSid = ReadOperatorSid();
        var isAdministrator = new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
        return isAdministrator || (!string.IsNullOrWhiteSpace(configuredSid) &&
            string.Equals(sid, configuredSid, StringComparison.OrdinalIgnoreCase));
    }

    private static async Task<string> ReadRequestLine(StreamReader reader, CancellationToken token)
    {
        var line = new StringBuilder();
        var next = new char[1];
        while (await reader.ReadAsync(next.AsMemory(), token) == 1 && next[0] != '\n')
        {
            if (line.Length >= 8192) throw new IOException("Oversized request.");
            line.Append(next[0]);
        }
        return line.Length > 0 ? line.ToString() : throw new IOException("Empty request.");
    }

    private async Task HandleClient(NamedPipeServerStream pipe, CancellationToken token)
    {
        // Windows only allows impersonation after data has been read from the pipe.
        using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, leaveOpen: true);
        var line = await ReadRequestLine(reader, token);

        using var identity = GetClientIdentity(pipe);
        if (!IsAuthorized(identity))
            throw new UnauthorizedAccessException("The signed-in operator identity is not authorized for JP-USD.");

        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, leaveOpen: true) { AutoFlush = true };
        using var document = JsonDocument.Parse(line);
        if (!document.RootElement.TryGetProperty("command", out var commandElement) ||
            commandElement.ValueKind != JsonValueKind.String)
            throw new JsonException("A string command is required.");

        var command = commandElement.GetString();
        var sid = identity.User?.Value ?? "unknown";
        var principal = new WindowsPrincipal(identity);
        var response = command switch
        {
            "whoami" => new {
                ok = true, user = identity.Name, sid,
                isElevatedAdministrator = principal.IsInRole(WindowsBuiltInRole.Administrator),
                access = "authorized-operator",
                capabilities = new[] { "status", "inventory", "identity", "storport-status" },
                note = "Privileged storage mutations remain disabled until the production storage backend is validated."
            },
            "status" => new {
                ok = true, service = "JP-USD Storage Service", version = "0.2.0",
                driver = "not-installed", virtualDisk = false,
                authenticatedOperatorSid = sid
            },
            "inventory" => await ReadInventory(token),
            "storport-status" => ReadStorportStatus(document.RootElement),
            _ => new { ok = false, error = "Unsupported command. Arbitrary command execution is disabled." }
        };
        logger.LogInformation("Control request {Command} from operator SID {Sid}", command, sid);
        await writer.WriteLineAsync(JsonSerializer.Serialize(response));
    }

    private static object ReadStorportStatus(JsonElement root)
    {
        if (!root.TryGetProperty("devicePath", out var pathElement) ||
            pathElement.ValueKind != JsonValueKind.String)
            throw new JsonException("storport-status requires a devicePath such as \\\\.\\Scsi0:.");

        var devicePath = pathElement.GetString();
        if (string.IsNullOrWhiteSpace(devicePath) || devicePath.Length > 64)
            throw new JsonException("The Storport devicePath is empty or too long.");

        return StorportControlClient.QueryStatus(devicePath);
    }

    private static async Task<object> ReadInventory(CancellationToken token)
    {
        var powershell = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),
            "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
        var processInfo = new System.Diagnostics.ProcessStartInfo(powershell) {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true
        };
        processInfo.ArgumentList.Add("-NoLogo");
        processInfo.ArgumentList.Add("-NoProfile");
        processInfo.ArgumentList.Add("-NonInteractive");
        processInfo.ArgumentList.Add("-Command");
        processInfo.ArgumentList.Add("$ErrorActionPreference = 'Stop'; Get-Disk | ForEach-Object { $d = $_; $parts = @(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | ForEach-Object { $p = $_; $vols = @(Get-Volume -Partition $p -ErrorAction SilentlyContinue | Select-Object DriveLetter,FileSystem,FileSystemLabel,HealthStatus,OperationalStatus,Size,SizeRemaining); [pscustomobject]@{ PartitionNumber=$p.PartitionNumber; Offset=$p.Offset; Size=$p.Size; Type=$p.Type; IsBoot=$p.IsBoot; IsSystem=$p.IsSystem; IsHidden=$p.IsHidden; AccessPaths=@($p.AccessPaths); Volumes=$vols } }); [pscustomobject]@{ Number=$d.Number; FriendlyName=$d.FriendlyName; Manufacturer=$d.Manufacturer; Model=$d.Model; SerialNumber=$d.SerialNumber; UniqueId=$d.UniqueId; UniqueIdFormat=$d.UniqueIdFormat; Path=$d.Path; Location=$d.Location; BusType=$d.BusType; FirmwareVersion=$d.FirmwareVersion; OperationalStatus=$d.OperationalStatus; HealthStatus=$d.HealthStatus; PartitionStyle=$d.PartitionStyle; Size=$d.Size; LogicalSectorSize=$d.LogicalSectorSize; PhysicalSectorSize=$d.PhysicalSectorSize; IsBoot=$d.IsBoot; IsSystem=$d.IsSystem; IsOffline=$d.IsOffline; IsReadOnly=$d.IsReadOnly; NumberOfPartitions=$d.NumberOfPartitions; Partitions=$parts } } | ConvertTo-Json -Depth 7 -Compress");
        using var process = System.Diagnostics.Process.Start(processInfo)
            ?? throw new IOException("Could not start the fixed disk inventory command.");
        var stdout = process.StandardOutput.ReadToEndAsync(token);
        var stderr = process.StandardError.ReadToEndAsync(token);
        await process.WaitForExitAsync(token);
        var output = await stdout;
        var error = await stderr;
        if (process.ExitCode != 0) throw new IOException("Get-Disk failed: " + error);
        if (output.Length > 2_000_000) throw new IOException("Disk inventory response exceeded the configured limit.");
        using var json = JsonDocument.Parse(string.IsNullOrWhiteSpace(output) ? "[]" : output);
        return new { ok = true, source = "Get-Disk", disks = json.RootElement.Clone() };
    }
}
