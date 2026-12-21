namespace VoteWorker;

public enum InsertResult
{
    Inserted,
    /// <summary>A row with the same vote_id already existed (message was processed before).</summary>
    Duplicate,
}

/// <summary>Thrown by a store when retrying can never succeed (e.g. data violates a constraint).</summary>
public sealed class PermanentStoreException : Exception
{
    public PermanentStoreException(string message, Exception? inner = null) : base(message, inner) { }
}

/// <summary>
/// Reliable-queue pattern: a message is MOVED from the main list to a "processing" list when claimed,
/// and only removed from there after it is safely stored. If the worker dies in between,
/// the message is still in the processing list and is picked up again on the next start.
/// </summary>
public interface IVoteQueue
{
    /// <summary>Atomically moves the oldest pending message to the processing list. Null if empty.</summary>
    Task<string?> ClaimNextAsync(CancellationToken ct);

    /// <summary>Messages claimed earlier but never acknowledged (e.g. after a crash).</summary>
    Task<IReadOnlyList<string>> GetInFlightAsync(CancellationToken ct);

    /// <summary>Removes a fully processed message from the processing list.</summary>
    Task AckAsync(string raw, CancellationToken ct);

    /// <summary>Moves an unprocessable message to the dead-letter list for manual inspection.</summary>
    Task DeadLetterAsync(string raw, string reason, CancellationToken ct);
}

public interface IVoteStore
{
    /// <summary>Idempotent insert keyed on vote_id.</summary>
    Task<InsertResult> InsertAsync(VoteMessage vote, CancellationToken ct);
}
