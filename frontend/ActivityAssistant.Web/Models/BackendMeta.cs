using System.Text.Json.Serialization;

namespace ActivityAssistant.Web.Models;

/// <summary>The form settings the backend publishes at GET /api/meta (backend/app/form_spec.py
/// is the source of truth). Drawn into the page so the form is complete on first paint.</summary>
public sealed class BackendMeta
{
    [JsonPropertyName("activity_formats")] public List<string> ActivityFormats { get; set; } = new();
    [JsonPropertyName("required_fields")] public List<string> RequiredFields { get; set; } = new();
    [JsonPropertyName("field_labels")] public Dictionary<string, string> FieldLabels { get; set; } = new();
    [JsonPropertyName("max_files")] public int MaxFiles { get; set; } = 5;
    [JsonPropertyName("max_file_bytes")] public long MaxFileBytes { get; set; } = 25 * 1024 * 1024;
    [JsonPropertyName("strict_validation")] public bool StrictValidation { get; set; }
    [JsonPropertyName("tts_engine")] public string TtsEngine { get; set; } = "kokoro";
    [JsonPropertyName("barge_in")] public string? BargeIn { get; set; }
    [JsonPropertyName("mic_sensitivity")] public string? MicSensitivity { get; set; }

    /// <summary>Everything else the backend sends is kept and passed on unchanged.</summary>
    [JsonExtensionData] public Dictionary<string, object?>? Extra { get; set; }

    /// <summary>Used while the backend cannot be reached: the form still works by hand.</summary>
    public static BackendMeta Fallback() => new()
    {
        ActivityFormats = new() { "Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke" },
        RequiredFields = new() { "fund_client", "activity_format" },
    };
}
