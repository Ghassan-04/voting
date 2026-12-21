using VoteWorker;
using Xunit;

namespace VoteWorker.Tests;

public class WorkerOptionsTests
{
    private static Func<string, string?> Env(Dictionary<string, string> values) =>
        name => values.TryGetValue(name, out var v) ? v : null;

    [Fact]
    public void Missing_database_password_is_an_error()
    {
        Assert.Throws<InvalidOperationException>(() => WorkerOptions.FromEnvironment(Env(new())));
    }

    [Fact]
    public void Defaults_match_the_other_services()
    {
        var o = WorkerOptions.FromEnvironment(Env(new() { ["POSTGRES_PASSWORD"] = "x" }));
        Assert.Equal("localhost", o.RedisHost);
        Assert.Equal(6379, o.RedisPort);
        Assert.Equal("votes", o.QueueName);
        Assert.Equal("votes:processing", o.ProcessingQueueName);
        Assert.Equal("votes:dead", o.DeadLetterQueueName);
        Assert.Equal(5432, o.PostgresPort);
        Assert.Equal("votes", o.PostgresDb);
    }

    [Fact]
    public void Environment_values_override_defaults()
    {
        var o = WorkerOptions.FromEnvironment(Env(new()
        {
            ["POSTGRES_PASSWORD"] = "x",
            ["REDIS_HOST"] = "redis.internal",
            ["REDIS_QUEUE_NAME"] = "q",
            ["POSTGRES_PORT"] = "6543",
            ["POSTGRES_SSL"] = "TRUE",
            ["LOG_LEVEL"] = "debug",
        }));
        Assert.Equal("redis.internal", o.RedisHost);
        Assert.Equal("q:processing", o.ProcessingQueueName);
        Assert.Equal(6543, o.PostgresPort);
        Assert.True(o.PostgresSsl);
        Assert.Equal(Microsoft.Extensions.Logging.LogLevel.Debug, o.LogLevel);
    }

    [Fact]
    public void Non_numeric_port_is_an_error()
    {
        Assert.Throws<InvalidOperationException>(() =>
            WorkerOptions.FromEnvironment(Env(new() { ["POSTGRES_PASSWORD"] = "x", ["REDIS_PORT"] = "abc" })));
    }
}
