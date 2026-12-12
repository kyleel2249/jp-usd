using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using Microsoft.Extensions.Hosting;

var builder = Host.CreateApplicationBuilder(args);
builder.Services.AddWindowsService(o => o.ServiceName = "JP-USD Storage Service");
builder.Services.AddHostedService<PipeWorker>();
await builder.Build().RunAsync();

sealed class PipeWorker(ILogger<PipeWorker> logger) : BackgroundService
{
    const string PipeName = "JPUSD.Control.v1";
    protected override async Task ExecuteAsync(CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            using var pipe = NamedPipeServerStreamAcl.Create(PipeName, PipeDirection.InOut, 8,
                PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.WriteThrough,
                4096, 4096, CreatePipeSecurity());
            await pipe.WaitForConnectionAsync(token);
            try { await HandleClient(pipe, token); }
            catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
            { logger.LogWarning("Rejected local request: {Reason}", ex.Message); }
        }
    }
    static PipeSecurity CreatePipeSecurity()
    {
        var s = new PipeSecurity(); s.SetAccessRuleProtection(true, false);
        s.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
            PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
        s.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
            PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
        return s;
    }
    static async Task HandleClient(Stream pipe, CancellationToken token)
    {
        using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, true);
        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, true) { AutoFlush = true };
        var line = await reader.ReadLineAsync(token);
        if (line is null || line.Length > 8192) throw new IOException("Empty or oversized request.");
        using var doc = JsonDocument.Parse(line);
        var command = doc.RootElement.GetProperty("command").GetString();
        object response = command switch
        {
            "status" => new { ok = true, service = "JP-USD Storage Service", version = "0.1.0", driver = "not-installed", virtualDisk = false },
            "inventory" => await ReadInventory(token),
            _ => new { ok = false, error = "Unsupported command. Arbitrary command execution is disabled." }
        };
        await writer.WriteLineAsync(JsonSerializer.Serialize(response));
    }
    static async Task<object> ReadInventory(CancellationToken token)
    {
        var p = new System.Diagnostics.ProcessStartInfo("powershell.exe") {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        p.ArgumentList.Add("-NoLogo"); p.ArgumentList.Add("-NoProfile"); p.ArgumentList.Add("-NonInteractive");
        p.ArgumentList.Add("-Command");
        p.ArgumentList.Add("Get-Disk | Select-Object Number,FriendlyName,SerialNumber,UniqueId,BusType,OperationalStatus,HealthStatus,PartitionStyle,Size,IsBoot,IsSystem | ConvertTo-Json -Depth 3 -Compress");
        using var process = System.Diagnostics.Process.Start(p) ?? throw new IOException("Could not start Get-Disk.");
        var stdout = process.StandardOutput.ReadToEndAsync(token); var stderr = process.StandardError.ReadToEndAsync(token);
        await process.WaitForExitAsync(token);
        var output = await stdout; var error = await stderr;
        if (process.ExitCode != 0) throw new IOException("Get-Disk failed: " + error);
        using var json = JsonDocument.Parse(string.IsNullOrWhiteSpace(output) ? "[]" : output);
        return new { ok = true, source = "Get-Disk", disks = json.RootElement.Clone() };
    }
}