using VoteWorker;
using Xunit;

namespace VoteWorker.Tests;

public class VoteMessageTests
{
    private const string Id = "b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d";

    [Fact]
    public void Parses_message_in_the_exact_format_sent_by_the_flask_service()
    {
        // Python: datetime.now(timezone.utc).isoformat() => microseconds + "+00:00"
        var id = Guid.NewGuid();
        Assert.True(VoteMessage.TryParse(TestData.Message(id, optionId: 7, pollId: 3), out var msg, out _));
        Assert.Equal(id, msg!.VoteId);
        Assert.Equal(3, msg.PollId);
        Assert.Equal(7, msg.OptionId);
        Assert.Equal(new DateTimeOffset(2026, 11, 30, 10, 0, 0, TimeSpan.Zero).AddTicks(1234560), msg.CastAt);
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("null")]
    [InlineData("{}")]
    [InlineData("{\"vote_id\":\"00000000-0000-0000-0000-000000000000\",\"poll_id\":1,\"option_id\":1,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":0,\"option_id\":1,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":1,\"option_id\":-4,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":1,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":\"one\",\"option_id\":1,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":1,\"option_id\":1.5,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"poll_id\":1,\"option_id\":1}")]
    [InlineData("{\"vote_id\":\"not-a-guid\",\"poll_id\":1,\"option_id\":1,\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    [InlineData("{\"vote_id\":\"" + Id + "\",\"option\":\"a\",\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")] // old pre-poll format
    public void Rejects_invalid_messages_without_throwing(string raw)
    {
        Assert.False(VoteMessage.TryParse(raw, out var msg, out var error));
        Assert.Null(msg);
        Assert.False(string.IsNullOrEmpty(error));
    }
}
