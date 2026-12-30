using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Text;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;

namespace ActivityAssistant.Web.Tests;

/// <summary>
/// A stand-in for the Python backend on a free local port: the addresses the site uses, plus
/// echo endpoints that show what the proxy forwarded (path, query, Origin, body, WebSocket frames).
/// </summary>
public sealed class FakeBackend : IAsyncDisposable
{
    public const string MetaJson = """
        {"activity_formats":["Call","Email","Workshop"],"required_fields":["fund_client","activity_format"],
         "field_labels":{"fund_client":"Fund Client / Company Exec"},"max_files":7,"max_file_bytes":26214400,
         "strict_validation":true,"tts_engine":"piper","barge_in":"normal","mic_sensitivity":"normal",
         "llm_model":"qwen2.5:1.5b","note":"</script><script>alert(1)</script>"}
        """;

    private readonly WebApplication _app;
    public string Url { get; }
    public int MetaRequests;

    private FakeBackend(WebApplication app, string url)
    {
        _app = app;
        Url = url;
    }

    public static async Task<FakeBackend> StartAsync()
    {
        var port = FreePort();
        var builder = WebApplication.CreateSlimBuilder();
        builder.Logging.ClearProviders();
        builder.WebHost.UseUrls($"http://127.0.0.1:{port}");
        builder.WebHost.ConfigureKestrel(k => k.Limits.MaxRequestBodySize = null);   // as uvicorn: no limit of its own
        var app = builder.Build();
        var fake = new FakeBackend(app, $"http://127.0.0.1:{port}");

        app.UseWebSockets();
        app.MapGet("/api/meta", () =>
        {
            Interlocked.Increment(ref fake.MetaRequests);
            return Results.Text(MetaJson, "application/json");
        });
        app.MapGet("/api/health", () => Results.Json(new { ok = true }));
        app.MapGet("/api/echo/{**rest}", (HttpContext c) => Results.Json(new
        {
            path = c.Request.Path.Value,
            query = c.Request.QueryString.Value,
            origin = c.Request.Headers.Origin.ToString(),
            host = c.Request.Headers.Host.ToString(),
        }));
        app.MapPost("/api/upload", async (HttpContext c) =>
        {
            long total = 0;
            var buffer = new byte[81920];
            int n;
            while ((n = await c.Request.Body.ReadAsync(buffer)) > 0) total += n;
            return Results.Json(new { bytes = total, contentType = c.Request.ContentType });
        });
        app.MapGet("/api/denied", () => Results.Json(new { detail = "Origin not allowed" }, statusCode: 403));
        // Sends one part, waits, then the next: the proxy must pass the first part on at once.
        app.MapGet("/api/stream", async (HttpContext c) =>
        {
            c.Response.ContentType = "application/octet-stream";
            await c.Response.Body.WriteAsync("first"u8.ToArray());
            await c.Response.Body.FlushAsync();
            await Task.Delay(1500);
            await c.Response.Body.WriteAsync("second"u8.ToArray());
        });
        app.Map("/ws/echo", async (HttpContext c) =>
        {
            if (!c.WebSockets.IsWebSocketRequest)
            {
                c.Response.StatusCode = 400;
                return;
            }
            var origin = c.Request.Headers.Origin.ToString();
            using var ws = await c.WebSockets.AcceptWebSocketAsync();
            await ws.SendAsync(Encoding.UTF8.GetBytes($"{{\"type\":\"hello\",\"origin\":\"{origin}\"}}"), WebSocketMessageType.Text, true, default);
            var buffer = new byte[64 * 1024];
            while (ws.State == WebSocketState.Open)
            {
                var r = await ws.ReceiveAsync(buffer, default);
                if (r.MessageType == WebSocketMessageType.Close)
                {
                    await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "bye", default);
                    break;
                }
                // Text comes back as it is; binary (audio) is answered with its length.
                var reply = r.MessageType == WebSocketMessageType.Text
                    ? buffer.AsMemory(0, r.Count)
                    : Encoding.UTF8.GetBytes($"binary:{r.Count}");
                await ws.SendAsync(reply, WebSocketMessageType.Text, true, default);
            }
        });

        await app.StartAsync();
        return fake;
    }

    public static int FreePort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        var port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return port;
    }

    public async ValueTask DisposeAsync()
    {
        await _app.StopAsync();
        await _app.DisposeAsync();
    }
}
