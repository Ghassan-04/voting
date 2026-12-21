using Microsoft.Extensions.Logging.Abstractions;
using VoteWorker;
using Xunit;

namespace VoteWorker.Tests;

public class ActivityEventTests
{
    private const string Good =
        "{\"schema_version\":1,\"event_id\":\"b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d\",\"type\":\"user.login_failed\"," +
        "\"occurred_at\":\"2026-12-01T08:30:00.123456+00:00\",\"source\":\"vote\",\"actor_user_id\":42," +
        "\"subject_type\":\"user\",\"subject_id\":\"42\",\"ip\":\"10.0.0.5\",\"data\":{\"reason\":\"wrong_password\"}}";

    [Fact]
    public void Parses_the_event_format_published_by_the_flask_service()
    {
        Assert.True(ActivityEvent.TryParse(Good, out var ev, out _));
        Assert.Equal("user.login_failed", ev!.Type);
        Assert.Equal(42, ev.ActorUserId);
        Assert.Equal("42", ev.SubjectId);
        Assert.Equal("10.0.0.5", ev.Ip);
        Assert.Contains("wrong_password", ev.DataJson);
    }

    [Fact]
    public void Missing_optional_fields_are_fine_and_data_defaults_to_an_empty_object()
    {
        var raw = "{\"event_id\":\"b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d\",\"type\":\"x\",\"occurred_at\":\"2026-12-01T08:30:00+00:00\"}";
        Assert.True(ActivityEvent.TryParse(raw, out var ev, out _));
        Assert.Null(ev!.ActorUserId);
        Assert.Equal("{}", ev.DataJson);
    }

    [Theory]
    [InlineData("garbage")]
    [InlineData("null")]
    [InlineData("{}")]
    [InlineData("{\"event_id\":\"00000000-0000-0000-0000-000000000000\",\"type\":\"x\",\"occurred_at\":\"2026-12-01T08:30:00+00:00\"}")]
    [InlineData("{\"event_id\":\"b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d\",\"occurred_at\":\"2026-12-01T08:30:00+00:00\"}")]
    [InlineData("{\"event_id\":\"b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d\",\"type\":\"x\"}")]
    public void Rejects_invalid_events_without_throwing(string raw)
    {
        Assert.False(ActivityEvent.TryParse(raw, out var ev, out var error));
        Assert.Null(ev);
        Assert.False(string.IsNullOrEmpty(error));
    }
}

public class ActivityProcessorTests
{
    private sealed class FakeActivityStore : IActivityStore
    {
        public readonly HashSet<Guid> Rows = new();
        public int FailTimes;
        public bool Permanent;
        public int Calls;

        public Task<InsertResult> InsertAsync(string topic, ActivityEvent ev, CancellationToken ct)
        {
            Calls++;
            if (Permanent) throw new PermanentStoreException("value too long");
            if (FailTimes > 0) { FailTimes--; throw new InvalidOperationException("db down"); }
            return Task.FromResult(Rows.Add(ev.EventId) ? InsertResult.Inserted : InsertResult.Duplicate);
        }
    }

    private static string Event(Guid id) =>
        $"{{\"event_id\":\"{id}\",\"type\":\"user.signed_up\",\"occurred_at\":\"2026-12-01T08:30:00+00:00\"}}";

    private readonly FakeActivityStore _store = new();
    private readonly List<TimeSpan> _delays = new();

    private ActivityProcessor Create() => new(_store, TestData.Options(), NullLogger<ActivityProcessor>.Instance,
        (d, _) => { _delays.Add(d); return Task.CompletedTask; });

    [Fact]
    public async Task Valid_event_is_stored()
    {
        var p = Create();
        Assert.Equal(ActivityOutcome.Stored, await p.HandleAsync("auth.events", Event(Guid.NewGuid()), CancellationToken.None));
        Assert.Equal(1, p.Stored);
    }

    [Fact]
    public async Task Redelivered_event_is_a_harmless_duplicate()
    {
        var p = Create();
        var raw = Event(Guid.NewGuid());
        await p.HandleAsync("auth.events", raw, CancellationToken.None);
        Assert.Equal(ActivityOutcome.Duplicate, await p.HandleAsync("auth.events", raw, CancellationToken.None));
        Assert.Single(_store.Rows);
        Assert.Equal(1, p.Duplicates);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("not json")]
    public async Task Unparseable_messages_are_skipped_not_retried(string? raw)
    {
        var p = Create();
        Assert.Equal(ActivityOutcome.Skipped, await p.HandleAsync("auth.events", raw, CancellationToken.None));
        Assert.Equal(0, _store.Calls);
    }

    [Fact]
    public async Task Database_outage_is_retried_with_backoff_until_it_recovers()
    {
        _store.FailTimes = 3;
        var p = Create();
        Assert.Equal(ActivityOutcome.Stored, await p.HandleAsync("auth.events", Event(Guid.NewGuid()), CancellationToken.None));
        Assert.Equal(4, _store.Calls);
        Assert.Equal(3, _delays.Count);
        Assert.True(_delays[1] > _delays[0]);
    }

    [Fact]
    public async Task Event_the_database_can_never_accept_is_skipped()
    {
        _store.Permanent = true;
        var p = Create();
        Assert.Equal(ActivityOutcome.Skipped, await p.HandleAsync("auth.events", Event(Guid.NewGuid()), CancellationToken.None));
        Assert.Equal(1, _store.Calls);
    }

    [Fact]
    public async Task Shutdown_during_retry_propagates_so_the_offset_is_not_committed()
    {
        _store.FailTimes = 100;
        using var cts = new CancellationTokenSource();
        var p = new ActivityProcessor(_store, TestData.Options(), NullLogger<ActivityProcessor>.Instance,
            (_, _) => { cts.Cancel(); throw new OperationCanceledException(cts.Token); });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => p.HandleAsync("auth.events", Event(Guid.NewGuid()), cts.Token));
    }
}

public class KafkaOptionsTests
{
    private static Func<string, string?> Env(Dictionary<string, string> v) => n => v.TryGetValue(n, out var x) ? x : null;

    [Fact]
    public void Kafka_is_off_unless_configured()
    {
        var o = WorkerOptions.FromEnvironment(Env(new() { ["POSTGRES_PASSWORD"] = "x" }));
        Assert.Null(o.KafkaBootstrapServers);
        Assert.Equal("votes_app", o.PostgresUser);
    }

    [Fact]
    public void Kafka_settings_are_read_from_the_environment()
    {
        var o = WorkerOptions.FromEnvironment(Env(new()
        {
            ["POSTGRES_PASSWORD"] = "x", ["KAFKA_BOOTSTRAP_SERVERS"] = " kafka:9092 ", ["KAFKA_TOPICS"] = "a, b",
            ["KAFKA_GROUP_ID"] = "g",
        }));
        Assert.Equal("kafka:9092", o.KafkaBootstrapServers);
        Assert.Equal(new[] { "a", "b" }, o.KafkaTopics);
        Assert.Equal("g", o.KafkaGroupId);
    }

    [Fact]
    public void Consumer_commits_manually_so_nothing_is_acknowledged_before_it_is_stored()
    {
        var o = WorkerOptions.FromEnvironment(Env(new() { ["POSTGRES_PASSWORD"] = "x", ["KAFKA_BOOTSTRAP_SERVERS"] = "k:9092" }));
        var c = ActivityConsumerService.BuildConfig(o);
        Assert.False(c.EnableAutoCommit);
        Assert.Equal("activity-writer", c.GroupId);
    }
}
