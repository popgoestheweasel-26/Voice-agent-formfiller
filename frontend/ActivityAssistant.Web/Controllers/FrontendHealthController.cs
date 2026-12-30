using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Mvc;

namespace ActivityAssistant.Web.Controllers;

/// <summary>For monitoring and the installers: is this site up, and does it reach the backend?</summary>
[ApiController]
[Route("frontend/health")]
public sealed class FrontendHealthController : ControllerBase
{
    private readonly AssistantBackendClient _backend;

    public FrontendHealthController(AssistantBackendClient backend) => _backend = backend;

    [HttpGet]
    public async Task<ActionResult<BackendStatus>> Get(CancellationToken ct)
    {
        var status = await _backend.CheckAsync(ct);
        return status.BackendReachable ? Ok(status) : StatusCode(StatusCodes.Status503ServiceUnavailable, status);
    }
}
