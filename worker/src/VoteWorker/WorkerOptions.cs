using Microsoft.Extensions.Logging;

namespace VoteWorker;

/// <summary>All settings come from environment variables. See docs/configuration.md.</summary>
public sealed class WorkerOptions
{
    public string RedisHost { get; init; } = "localhost";
    public int RedisPort { get; init; } = 6379;
    public string? RedisPassword { get; init; }
    public int RedisDb { get; init; }
    public string QueueName { get; init; } = "votes";
    public string ProcessingQueueName => $"{QueueName}:processing";
    public string DeadLetterQueueName => $"{QueueName}:dead";

    public string PostgresHost { get; init; } = "localhost";
    public int PostgresPort { get; init; } = 5432;
    public string PostgresDb { get; init; } = "votes";
    // The RESTRICTED runtime role. The privileged owner/migration role (votes_owner) is never used by the worker.
    public string PostgresUser { get; init; } = "votes_app";
    public string PostgresPassword { get; init; } = "";
    public int PostgresPoolMax { get; init; } = 5;
    public bool PostgresSsl { get; init; }

    // Kafka is optional: when KAFKA_BOOTSTRAP_SERVERS is empty the activity consumer is not started
    // and the Redis -> PostgreSQL vote pipeline runs exactly as before.
    public string? KafkaBootstrapServers { get; init; }
    public string KafkaGroupId { get; init; } = "activity-writer";
    public IReadOnlyList<string> KafkaTopics { get; init; } = new[] { "auth.events", "vote.events", "admin.audit" };
    public string KafkaSecurityProtocol { get; init; } = "PLAINTEXT";
    public string? KafkaSaslMechanism { get; init; }
    public string? KafkaSaslUsername { get; init; }
    public string? KafkaSaslPassword { get; init; }
    // Path to the CA certificate (PEM) used to verify the broker when KafkaSecurityProtocol is SSL or SASL_SSL.
    public string? KafkaSslCaLocation { get; init; }

    /// <summary>How long to sleep when the queue is empty.</summary>
    public TimeSpan PollInterval { get; init; } = TimeSpan.FromMilliseconds(250);
    public TimeSpan RetryInitialDelay { get; init; } = TimeSpan.FromSeconds(1);
    public TimeSpan RetryMaxDelay { get; init; } = TimeSpan.FromSeconds(30);

    public LogLevel LogLevel { get; init; } = LogLevel.Information;

    /// <summary>File touched on every successful loop; the container HEALTHCHECK reads its age.</summary>
    public string HealthFile { get; init; } = Path.Combine(Path.GetTempPath(), "worker-healthy");

    public static WorkerOptions FromEnvironment() =>
        FromEnvironment(name => Environment.GetEnvironmentVariable(name));

    public static WorkerOptions FromEnvironment(Func<string, string?> get)
    {
        string Str(string name, string fallback) =>
            string.IsNullOrWhiteSpace(get(name)) ? fallback : get(name)!;

        int Int(string name, int fallback)
        {
            var raw = get(name);
            if (string.IsNullOrWhiteSpace(raw)) return fallback;
            if (!int.TryParse(raw, out var value))
                throw new InvalidOperationException($"Environment variable {name} must be an integer, got '{raw}'");
            return value;
        }

        // Secrets: read from the file named by <NAME>_FILE (Docker secrets), else from <NAME>.
        string? Secret(string name)
        {
            var path = get(name + "_FILE");
            if (string.IsNullOrWhiteSpace(path)) return get(name);
            try { return File.ReadAllText(path).Trim(); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                throw new InvalidOperationException($"Cannot read {name}_FILE '{path}': {ex.Message}");
            }
        }

        var password = Secret("POSTGRES_PASSWORD");
        var redisPassword = Secret("REDIS_PASSWORD");
        if (string.IsNullOrEmpty(password))
            throw new InvalidOperationException("POSTGRES_PASSWORD is required");

        return new WorkerOptions
        {
            RedisHost = Str("REDIS_HOST", "localhost"),
            RedisPort = Int("REDIS_PORT", 6379),
            RedisPassword = string.IsNullOrEmpty(redisPassword) ? null : redisPassword,
            RedisDb = Int("REDIS_DB", 0),
            QueueName = Str("REDIS_QUEUE_NAME", "votes"),
            PostgresHost = Str("POSTGRES_HOST", "localhost"),
            PostgresPort = Int("POSTGRES_PORT", 5432),
            PostgresDb = Str("POSTGRES_DB", "votes"),
            PostgresUser = Str("POSTGRES_USER", "votes_app"),
            PostgresPassword = password,
            PostgresPoolMax = Int("POSTGRES_POOL_MAX", 5),
            PostgresSsl = string.Equals(get("POSTGRES_SSL"), "true", StringComparison.OrdinalIgnoreCase),
            KafkaBootstrapServers = string.IsNullOrWhiteSpace(get("KAFKA_BOOTSTRAP_SERVERS")) ? null : get("KAFKA_BOOTSTRAP_SERVERS")!.Trim(),
            KafkaGroupId = Str("KAFKA_GROUP_ID", "activity-writer"),
            KafkaTopics = Str("KAFKA_TOPICS", "auth.events,vote.events,admin.audit")
                .Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
            KafkaSecurityProtocol = Str("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
            KafkaSaslMechanism = string.IsNullOrWhiteSpace(get("KAFKA_SASL_MECHANISM")) ? null : get("KAFKA_SASL_MECHANISM"),
            KafkaSaslUsername = string.IsNullOrWhiteSpace(get("KAFKA_SASL_USERNAME")) ? null : get("KAFKA_SASL_USERNAME"),
            KafkaSaslPassword = Secret("KAFKA_SASL_PASSWORD"),
            KafkaSslCaLocation = string.IsNullOrWhiteSpace(get("KAFKA_SSL_CA_LOCATION")) ? null : get("KAFKA_SSL_CA_LOCATION")!.Trim(),
            PollInterval = TimeSpan.FromMilliseconds(Int("WORKER_POLL_INTERVAL_MS", 250)),
            RetryInitialDelay = TimeSpan.FromMilliseconds(Int("WORKER_RETRY_INITIAL_DELAY_MS", 1000)),
            RetryMaxDelay = TimeSpan.FromMilliseconds(Int("WORKER_RETRY_MAX_DELAY_MS", 30000)),
            LogLevel = ParseLogLevel(get("LOG_LEVEL")),
            HealthFile = Str("WORKER_HEALTH_FILE", Path.Combine(Path.GetTempPath(), "worker-healthy")),
        };
    }

    public static LogLevel ParseLogLevel(string? raw) => raw?.Trim().ToLowerInvariant() switch
    {
        "trace" => LogLevel.Trace,
        "debug" => LogLevel.Debug,
        "warn" or "warning" => LogLevel.Warning,
        "error" => LogLevel.Error,
        "critical" => LogLevel.Critical,
        _ => LogLevel.Information,
    };
}
