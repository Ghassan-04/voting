using Microsoft.Extensions.Logging;

namespace VoteWorker;

public interface IActivityStore
{
    /// <summary>Inserts the event; a repeated event_id (Kafka redelivery) returns Duplicate.</summary>
    Task<InsertResult> InsertAsync(string topic, ActivityEvent ev, CancellationToken ct);
}

public enum ActivityOutcome { Stored, Duplicate, Skipped }

/// <summary>
/// Turns one Kafka message into one activity_log row. Safe to call again for the same message
/// (at-least-once delivery): the UNIQUE event_id turns repeats into harmless duplicates.
/// A message the database can never accept is skipped (logged with its payload) so it cannot block the topic.
/// Transient database problems are retried with backoff until they succeed or the worker shuts down.
/// </summary>
public sealed class ActivityProcessor
{
    private readonly IActivityStore _store;
    private readonly WorkerOptions _options;
    private readonly ILogger<ActivityProcessor> _log;
    private readonly Func<TimeSpan, CancellationToken, Task> _delay;

    public int Stored { get; private set; }
    public int Duplicates { get; private set; }
    public int Skipped { get; private set; }

    public ActivityProcessor(IActivityStore store, WorkerOptions options, ILogger<ActivityProcessor> log,
        Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        _store = store;
        _options = options;
        _log = log;
        _delay = delay ?? ((d, t) => Task.Delay(d, t));
    }

    public async Task<ActivityOutcome> HandleAsync(string topic, string? raw, CancellationToken ct)
    {
        if (string.IsNullOrWhiteSpace(raw))
        {
            Skipped++;
            _log.LogError("Skipping empty activity event from {Topic}", topic);
            return ActivityOutcome.Skipped;
        }

        if (!ActivityEvent.TryParse(raw, out var ev, out var error))
        {
            Skipped++;
            _log.LogError("Skipping unparseable activity event from {Topic}. Reason: {Reason}. Payload: {Payload}",
                topic, error, raw);
            return ActivityOutcome.Skipped;
        }

        for (var attempt = 1; ; attempt++)
        {
            try
            {
                var result = await _store.InsertAsync(topic, ev!, ct);
                if (result == InsertResult.Inserted) { Stored++; return ActivityOutcome.Stored; }
                Duplicates++;
                return ActivityOutcome.Duplicate;
            }
            catch (PermanentStoreException ex)
            {
                Skipped++;
                _log.LogError("Skipping activity event {EventId} the database rejected: {Reason}. Payload: {Payload}",
                    ev!.EventId, ex.Message, raw);
                return ActivityOutcome.Skipped;
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw; // shutting down: the offset is not committed, so Kafka redelivers the message
            }
            catch (Exception ex)
            {
                var wait = VoteProcessor.ComputeBackoff(attempt, _options.RetryInitialDelay, _options.RetryMaxDelay);
                _log.LogWarning(ex, "Storing activity event {EventId} failed (attempt {Attempt}); retrying in {Delay} ms",
                    ev!.EventId, attempt, (int)wait.TotalMilliseconds);
                await _delay(wait, ct);
            }
        }
    }
}
