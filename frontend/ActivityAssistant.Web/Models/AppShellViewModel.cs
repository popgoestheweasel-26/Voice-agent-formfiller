namespace ActivityAssistant.Web.Models;

/// <summary>The three parts of the screen. One page holds all of them, so a meeting that is
/// being recorded keeps recording while the user fills an activity, and the other way round.</summary>
public enum AppSection
{
    Activity,
    MeetingNotes,
    Configuration,
}

public sealed class AppShellViewModel
{
    public AppSection Section { get; init; } = AppSection.Activity;

    /// <summary>The backend's form settings, or the built-in defaults when it is unreachable.</summary>
    public BackendMeta Meta { get; init; } = BackendMeta.Fallback();

    /// <summary>False when the backend did not answer while the page was drawn.</summary>
    public bool MetaFromBackend { get; init; }

    public string Title => Section switch
    {
        AppSection.MeetingNotes => "Meeting notes",
        AppSection.Configuration => "Configuration",
        _ => "Activity",
    };

    /// <summary>The section's id in the page and in the browser's address.</summary>
    public static string Key(AppSection s) => s switch
    {
        AppSection.MeetingNotes => "meetings",
        AppSection.Configuration => "config",
        _ => "activity",
    };
}
