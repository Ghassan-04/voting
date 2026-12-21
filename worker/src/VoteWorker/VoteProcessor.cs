using Microsoft.Extensions.Logging;

namespace VoteWorker;

/// <summary>
/// Core logic: claim a message, store it, acknowledge it. Contains all retry / dead-letter rules.
///
/// Guarantees (at-least-once delivery + idempotent insert = no lost and no duplicate votes):
///  * A message stays in the Redis "processing" list until its vote is in PostgreSQL.
///  * Redis or PostgreSQL being down => retry forever with exponential backoff (nothing is dropped).
///  * Shutdown mid-message => message stays in "processing" and is handled on the next start.
///  * Re-processing the same message => ON CONFLICT DO NOTHING in the store, so no duplicate row.
///  * Malformed / constraint-violating messages go to the dead-letter list instead of blocking the queue.
/// </summary>
public sealed class VoteProcessor
{
    private readonly IVoteQueue _queue;
    private readonly IVoteStore _store;
    private readonly WorkerOptions _options;
    private readonly ILogger<VoteProcessor> _log;
    private readonly Func<TimeSpan, CancellationToken, Task> _delay;
    private readonly Action? _heartbeat;

    public long Stored { get; private set; }
    public long Duplicates { get; private set; }
    public long DeadLettered { get; private set; }

    public VoteProcessor(
        IVoteQueue queue,
        IVoteStore store,
        WorkerOptions options,
        ILogger<VoteProcessor> log,
        Func<TimeSpan, CancellationToken, Task>? delay = null,
        Action? onHeartbeat = null)
    {
        _queue = queue;
        _store = store;
        _options = options;
        _log = log;
        _delay = delay ?? Task.Delay; // tests inject a fake delay
        _heartbeat = onHeartbeat;     // health signal; stays silent while Redis/Postgres calls are stuck retrying
    }

    public async Task RunAsync(CancellationToken ct)
    {
        await RecoverInFlightAsync(ct);

        while (!ct.IsCancellationRequested)
        {
            var raw = await RetryAsync(t => _queue.ClaimNextAsync(t), "claim next vote", ct);
            _heartbeat?.Invoke(); // Redis answered: the worker is alive, even if the queue is empty
            if (raw is null)
            {
                await _delay(_options.PollInterval, ct); // queue empty
                continue;
            }
            await HandleAsync(raw, ct);
        }
    }

    /// <summary>Handles messages left in the processing list by a previous run that did not finish.</summary>
    public async Task RecoverInFlightAsync(CancellationToken ct)
    {
        var leftovers = await RetryAsync(t => _queue.GetInFlightAsync(t), "read in-flight votes", ct);
        if (leftovers.Count == 0) return;

        _log.LogWarning("Recovering {Count} in-flight vote(s) from a previous run", leftovers.Count);
        foreach (var raw in leftovers)
            await HandleAsync(raw, ct);
    }

    public async Task HandleAsync(string raw, CancellationToken ct)
    {
        if (!VoteMessage.TryParse(raw, out var vote, out var error))
        {
            await DeadLetterAsync(raw, error, ct);
            return;
        }

        InsertResult result;
        try
        {
            result = await RetryAsync(t => _store.InsertAsync(vote!, t), $"insert vote {vote!.VoteId}", ct);
        }
        catch (PermanentStoreException ex)
        {
            await DeadLetterAsync(raw, ex.Message, ct);
            return;
        }

        // Only now is it safe to forget the message. If this fails we retry; a crash here just
        // means the message is re-processed later and recognised as a duplicate.
        await RetryAsync(t => _queue.AckAsync(raw, t), $"ack vote {vote.VoteId}", ct);

        if (result == InsertResult.Inserted)
        {
            Stored++;
            _log.LogInformation("Vote stored {VoteId} poll {PollId} option {OptionId}", vote.VoteId, vote.PollId, vote.OptionId);
        }
        else
        {
            Duplicates++;
            _log.LogWarning("Duplicate vote ignored {VoteId}", vote.VoteId);
        }
    }

    private async Task DeadLetterAsync(string raw, string reason, CancellationToken ct)
    {
        _log.LogError("Unprocessable message moved to dead-letter list. Reason: {Reason}. Payload: {Payload}", reason, raw);
        await RetryAsync(t => _queue.DeadLetterAsync(raw, reason, t), "dead-letter message", ct);
        DeadLettered++;
    }

    public static TimeSpan ComputeBackoff(int attempt, TimeSpan initial, TimeSpan max)
    {
        var ms = initial.TotalMilliseconds * Math.Pow(2, Math.Min(Math.Max(attempt - 1, 0), 20));
        return TimeSpan.FromMilliseconds(Math.Min(ms, max.TotalMilliseconds));
    }

    private async Task RetryAsync(Func<CancellationToken, Task> operation, string what, CancellationToken ct) =>
        await RetryAsync<bool>(async t => { await operation(t); return true; }, what, ct);

    /// <summary>Retries any failure except shutdown and permanent errors, forever, with backoff.</summary>
    private async Task<T> RetryAsync<T>(Func<CancellationToken, Task<T>> operation, string what, CancellationToken ct)
    {
        for (var attempt = 1; ; attempt++)
        {
            try
            {
                return await operation(ct);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw; // shutting down: leave the message in the processing list
            }
            catch (PermanentStoreException)
            {
                throw; // caller decides (dead-letter)
            }
            catch (Exception ex)
            {
                var wait = ComputeBackoff(attempt, _options.RetryInitialDelay, _options.RetryMaxDelay);
                _log.LogWarning(ex, "Operation '{Operation}' failed (attempt {Attempt}); retrying in {DelayMs} ms",
                    what, attempt, (int)wait.TotalMilliseconds);
                await _delay(wait, ct);
            }
        }
    }
}
