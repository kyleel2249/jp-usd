using System.IO;
using System.IO.Pipes;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Windows;
namespace JPUSD.Desktop;
public partial class MainWindow : Window
{
    public MainWindow() { InitializeComponent(); Loaded += async (_, _) => await RefreshIdentityAndStatus(); }
    private async Task<JsonDocument> SendAsync(string command)
    {
        using var pipe = new NamedPipeClientStream(".", "JPUSD.Control.v1", PipeDirection.InOut,
            PipeOptions.Asynchronous, TokenImpersonationLevel.Impersonation);
        await pipe.ConnectAsync(4000);
        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, true) { AutoFlush = true };
        using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, true);
        await writer.WriteLineAsync(JsonSerializer.Serialize(new { command }));
        var line = await reader.ReadLineAsync() ?? throw new IOException("Service returned an empty response.");
        return JsonDocument.Parse(line);
    }
    private async Task RefreshIdentityAndStatus()
    {
        try
        {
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
    private static Dictionary<string, string?> ToRow(JsonElement element) =>
        element.EnumerateObject().ToDictionary(p => p.Name, p => (string?)p.Value.ToString());
}
