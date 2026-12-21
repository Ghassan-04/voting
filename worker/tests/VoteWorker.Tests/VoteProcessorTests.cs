using Microsoft.Extensions.Logging.Abstractions;
using VoteWorker;
using Xunit;

namespace VoteWorker.Tests;

public class VoteProcessorTests
{
    private readonly FakeQueue _queue = new();
    private readonly FakeStore _store = new();
    private readonly List<TimeSpan> _delays = new();

    private VoteProcessor CreateProcessor(Func<TimeSpan, CancellationToken, Task>? delay = null) =>
        new(_queue, _store, TestData.Options(), NullLogger<VoteProcessor>.Instance,
            delay ?? ((t, _) => { _delays.Add(t); return Task.CompletedTask; }));

    /// <summary>
    /// Runs the loop until the queue is empty, then stops it (like a SIGTERM would).
    /// Only the idle-poll delay stops the run; retry backoff delays are just recorded.
    /// </summary>
    private async Task RunUntilIdleAsync()
    {
        using var cts = new CancellationTokenSource();
        var options = TestData.Options();
        var p = new VoteProcessor(_queue, _store, options, NullLogger<VoteProcessor>.Instance,
            (t, ct) =>
            {
                if (t == options.PollInterval) { cts.Cancel(); ct.ThrowIfCancellationRequested(); }
                else _delays.Add(t);
                return Task.CompletedTask;
            });
        try { await p.RunAsync(cts.Token); } catch (OperationCanceledException) { }
    }

    [Fact]
    public async Task Valid_vote_is_stored_and_acknowledged()
    {
        var id = Guid.NewGuid();
        _queue.Pending.Add(TestData.Message(id, optionId: 2));
        await RunUntilIdleAsync();

        Assert.Equal(2, _store.Rows[id].OptionId);
        Assert.Equal(1, _store.Rows[id].PollId);
        Assert.Empty(_queue.Pending);
        Assert.Empty(_queue.Processing);
        Assert.Empty(_queue.Dead);
    }

    [Fact]
    public async Task Same_message_delivered_twice_creates_only_one_vote()
    {
        var raw = TestData.Message(Guid.NewGuid());
        var processor = CreateProcessor();

        await processor.HandleAsync(raw, CancellationToken.None);
        _queue.Processing.Add(raw); // simulate redelivery after a crash before ack
        await processor.HandleAsync(raw, CancellationToken.None);

        Assert.Single(_store.Rows);
        Assert.Equal(1, processor.Stored);
        Assert.Equal(1, processor.Duplicates);
        Assert.Empty(_queue.Processing);
    }

    [Fact]
    public async Task Votes_are_processed_in_fifo_order()
    {
        var first = Guid.NewGuid();
        var second = Guid.NewGuid();
        _queue.Pending.Add(TestData.Message(first));
        _queue.Pending.Add(TestData.Message(second));

        await RunUntilIdleAsync();

        Assert.Equal(new[] { first, second }, _store.Rows.Keys.ToArray());
    }

    [Theory]
    [InlineData("garbage")]
    [InlineData("{\"vote_id\":\"b3f1c8a2-5d0e-4c63-9a57-1e2f3a4b5c6d\",\"option\":\"z\",\"cast_at\":\"2026-11-30T10:00:00+00:00\"}")]
    public async Task Malformed_message_goes_to_dead_letter_and_does_not_block_the_queue(string bad)
    {
        var good = Guid.NewGuid();
        _queue.Pending.Add(bad);
        _queue.Pending.Add(TestData.Message(good));

        await RunUntilIdleAsync();

        Assert.Single(_queue.Dead);
        Assert.Equal(bad, _queue.Dead[0].Raw);
        Assert.Contains(good, _store.Rows.Keys);
        Assert.Empty(_queue.Processing);
    }

    [Fact]
    public async Task Database_outage_is_retried_with_backoff_and_the_vote_is_not_lost()
    {
        var id = Guid.NewGuid();
        _queue.Pending.Add(TestData.Message(id));
        _store.FailNextCalls = 4;

        await RunUntilIdleAsync();

        Assert.Contains(id, _store.Rows.Keys);
        Assert.Empty(_queue.Processing);
        Assert.Empty(_queue.Dead);
        Assert.Equal(5, _store.Calls); // 4 failures + 1 success
        // each retry waited longer than the last until it hit the cap (100,200,400,800 ms)
        Assert.Equal(new[] { 100.0, 200.0, 400.0, 800.0 }, _delays.Take(4).Select(d => d.TotalMilliseconds).ToArray());
    }

    [Fact]
    public async Task Permanent_store_error_dead_letters_the_message()
    {
        var id = Guid.NewGuid();
        _store.PermanentFailures.Add(id);
        _queue.Pending.Add(TestData.Message(id));

        await RunUntilIdleAsync();

        Assert.Single(_queue.Dead);
        Assert.Empty(_store.Rows);
        Assert.Empty(_queue.Processing);
    }

    [Fact]
    public async Task Shutdown_during_outage_keeps_the_message_and_next_start_recovers_it()
    {
        var id = Guid.NewGuid();
        _queue.Pending.Add(TestData.Message(id));
        _store.FailNextCalls = int.MaxValue; // database is down

        using var cts = new CancellationTokenSource();
        var stopping = CreateProcessor((t, ct) => { cts.Cancel(); ct.ThrowIfCancellationRequested(); return Task.CompletedTask; });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => stopping.RunAsync(cts.Token));

        // Worker "exited": the vote must still be safely in the processing list.
        Assert.Single(_queue.Processing);
        Assert.Empty(_store.Rows);

        // Database is back; a new worker process starts.
        _store.FailNextCalls = 0;
        await RunUntilIdleAsync();

        Assert.Contains(id, _store.Rows.Keys);
        Assert.Empty(_queue.Processing);
    }

    [Fact]
    public async Task Startup_recovers_messages_left_in_flight_by_a_crashed_worker()
    {
        var id = Guid.NewGuid();
        _queue.Processing.Add(TestData.Message(id)); // claimed, never acked

        await RunUntilIdleAsync();

        Assert.Contains(id, _store.Rows.Keys);
        Assert.Empty(_queue.Processing);
    }

    [Fact]
    public void Backoff_doubles_and_is_capped()
    {
        var initial = TimeSpan.FromSeconds(1);
        var max = TimeSpan.FromSeconds(30);
        Assert.Equal(1000, VoteProcessor.ComputeBackoff(1, initial, max).TotalMilliseconds);
        Assert.Equal(2000, VoteProcessor.ComputeBackoff(2, initial, max).TotalMilliseconds);
        Assert.Equal(16000, VoteProcessor.ComputeBackoff(5, initial, max).TotalMilliseconds);
        Assert.Equal(30000, VoteProcessor.ComputeBackoff(6, initial, max).TotalMilliseconds);
        Assert.Equal(30000, VoteProcessor.ComputeBackoff(500, initial, max).TotalMilliseconds);
    }
}
