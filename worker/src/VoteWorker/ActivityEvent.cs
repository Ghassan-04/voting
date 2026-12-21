using System.Text.Json;
using System.Text.Json.Serialization;

namespace VoteWorker;

/// <summary>
/// One activity event published by the vote service to Kafka (schema_version 1). See docs/kafka-events.md.
/// </summary>
public sealed class ActivityEvent
{
    [JsonPropertyName("event_id")] public Guid EventId { get; set; }
    [JsonPropertyName("type")] public string? Type { get; set; }
    [JsonPropertyName("occurred_at")] public DateTimeOffset OccurredAt { get; set; }
    [JsonPropertyName("actor_user_id")] public long? ActorUserId { get; set; }
    [JsonPropertyName("subject_type")] public string? SubjectType { get; set; }
    [JsonPropertyName("subject_id")] public string? SubjectId { get; set; }
    [JsonPropertyName("ip")] public string? Ip { get; set; }
    [JsonPropertyName("data")] public JsonElement Data { get; set; }

    /// <summary>The event's data object as JSON text for the JSONB column ("{}" when absent).</summary>
    [JsonIgnore]
    public string DataJson => Data.ValueKind == JsonValueKind.Object ? Data.GetRawText() : "{}";

    /// <summary>Parses and validates a Kafka message value. Never throws.</summary>
    public static bool TryParse(string raw, out ActivityEvent? ev, out string error)
    {
        ev = null;
        try
        {
            var parsed = JsonSerializer.Deserialize<ActivityEvent>(raw);
            if (parsed is null) { error = "payload is JSON null"; return false; }
            if (parsed.EventId == Guid.Empty) { error = "event_id is missing or empty"; return false; }
            if (string.IsNullOrWhiteSpace(parsed.Type) || parsed.Type.Length > 64) { error = "type is missing or longer than 64 characters"; return false; }
            if (parsed.OccurredAt == default) { error = "occurred_at is missing"; return false; }

            ev = parsed;
            error = string.Empty;
            return true;
        }
        catch (JsonException ex)
        {
            error = $"invalid JSON: {ex.Message}";
            return false;
        }
    }
}
