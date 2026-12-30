using System.Net;
using System.Text.Json;
using System.Text.RegularExpressions;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Mvc.Testing;

namespace ActivityAssistant.Web.Tests;

/// <summary>The pages, drawn with the backend up and with it down.</summary>
[Collection(nameof(BackendCache))]
public sealed class PageTests : IAsyncLifetime
{
    private FakeBackend _backend = null!;

    public async Task InitializeAsync()
    {
        AssistantBackendClient.ClearCache();
        _backend = await FakeBackend.StartAsync();
    }

    public async Task DisposeAsync()
    {
        AssistantBackendClient.ClearCache();
        await _backend.DisposeAsync();
    }

    private static WebApplicationFactory<Program> Site(string backendUrl) =>
        new WebApplicationFactory<Program>().WithWebHostBuilder(b => b.UseSetting("Backend:BaseUrl", backendUrl));

    private static string? SectionShown(string html)
    {
        var shown = Regex.Matches(html, "<section class=\"app-section\" data-section=\"(\\w+)\"(?<hidden> hidden=\"hidden\")?")
            .Where(m => !m.Groups["hidden"].Success).Select(m => m.Groups[1].Value).ToList();
        Assert.Single(shown);
        return shown[0];
    }

    private static JsonElement ScriptJson(string html, string id)
    {
        var m = Regex.Match(html, $"<script id=\"{id}\" type=\"application/json\">(.*?)</script>", RegexOptions.Singleline);
        Assert.True(m.Success, $"#{id} is missing");
        return JsonDocument.Parse(m.Groups[1].Value).RootElement;
    }

    [Theory]
    [InlineData("/", "activity")]
    [InlineData("/ActivityView", "activity")]
    [InlineData("/MeetingNotesView", "meetings")]
    [InlineData("/ConfigurationView", "config")]
    public async Task Each_address_opens_its_section_in_the_one_page(string path, string section)
    {
        await using var site = Site(_backend.Url);
        var html = await site.CreateClient().GetStringAsync(path);

        Assert.Equal(section, SectionShown(html));
        Assert.Equal(section, ScriptJson(html, "app-boot").GetProperty("section").GetString());
        // All three sections are in the page, so moving between them keeps recordings running.
        Assert.Contains("id=\"activity-form\"", html);
        Assert.Contains("id=\"meeting-notes-root\"", html);
        Assert.Contains("id=\"config-root\"", html);
        Assert.Contains("id=\"voice-root\"", html);
        Assert.Contains("id=\"review-modal\"", html);
        Assert.Matches("<script type=\"module\" src=\"/js/app.js\\?v=[^\"]+\"", html);
    }

    [Fact]
    public async Task The_backend_settings_are_in_the_page_and_fetched_once()
    {
        await using var site = Site(_backend.Url);
        var client = site.CreateClient();
        var html = await client.GetStringAsync("/");
        await client.GetStringAsync("/MeetingNotesView");

        var meta = ScriptJson(html, "app-meta");
        Assert.Equal(["Call", "Email", "Workshop"], meta.GetProperty("activity_formats").EnumerateArray().Select(e => e.GetString()));
        Assert.True(meta.GetProperty("strict_validation").GetBoolean());
        Assert.Equal("qwen2.5:1.5b", meta.GetProperty("llm_model").GetString());   // unknown fields are passed on too
        Assert.True(ScriptJson(html, "app-boot").GetProperty("metaFromBackend").GetBoolean());
        Assert.Contains("<option value=\"Workshop\">Workshop</option>", html);
        Assert.Contains("maxlength=\"200\"", html);                                   // strict mode
        Assert.DoesNotContain("backend-offline-banner", html);
        Assert.Equal(1, _backend.MetaRequests);                                       // the second page used the cache
    }

    [Fact]
    public async Task Text_from_the_backend_cannot_end_the_settings_script()
    {
        await using var site = Site(_backend.Url);
        var html = await site.CreateClient().GetStringAsync("/");
        Assert.DoesNotContain("<script>alert(1)</script>", html);
        Assert.Equal("</script><script>alert(1)</script>", ScriptJson(html, "app-meta").GetProperty("note").GetString());
    }

    [Fact]
    public async Task With_the_backend_down_the_form_still_opens_for_manual_entry()
    {
        await using var site = Site($"http://127.0.0.1:{FakeBackend.FreePort()}");
        var response = await site.CreateClient().GetAsync("/");
        var html = await response.Content.ReadAsStringAsync();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Contains("backend-offline-banner", html);
        Assert.False(ScriptJson(html, "app-boot").GetProperty("metaFromBackend").GetBoolean());
        var formats = ScriptJson(html, "app-meta").GetProperty("activity_formats").EnumerateArray().Select(e => e.GetString());
        Assert.Contains("Meeting In-Person", formats);
        Assert.Contains("<option value=\"Call\">Call</option>", html);
    }

    [Fact]
    public async Task With_the_backend_down_only_the_first_page_waits_for_it()
    {
        // A backend that accepts the connection and never answers: the page waits its full timeout once.
        using var silent = new System.Net.Sockets.TcpListener(IPAddress.Loopback, 0);
        silent.Start();
        var port = ((IPEndPoint)silent.LocalEndpoint).Port;
        await using var site = new WebApplicationFactory<Program>().WithWebHostBuilder(b => b
            .UseSetting("Backend:BaseUrl", $"http://127.0.0.1:{port}")
            .UseSetting("Backend:MetaTimeoutMilliseconds", "800"));
        var client = site.CreateClient();

        var first = System.Diagnostics.Stopwatch.StartNew();
        Assert.Contains("backend-offline-banner", await client.GetStringAsync("/"));
        Assert.True(first.ElapsedMilliseconds >= 700, $"first page after {first.ElapsedMilliseconds} ms");

        var second = System.Diagnostics.Stopwatch.StartNew();
        Assert.Contains("backend-offline-banner", await client.GetStringAsync("/MeetingNotesView"));
        Assert.True(second.ElapsedMilliseconds < 400, $"second page after {second.ElapsedMilliseconds} ms");
    }

    [Fact]
    public async Task Health_reports_whether_the_backend_answers()
    {
        await using (var up = Site(_backend.Url))
        {
            var r = await up.CreateClient().GetAsync("/frontend/health");
            Assert.True(r.StatusCode == HttpStatusCode.OK, await r.Content.ReadAsStringAsync());
            Assert.True(JsonDocument.Parse(await r.Content.ReadAsStringAsync()).RootElement.GetProperty("backend_reachable").GetBoolean());
        }
        await using var down = Site($"http://127.0.0.1:{FakeBackend.FreePort()}");
        var d = await down.CreateClient().GetAsync("/frontend/health");
        Assert.Equal(HttpStatusCode.ServiceUnavailable, d.StatusCode);
    }

    [Fact]
    public async Task Library_files_and_scripts_are_served()
    {
        await using var site = Site(_backend.Url);
        var client = site.CreateClient();
        foreach (var path in new[]
        {
            "/js/app.js", "/js/ui/activityForm.js", "/js/ui/meetingNotes.js", "/js/ui/configPanel.js",
            "/css/site.css", "/lib/select2/select2.min.js", "/lib/bootstrap/bootstrap.bundle.min.js",
            "/worklets/pcm-recorder.js",
        })
        {
            var r = await client.GetAsync(path);
            Assert.True(r.IsSuccessStatusCode, $"{path}: {(int)r.StatusCode}");
        }
    }
}

/// <summary>The backend settings cache is shared: tests that use it do not run in parallel.</summary>
[CollectionDefinition(nameof(BackendCache), DisableParallelization = true)]
public sealed class BackendCache { }
