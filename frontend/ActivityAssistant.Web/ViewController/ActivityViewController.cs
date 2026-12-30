using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Mvc;

namespace ActivityAssistant.Web.ViewController;

/// <summary>The Activity form with the voice assistant (the start page).</summary>
public sealed class ActivityViewController : Controller
{
    private readonly AssistantBackendClient _backend;

    public ActivityViewController(AssistantBackendClient backend) => _backend = backend;

    public async Task<IActionResult> Index(CancellationToken ct) =>
        View(await AppShell.BuildAsync(_backend, AppSection.Activity, ct));

    [ResponseCache(Duration = 0, Location = ResponseCacheLocation.None, NoStore = true)]
    public IActionResult Error() => View();
}
