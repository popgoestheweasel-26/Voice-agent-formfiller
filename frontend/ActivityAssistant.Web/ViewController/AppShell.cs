using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;

namespace ActivityAssistant.Web.ViewController;

/// <summary>Builds the page model shared by the three sections.</summary>
internal static class AppShell
{
    public static async Task<AppShellViewModel> BuildAsync(AssistantBackendClient backend, AppSection section, CancellationToken ct)
    {
        var meta = await backend.GetMetaAsync(ct);
        return new AppShellViewModel
        {
            Section = section,
            Meta = meta ?? BackendMeta.Fallback(),
            MetaFromBackend = meta is not null,
        };
    }
}
