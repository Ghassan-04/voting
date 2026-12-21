using System.Text.Json;
using System.Text.Json.Serialization;

namespace VoteWorker;

/// <summary>
/// The JSON message the Flask vote service puts on the Redis queue:
/// {"vote_id": "&lt;uuid&gt;", "poll_id": 1, "option_id": 3, "cast_at": "&lt;ISO-8601&gt;"}
/// It deliberately carries no user id, so a counted vote cannot be linked back to a person.
/// </summary>
public sealed class VoteMessage
{
    [JsonPropertyName("vote_id")]
    public Guid VoteId { get; set; }

    [JsonPropertyName("poll_id")]
    public long PollId { get; set; }

    [JsonPropertyName("option_id")]
    public long OptionId { get; set; }

    [JsonPropertyName("cast_at")]
    public DateTimeOffset CastAt { get; set; }

    /// <summary>Parses and validates a raw queue payload. Never throws.</summary>
    public static bool TryParse(string raw, out VoteMessage? message, out string error)
    {
        message = null;
        try
        {
            var parsed = JsonSerializer.Deserialize<VoteMessage>(raw);
            if (parsed is null) { error = "payload is JSON null"; return false; }
            if (parsed.VoteId == Guid.Empty) { error = "vote_id is missing or empty"; return false; }
            if (parsed.PollId <= 0) { error = "poll_id is missing or not positive"; return false; }
            if (parsed.OptionId <= 0) { error = "option_id is missing or not positive"; return false; }
            if (parsed.CastAt == default) { error = "cast_at is missing"; return false; }

            message = parsed;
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
