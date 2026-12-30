using ActivityAssistant.Web.Models;
using Yarp.ReverseProxy.Configuration;
using Yarp.ReverseProxy.Forwarder;

namespace ActivityAssistant.Web.Services;

/// <summary>
/// Forwards the backend's addresses unchanged: /api/... (form data, voice replies, meetings,
/// configuration, the API for other applications) and /ws/... (live voice and meeting audio).
/// The browser stays on one address, so no cross-site setup is needed, and audio is passed
/// through as a stream without being buffered.
/// </summary>
public static class BackendProxy
{
    public const string ClusterId = "python-backend";

    public static IReadOnlyList<RouteConfig> Routes() => new[]
    {
        new RouteConfig { RouteId = "backend-api", ClusterId = ClusterId, Match = new RouteMatch { Path = "/api/{**rest}" } },
        new RouteConfig { RouteId = "backend-ws", ClusterId = ClusterId, Match = new RouteMatch { Path = "/ws/{**rest}" } },
    };

    public static IReadOnlyList<ClusterConfig> Clusters(BackendOptions o) => new[]
    {
        new ClusterConfig
        {
            ClusterId = ClusterId,
            Destinations = new Dictionary<string, DestinationConfig>
            {
                ["backend"] = new() { Address = o.BaseUrl },
            },
            HttpRequest = new ForwarderRequestConfig
            {
                // A paused voice session or a quiet meeting sends nothing for a while.
                ActivityTimeout = TimeSpan.FromSeconds(Math.Max(30, o.ProxyIdleTimeoutSeconds)),
                // Send as soon as possible: replies and audio are small and timing matters.
                AllowResponseBuffering = false,
            },
        },
    };
}
