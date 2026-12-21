using Microsoft.Extensions.Logging.Abstractions;
using StackExchange.Redis;
using VoteWorker;
using Xunit;

namespace VoteWorker.Tests;

/// <summary>
/// Run against REAL Redis + PostgreSQL. Only active when INTEGRATION_TESTS=1
/// (plus the normal REDIS_* / POSTGRES_* variables, and db/migrate.py applied).
/// Also needs INTEGRATION_POLL_ID and INTEGRATION_OPTION_ID: an existing poll and one of its options.. Otherwise they pass immediately.
/// </summary>
public class IntegrationTests
{
    private static bool Enabled => Environment.GetEnvironmentVariable("INTEGRATION_TESTS") == "1";
    private static long PollId => long.Parse(Environment.GetEnvironmentVariable("INTEGRATION_POLL_ID") ?? "1");
    private static long OptionId => long.Parse(Environment.GetEnvironmentVariable("INTEGRATION_OPTION_ID") ?? "1");

    [Fact]
    public async Task Postgres_store_inserts_once_and_ignores_duplicates()
    {
        if (!Enabled) return;
        var options = WorkerOptions.FromEnvironment();
        await using var ds = PostgresVoteStore.CreateDataSource(options);
        var store = new PostgresVoteStore(ds);
        var vote = new VoteMessage { VoteId = Guid.NewGuid(), PollId = PollId, OptionId = OptionId, CastAt = DateTimeOffset.UtcNow };

        try
        {
            Assert.Equal(InsertResult.Inserted, await store.InsertAsync(vote, CancellationToken.None));
            Assert.Equal(InsertResult.Duplicate, await store.InsertAsync(vote, CancellationToken.None));
        }
        finally
        {
            await using var cmd = ds.CreateCommand("DELETE FROM votes WHERE vote_id = @id");
            cmd.Parameters.AddWithValue("id", vote.VoteId);
            await cmd.ExecuteNonQueryAsync();
        }
    }

    [Fact]
    public async Task Postgres_store_rejects_option_of_another_poll_as_permanent_error()
    {
        if (!Enabled) return;
        var options = WorkerOptions.FromEnvironment();
        await using var ds = PostgresVoteStore.CreateDataSource(options);
        var store = new PostgresVoteStore(ds);
        var bad = new VoteMessage { VoteId = Guid.NewGuid(), PollId = PollId, OptionId = long.MaxValue, CastAt = DateTimeOffset.UtcNow };

        await Assert.ThrowsAsync<PermanentStoreException>(() => store.InsertAsync(bad, CancellationToken.None));
    }

    [Fact]
    public async Task End_to_end_redis_to_postgres_with_reliable_queue()
    {
        if (!Enabled) return;
        var baseOptions = WorkerOptions.FromEnvironment();
        var options = new WorkerOptions
        {
            RedisHost = baseOptions.RedisHost, RedisPort = baseOptions.RedisPort,
            RedisPassword = baseOptions.RedisPassword, RedisDb = baseOptions.RedisDb,
            QueueName = $"test-votes-{Guid.NewGuid()}",
            PostgresHost = baseOptions.PostgresHost, PostgresPort = baseOptions.PostgresPort,
            PostgresDb = baseOptions.PostgresDb, PostgresUser = baseOptions.PostgresUser,
            PostgresPassword = baseOptions.PostgresPassword,
            PollInterval = TimeSpan.FromMilliseconds(20),
        };

        var config = ConfigurationOptions.Parse($"{options.RedisHost}:{options.RedisPort}");
        config.Password = options.RedisPassword;
        config.DefaultDatabase = options.RedisDb;
        await using var redis = await ConnectionMultiplexer.ConnectAsync(config);
        await using var ds = PostgresVoteStore.CreateDataSource(options);
        var db = redis.GetDatabase();

        var id = Guid.NewGuid();
        var raw = TestData.Message(id, OptionId, PollId);
        await db.ListLeftPushAsync(options.QueueName, raw);
        await db.ListLeftPushAsync(options.QueueName, "garbage");

        using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var processor = new VoteProcessor(new RedisVoteQueue(redis, options), new PostgresVoteStore(ds),
            options, NullLogger<VoteProcessor>.Instance);
        var run = processor.RunAsync(cts.Token);

        try
        {
            while (!cts.IsCancellationRequested && (processor.Stored < 1 || processor.DeadLettered < 1))
                await Task.Delay(50);
            cts.Cancel();
            try { await run; } catch (OperationCanceledException) { }

            Assert.Equal(1, processor.Stored);
            Assert.Equal(1, processor.DeadLettered);
            Assert.Equal(0, await db.ListLengthAsync(options.QueueName));
            Assert.Equal(0, await db.ListLengthAsync(options.ProcessingQueueName));
            Assert.Equal(1, await db.ListLengthAsync(options.DeadLetterQueueName));
        }
        finally
        {
            await db.KeyDeleteAsync(new RedisKey[] { options.QueueName, options.ProcessingQueueName, options.DeadLetterQueueName });
            await using var cmd = ds.CreateCommand("DELETE FROM votes WHERE vote_id = @id");
            cmd.Parameters.AddWithValue("id", id);
            await cmd.ExecuteNonQueryAsync();
        }
    }
}
