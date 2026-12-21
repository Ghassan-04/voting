using System.Text.Json;
using StackExchange.Redis;

namespace VoteWorker;

/// <summary>
/// Redis implementation of the reliable queue. Requires Redis 6.2+ (LMOVE).
/// The vote service LPUSHes to the main list; we take from the right end (FIFO).
/// </summary>
public sealed class RedisVoteQueue : IVoteQueue
{
    private readonly IConnectionMultiplexer _redis;
    private readonly RedisKey _queue;
    private readonly RedisKey _processing;
    private readonly RedisKey _dead;

    public RedisVoteQueue(IConnectionMultiplexer redis, WorkerOptions options)
    {
        _redis = redis;
        _queue = options.QueueName;
        _processing = options.ProcessingQueueName;
        _dead = options.DeadLetterQueueName;
    }

    private IDatabase Db => _redis.GetDatabase();

    public async Task<string?> ClaimNextAsync(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        RedisValue value = await Db.ListMoveAsync(_queue, _processing, ListSide.Right, ListSide.Left);
        return value.IsNull ? null : (string?)value;
    }

    public async Task<IReadOnlyList<string>> GetInFlightAsync(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        RedisValue[] values = await Db.ListRangeAsync(_processing, 0, -1);
        return values.Select(v => (string)v!).ToList();
    }

    public async Task AckAsync(string raw, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        await Db.ListRemoveAsync(_processing, raw, 1);
    }

    public async Task DeadLetterAsync(string raw, string reason, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var envelope = JsonSerializer.Serialize(new
        {
            reason,
            failed_at = DateTimeOffset.UtcNow,
            payload = raw,
        });
        // Push first, remove second: a crash between the two duplicates, never loses.
        await Db.ListLeftPushAsync(_dead, envelope);
        await Db.ListRemoveAsync(_processing, raw, 1);
    }
}
