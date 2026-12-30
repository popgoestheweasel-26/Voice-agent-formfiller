using System.Text.Json.Serialization;

namespace ActivityAssistant.Web.Models;

/// <summary>Answer of GET /frontend/health: this site and whether it reaches the backend.</summary>
public sealed class BackendStatus
{
    [JsonPropertyName("frontend")] public string Frontend { get; init; } = "ok";
    [JsonPropertyName("backend_url")] public string BackendUrl { get; init; } = "";
    [JsonPropertyName("backend_reachable")] public bool BackendReachable { get; init; }
    [JsonPropertyName("backend_ms")] public double? BackendMilliseconds { get; init; }
    [JsonPropertyName("detail")] public string? Detail { get; init; }
}
