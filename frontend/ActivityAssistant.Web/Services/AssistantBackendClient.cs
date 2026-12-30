using System.Diagnostics;
using System.Net.Http.Json;
using ActivityAssistant.Web.Models;
using Microsoft.Extensions.Options;

namespace ActivityAssistant.Web.Services;

/// <summary>
/// Calls the Python backend from the server side. The browser itself talks to the backend
/// through the proxy (/api, /ws); this client is only for what the server needs while it draws
/// a page (the form settings) and for its own health check.
/// </summary>
public sealed class AssistantBackendClient
{
    private static readonly TimeSpan MetaCacheTime = TimeSpan.FromSeconds(30);

    private readonly HttpClient _http;
    private readonly BackendOptions _options;
    private readonly ILogger<AssistantBackendClient> _log;

    // The settings change only when the backend restarts: one request every 30 s at most,
    // so drawing a page normally costs no request to the backend at all.
    private static readonly object CacheLock = new();
    private static (BackendMeta Meta, DateTime At)? _cache;

    // After a failed try, pages are drawn at once for a short while (the browser then loads the
    // settings itself), instead of each page waiting for the backend to time out again.
    private static readonly TimeSpan FailureCacheTime = TimeSpan.FromSeconds(10);
    private static DateTime? _failedAt;

    public AssistantBackendClient(HttpClient http, IOptions<BackendOptions> options, ILogger<AssistantBackendClient> log)
    {
        _http = http;
        _options = options.Value;
        _log = log;
    }

    /// <summary>The backend's form settings, or null when it does not answer in time.</summary>
    public async Task<BackendMeta?> GetMetaAsync(CancellationToken ct = default)
    {
        lock (CacheLock)
        {
            if (_cache is { } c && DateTime.UtcNow - c.At < MetaCacheTime) return c.Meta;
            if (_failedAt is { } f && DateTime.UtcNow - f < FailureCacheTime) return null;
        }
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(_options.MetaTimeoutMilliseconds);
        try
        {
            var meta = await _http.GetFromJsonAsync<BackendMeta>("api/meta", timeout.Token);
            if (meta is null || meta.ActivityFormats.Count == 0)
            {
                lock (CacheLock) _failedAt = DateTime.UtcNow;
                return null;
            }
            lock (CacheLock)
            {
                _cache = (meta, DateTime.UtcNow);
                _failedAt = null;
            }
            return meta;
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException or System.Text.Json.JsonException)
        {
            if (ct.IsCancellationRequested) return null;   // the browser went away: says nothing about the backend
            lock (CacheLock) _failedAt = DateTime.UtcNow;
            _log.LogWarning("Backend settings not available ({Reason}); the page loads them itself.", e.GetType().Name);
            return null;
        }
    }

    /// <summary>Whether the backend answers, and how fast.</summary>
    public async Task<BackendStatus> CheckAsync(CancellationToken ct = default)
    {
        var watch = Stopwatch.StartNew();
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(5));
        try
        {
            using var r = await _http.GetAsync("api/health", timeout.Token);
            return new BackendStatus
            {
                BackendUrl = _options.BaseUrl,
                BackendReachable = r.IsSuccessStatusCode,
                BackendMilliseconds = Math.Round(watch.Elapsed.TotalMilliseconds, 1),
                Detail = r.IsSuccessStatusCode ? null : $"HTTP {(int)r.StatusCode}",
            };
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
        {
            return new BackendStatus
            {
                BackendUrl = _options.BaseUrl,
                BackendReachable = false,
                Detail = e is TaskCanceledException ? "no answer within 5 s" : e.Message,
            };
        }
    }

    /// <summary>Test hook: forget the cached settings.</summary>
    public static void ClearCache()
    {
        lock (CacheLock)
        {
            _cache = null;
            _failedAt = null;
        }
    }
}
