using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Mvc;

namespace ActivityAssistant.Web.ViewController;

/// <summary>Meeting notes: record a meeting, live transcript, summary.</summary>
public sealed class MeetingNotesViewController : Controller
{
    private readonly AssistantBackendClient _backend;

    public MeetingNotesViewController(AssistantBackendClient backend) => _backend = backend;

    public async Task<IActionResult> Index(CancellationToken ct) =>
        View(await AppShell.BuildAsync(_backend, AppSection.MeetingNotes, ct));
}
