using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Mvc;

namespace ActivityAssistant.Web.ViewController;

/// <summary>Configuration: the company CRM's connection values and client lists.</summary>
public sealed class ConfigurationViewController : Controller
{
    private readonly AssistantBackendClient _backend;

    public ConfigurationViewController(AssistantBackendClient backend) => _backend = backend;

    public async Task<IActionResult> Index(CancellationToken ct) =>
        View(await AppShell.BuildAsync(_backend, AppSection.Configuration, ct));
}
