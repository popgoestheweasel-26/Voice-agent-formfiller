namespace ActivityAssistant.Web.Models;

/// <summary>Where the Python backend runs ("Backend" in appsettings.json).</summary>
public sealed class BackendOptions
{
    public const string Section = "Backend";

    /// <summary>The backend's address. It listens on this computer only.</summary>
    public string BaseUrl { get; set; } = "http://127.0.0.1:8000";

    /// <summary>How long a forwarded request or voice connection may stay silent before it is
    /// closed. Voice and meeting connections can be quiet for minutes (paused), so this is long.</summary>
    public int ProxyIdleTimeoutSeconds { get; set; } = 3600;

    /// <summary>How long the page waits for the backend's settings while it is being drawn.
    /// Kept short: if the backend is slow or down the page still opens and loads them itself.</summary>
    public int MetaTimeoutMilliseconds { get; set; } = 1500;

    /// <summary>Largest request body forwarded (activity files, meeting audio), in megabytes.</summary>
    public int MaxRequestBodyMegabytes { get; set; } = 300;
}
