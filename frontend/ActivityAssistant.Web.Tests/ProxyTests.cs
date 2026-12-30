using System.Diagnostics;
using System.Net;
using System.Net.Http.Json;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;

namespace ActivityAssistant.Web.Tests;

/// <summary>
/// The site run as it is deployed (its own process, Kestrel) in front of a fake backend: the
/// browser's /api and /ws requests must reach the backend unchanged, streamed, with the Origin
/// the backend checks.
/// </summary>
[Collection(nameof(BackendCache))]
public sealed class ProxyTests : IAsyncLifetime
{
    private const string Origin = "http://localhost:5173";
    private FakeBackend _backend = null!;
    private Process _site = null!;
    private string _url = null!;
    private readonly HttpClient _http = new();

    public async Task InitializeAsync()
    {
        _backend = await FakeBackend.StartAsync();
        var port = FakeBackend.FreePort();
        _url = $"http://127.0.0.1:{port}";

        // The site's own build output (as deployed), not the copy in the test folder.
        // (bin/<Configuration>/net10.0/ here; the site is built to bin/<Configuration>/net8.0/)
        var testBin = new DirectoryInfo(AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar));
        var configuration = testBin.Parent!.Name;
        var contentRoot = Path.GetFullPath(Path.Combine(testBin.FullName, "..", "..", "..", "..", "ActivityAssistant.Web"));
        var webBin = Path.Combine(contentRoot, "bin", configuration, "net8.0");
        var start = new ProcessStartInfo("dotnet")
        {
            ArgumentList =
            {
                Path.Combine(webBin, "ActivityAssistant.Web.dll"),
                "--urls", _url, "--contentRoot", contentRoot, "--Backend:BaseUrl", _backend.Url,
                "--Logging:LogLevel:Default", "Warning",
            },
            WorkingDirectory = contentRoot,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        start.Environment["ASPNETCORE_ENVIRONMENT"] = "Production";
        _site = Process.Start(start)!;
        _site.OutputDataReceived += (_, _) => { };
        _site.ErrorDataReceived += (_, _) => { };
        _site.BeginOutputReadLine();
        _site.BeginErrorReadLine();

        var until = DateTime.UtcNow.AddSeconds(30);
        while (true)
        {
            try
            {
                if ((await _http.GetAsync(_url + "/frontend/health")).IsSuccessStatusCode) return;
            }
            catch (HttpRequestException) { }
            if (_site.HasExited || DateTime.UtcNow > until) throw new Exception("The site did not start");
            await Task.Delay(200);
        }
    }

    public async Task DisposeAsync()
    {
        if (!_site.HasExited) _site.Kill(entireProcessTree: true);
        await _site.WaitForExitAsync();
        _site.Dispose();
        await _backend.DisposeAsync();
        _http.Dispose();
    }

    private HttpRequestMessage Get(string path)
    {
        var m = new HttpRequestMessage(HttpMethod.Get, _url + path);
        m.Headers.Add("Origin", Origin);
        return m;
    }

    [Fact]
    public async Task Api_requests_reach_the_backend_unchanged_with_the_browser_origin()
    {
        using var r = await _http.SendAsync(Get("/api/echo/options/clients?q=rah%20sh&limit=20"));
        var echo = await r.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("/api/echo/options/clients", echo.GetProperty("path").GetString());
        Assert.Equal("?q=rah%20sh&limit=20", echo.GetProperty("query").GetString());
        Assert.Equal(Origin, echo.GetProperty("origin").GetString());
    }

    [Fact]
    public async Task Backend_errors_are_passed_back_as_they_are()
    {
        using var r = await _http.SendAsync(Get("/api/denied"));
        Assert.Equal(HttpStatusCode.Forbidden, r.StatusCode);
        Assert.Equal("Origin not allowed", (await r.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("detail").GetString());
    }

    [Fact]
    public async Task Large_uploads_are_forwarded_whole()
    {
        var bytes = new byte[40 * 1024 * 1024];   // above Kestrel's usual 28.6 MB limit
        new Random(1).NextBytes(bytes);
        using var form = new MultipartFormDataContent { { new ByteArrayContent(bytes), "files", "recording.wav" } };
        using var r = await _http.PostAsync(_url + "/api/upload", form);
        Assert.Equal(HttpStatusCode.OK, r.StatusCode);
        var got = await r.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(got.GetProperty("bytes").GetInt64() > bytes.Length);
        Assert.StartsWith("multipart/form-data", got.GetProperty("contentType").GetString());
    }

    [Fact]
    public async Task Responses_are_streamed_not_buffered()
    {
        var watch = Stopwatch.StartNew();
        using var r = await _http.SendAsync(Get("/api/stream"), HttpCompletionOption.ResponseHeadersRead);
        await using var body = await r.Content.ReadAsStreamAsync();
        var buffer = new byte[5];
        await body.ReadExactlyAsync(buffer);
        Assert.Equal("first", Encoding.ASCII.GetString(buffer));
        Assert.True(watch.ElapsedMilliseconds < 1200, $"first part after {watch.ElapsedMilliseconds} ms");
    }

    [Fact]
    public async Task Voice_websocket_passes_text_and_audio_both_ways()
    {
        using var ws = new ClientWebSocket();
        ws.Options.SetRequestHeader("Origin", Origin);
        await ws.ConnectAsync(new Uri(_url.Replace("http", "ws") + "/ws/echo"), default);

        Assert.Contains($"\"origin\":\"{Origin}\"", await Receive(ws));
        await ws.SendAsync(Encoding.UTF8.GetBytes("{\"type\":\"text\",\"text\":\"hello\"}"), WebSocketMessageType.Text, true, default);
        Assert.Equal("{\"type\":\"text\",\"text\":\"hello\"}", await Receive(ws));
        await ws.SendAsync(new byte[3200], WebSocketMessageType.Binary, true, default);   // 100 ms of 16 kHz PCM
        Assert.Equal("binary:3200", await Receive(ws));

        // Round trips through the proxy stay fast (one audio chunk is sent every 100 ms).
        var times = new List<double>();
        for (var i = 0; i < 50; i++)
        {
            var watch = Stopwatch.StartNew();
            await ws.SendAsync(new byte[3200], WebSocketMessageType.Binary, true, default);
            await Receive(ws);
            times.Add(watch.Elapsed.TotalMilliseconds);
        }
        times.Sort();
        Assert.True(times[times.Count / 2] < 20, $"median round trip {times[times.Count / 2]:F1} ms");

        await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "done", default);
    }

    private static async Task<string> Receive(ClientWebSocket ws)
    {
        var buffer = new byte[64 * 1024];
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var r = await ws.ReceiveAsync(buffer, timeout.Token);
        return Encoding.UTF8.GetString(buffer, 0, r.Count);
    }
}
