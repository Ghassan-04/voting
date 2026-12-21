using VoteWorker;

namespace VoteWorker.Tests;

/// <summary>In-memory stand-in for the Redis reliable queue.</summary>
public sealed class FakeQueue : IVoteQueue
{
    public List<string> Pending { get; } = new();     // next to claim = index 0
    public List<string> Processing { get; } = new();
    public List<(string Raw, string Reason)> Dead { get; } = new();

    public Task<string?> ClaimNextAsync(CancellationToken ct)
    {
        if (Pending.Count == 0) return Task.FromResult<string?>(null);
        var raw = Pending[0];
        Pending.RemoveAt(0);
        Processing.Add(raw);
        return Task.FromResult<string?>(raw);
    }

    public Task<IReadOnlyList<string>> GetInFlightAsync(CancellationToken ct) =>
        Task.FromResult<IReadOnlyList<string>>(Processing.ToList());

    public Task AckAsync(string raw, CancellationToken ct)
    {
        Processing.Remove(raw);
        return Task.CompletedTask;
    }

    public Task DeadLetterAsync(string raw, string reason, CancellationToken ct)
    {
        Dead.Add((raw, reason));
        Processing.Remove(raw);
        return Task.CompletedTask;
    }
}

/// <summary>In-memory stand-in for PostgreSQL with the same ON CONFLICT behaviour.</summary>
public sealed class FakeStore : IVoteStore
{
    public Dictionary<Guid, VoteMessage> Rows { get; } = new();
    public int FailNextCalls { get; set; }              // simulate DB outage
    public HashSet<Guid> PermanentFailures { get; } = new();
    public int Calls { get; private set; }

    public Task<InsertResult> InsertAsync(VoteMessage vote, CancellationToken ct)
    {
        Calls++;
        if (FailNextCalls > 0)
        {
            FailNextCalls--;
            throw new InvalidOperationException("simulated database outage");
        }
        if (PermanentFailures.Contains(vote.VoteId))
            throw new PermanentStoreException("simulated constraint violation");

        if (Rows.ContainsKey(vote.VoteId)) return Task.FromResult(InsertResult.Duplicate);
        Rows[vote.VoteId] = vote;
        return Task.FromResult(InsertResult.Inserted);
    }
}

public static class TestData
{
    public static string Message(Guid? id = null, long optionId = 1, long pollId = 1) =>
        $"{{\"vote_id\":\"{id ?? Guid.NewGuid()}\",\"poll_id\":{pollId},\"option_id\":{optionId},\"cast_at\":\"2026-11-30T10:00:00.123456+00:00\"}}";

    public static WorkerOptions Options() => new()
    {
        PostgresPassword = "test",
        PollInterval = TimeSpan.FromMilliseconds(5000), // distinct from backoff delays (tests rely on it)
        RetryInitialDelay = TimeSpan.FromMilliseconds(100),
        RetryMaxDelay = TimeSpan.FromMilliseconds(800),
    };
}
