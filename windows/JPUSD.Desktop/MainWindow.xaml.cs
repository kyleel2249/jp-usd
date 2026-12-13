using System.IO;
using System.Collections.Generic;
using System.IO.Pipes;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Diagnostics;
using System.Net.Sockets;
namespace JPUSD.Desktop;
public partial class MainWindow : Window
{
    private Process? _portableService;
    private Process? _poolService;

    public MainWindow()
    {
        InitializeComponent();
        Loaded += async (_, _) => await RefreshIdentityAndStatus();
        Closed += (_, _) =>
        {
            try
            {
                if (_portableService is { HasExited: false })
                    _portableService.Kill(entireProcessTree: true);
                _portableService?.Dispose();
                if (_poolService is { HasExited: false })
                    _poolService.Kill(entireProcessTree: true);
                _poolService?.Dispose();
            }
            catch { /* Best-effort cleanup; the service runs without elevated privileges. */ }
        };
    }

    private async Task EnsurePortableService()
    {
        try
        {
            using var existing = await SendAsync("status");
            return;
        }
        catch (Exception ex) when (ex is IOException or TimeoutException or UnauthorizedAccessException)
        {
            // No listener is available: start the app-local companion in this user session.
        }

        if (_portableService is null || _portableService.HasExited)
        {
            var serviceExe = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "service", "JPUSD.Service.exe"));
            if (!File.Exists(serviceExe))
                throw new FileNotFoundException("The portable JP-USD companion service is missing.", serviceExe);
            var start = new ProcessStartInfo(serviceExe)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                WorkingDirectory = Path.GetDirectoryName(serviceExe)!
            };
            start.Environment["JPUSD_PORTABLE_MODE"] = "1";
            _portableService = Process.Start(start) ?? throw new IOException("Could not start the portable companion service.");
        }

        for (var attempt = 0; attempt < 40; attempt++)
        {
            try
            {
                using var status = await SendAsync("status");
                return;
            }
            catch (Exception ex) when (ex is IOException or TimeoutException or UnauthorizedAccessException)
            {
                await Task.Delay(250);
            }
        }
        throw new TimeoutException("The portable JP-USD companion service did not become ready.");
    }
    private async Task<JsonDocument> SendAsync(string command, string? devicePath = null)
    {
        using var pipe = new NamedPipeClientStream(".", "JPUSD.Control.v1", PipeDirection.InOut,
            PipeOptions.Asynchronous, TokenImpersonationLevel.Impersonation);
        await pipe.ConnectAsync(4000);
        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, true) { AutoFlush = true };
        using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, true);
        var payload = new Dictionary<string, object?> { ["command"] = command };
        if (devicePath is not null) payload["devicePath"] = devicePath;
        await writer.WriteLineAsync(JsonSerializer.Serialize(payload));
        var line = await reader.ReadLineAsync() ?? throw new IOException("Service returned an empty response.");
        return JsonDocument.Parse(line);
    }
    private async Task RefreshIdentityAndStatus()
    {
        try
        {
            await EnsurePortableService();
            using var who = await SendAsync("whoami");
            var root = who.RootElement;
            OperatorState.Text = $"Authorized operator: {root.GetProperty("user").GetString()} | {root.GetProperty("access").GetString()}";
            using var status = await SendAsync("status");
            ServiceState.Text = status.RootElement.GetProperty("service").GetString() + " — connected";
            ServiceState.Foreground = System.Windows.Media.Brushes.LightGreen;
            Footer.Text = root.GetProperty("note").GetString() ?? "Operator authenticated.";
        }
        catch (Exception ex)
        {
            OperatorState.Text = "Operator identity not authorized";
            ServiceState.Text = "Service unavailable";
            ServiceState.Foreground = System.Windows.Media.Brushes.Orange;
            Footer.Text = ex.Message;
        }
    }
    private async void RefreshStatus(object sender, RoutedEventArgs e) => await RefreshIdentityAndStatus();
    private async void DiscoverDisks(object sender, RoutedEventArgs e)
    {
        try
        {
            using var doc = await SendAsync("inventory");
            var root = doc.RootElement.GetProperty("disks");
            IEnumerable<Dictionary<string, string?>> items = root.ValueKind == JsonValueKind.Array
                ? root.EnumerateArray().Select(ToRow).ToList()
                : new[] { ToRow(root) };
            DiskGrid.ItemsSource = items;
            Footer.Text = $"Discovered {items.Count()} disk(s). Inventory only; no raw-disk write operation is exposed.";
        }
        catch (Exception ex) { Footer.Text = "Inventory failed: " + ex.Message; }
    }
    private async void QueryStorportStatus(object sender, RoutedEventArgs e)
    {
        try
        {
            var path = StorportDevicePath.Text.Trim();
            using var doc = await SendAsync("storport-status", path);
            var root = doc.RootElement;
            StorportStatus.Text =
                $"Adapter: {root.GetProperty("adapterState").GetString()} | Backend ready: {root.GetProperty("backendReady").GetBoolean()} | Capabilities: {root.GetProperty("capabilities").GetUInt32()}";
            Footer.Text = "Read-only adapter status completed. A configured file-backed lab worker may advertise an attached backend; this is not proof of Windows disk enumeration or production I/O.";
        }
        catch (Exception ex)
        {
            StorportStatus.Text = "Query failed: " + ex.Message;
            Footer.Text = "Storport status is read-only. Validate the optional file-backed lab worker only in a disposable Windows VM with a dedicated test backing file.";
        }
    }
    private async void OpenPoolConsole(object sender, RoutedEventArgs e)
    {
        try
        {
            var poolExe = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "pool", "JPUSD.PoolService.exe"));
            if (!File.Exists(poolExe)) throw new FileNotFoundException("Bundled file-pool service executable is missing.", poolExe);
            var dataRoot = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "data"));
            Directory.CreateDirectory(dataRoot);
            var tokenPath = Path.Combine(dataRoot, "control.token");
            if (!await IsPoolApiAvailable())
            {
                var poolStart = new ProcessStartInfo(poolExe)
                {
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WorkingDirectory = Path.GetDirectoryName(poolExe)!
                };
                poolStart.ArgumentList.Add("--root");
                poolStart.ArgumentList.Add(dataRoot);
                poolStart.ArgumentList.Add("--token-file");
                poolStart.ArgumentList.Add(tokenPath);
                _poolService = Process.Start(poolStart);
                if (_poolService is null) throw new IOException("Could not start the file-pool service.");
                var ready = false;
                for (var attempt = 0; attempt < 40; attempt++)
                {
                    await Task.Delay(250);
                    if (await IsPoolApiAvailable()) { ready = true; break; }
                }
                if (!ready) throw new TimeoutException("The local file-pool service did not become ready.");
            }
            if (!File.Exists(tokenPath)) throw new FileNotFoundException("File-pool control token was not created.", tokenPath);
            var token = (await File.ReadAllTextAsync(tokenPath)).Trim();
            if (token.Length < 40) throw new InvalidDataException("The file-pool control token is invalid.");
            var url = "http://127.0.0.1:8765/#token=" + Uri.EscapeDataString(token);
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
            Footer.Text = "Authenticated file-pool console opened. Pool metadata is stored in your Windows user profile.";
        }
        catch (Exception ex) { Footer.Text = "Could not open file-pool console: " + ex.Message; }
    }
    private static async Task<bool> IsPoolApiAvailable()
    {
        try
        {
            using var client = new TcpClient();
            using var timeout = new CancellationTokenSource(TimeSpan.FromMilliseconds(500));
            await client.ConnectAsync("127.0.0.1", 8765, timeout.Token);
            return true;
        }
        catch (Exception ex) when (ex is SocketException or OperationCanceledException or IOException)
        { return false; }
    }
    private static Dictionary<string, string?> ToRow(JsonElement element) =>
        element.EnumerateObject().ToDictionary(p => p.Name, p => (string?)p.Value.ToString());
}
