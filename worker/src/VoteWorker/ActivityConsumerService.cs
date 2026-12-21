using Confluent.Kafka;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace VoteWorker;

/// <summary>
/// Reads activity events from Kafka and stores them via <see cref="ActivityProcessor"/>.
/// Delivery is at-least-once: the offset is committed only AFTER the row is stored (or the message is
/// deliberately skipped), so a crash re-reads the message and the UNIQUE event_id absorbs the repeat.
/// </summary>
public sealed class ActivityConsumerService : BackgroundService
{
    private readonly WorkerOptions _options;
    private readonly ActivityProcessor _processor;
    private readonly ILogger<ActivityConsumerService> _log;

    public ActivityConsumerService(WorkerOptions options, ActivityProcessor processor, ILogger<ActivityConsumerService> log)
    {
        _options = options;
        _processor = processor;
        _log = log;
    }

    // Consume() blocks, so it gets its own thread instead of tying up the host's startup path.
    protected override Task ExecuteAsync(CancellationToken stoppingToken) =>
        Task.Factory.StartNew(() => ConsumeLoop(stoppingToken), stoppingToken,
            TaskCreationOptions.LongRunning, TaskScheduler.Default);

    public static ConsumerConfig BuildConfig(WorkerOptions o)
    {
        var config = new ConsumerConfig
        {
            BootstrapServers = o.KafkaBootstrapServers,
            GroupId = o.KafkaGroupId,
            ClientId = "vote-worker-activity",
            EnableAutoCommit = false,                 // we commit ourselves, after the database write
            AutoOffsetReset = AutoOffsetReset.Earliest,
            SecurityProtocol = o.KafkaSecurityProtocol.ToUpperInvariant() switch
            {
                "SSL" => SecurityProtocol.Ssl,
                "SASL_PLAINTEXT" => SecurityProtocol.SaslPlaintext,
                "SASL_SSL" => SecurityProtocol.SaslSsl,
                _ => SecurityProtocol.Plaintext,
            },
        };
        if (!string.IsNullOrWhiteSpace(o.KafkaSslCaLocation))
            config.SslCaLocation = o.KafkaSslCaLocation;   // trust the step-ca root when talking to the broker over TLS
        if (!string.IsNullOrWhiteSpace(o.KafkaSaslMechanism))
        {
            config.SaslMechanism = o.KafkaSaslMechanism.ToUpperInvariant() switch
            {
                "SCRAM-SHA-256" => SaslMechanism.ScramSha256,
                "SCRAM-SHA-512" => SaslMechanism.ScramSha512,
                _ => SaslMechanism.Plain,
            };
            config.SaslUsername = o.KafkaSaslUsername;
            config.SaslPassword = o.KafkaSaslPassword;
        }
        return config;
    }

    private void ConsumeLoop(CancellationToken ct)
    {
        using var consumer = new ConsumerBuilder<string, string>(BuildConfig(_options))
            .SetErrorHandler((_, e) => _log.LogWarning("Kafka: {Reason} (fatal: {Fatal})", e.Reason, e.IsFatal))
            .Build();
        consumer.Subscribe(_options.KafkaTopics);
        _log.LogInformation("Activity consumer started: topics {Topics}, group {Group}",
            string.Join(",", _options.KafkaTopics), _options.KafkaGroupId);

        try
        {
            while (!ct.IsCancellationRequested)
            {
                try
                {
                    var result = consumer.Consume(TimeSpan.FromSeconds(1));
                    if (result is null || result.IsPartitionEOF) continue;

                    _processor.HandleAsync(result.Topic, result.Message?.Value, ct).GetAwaiter().GetResult();
                    consumer.Commit(result);
                }
                catch (ConsumeException ex)
                {
                    // e.g. topic does not exist yet, broker briefly unreachable: librdkafka keeps retrying.
                    _log.LogWarning("Kafka consume error: {Reason}", ex.Error.Reason);
                    Thread.Sleep(TimeSpan.FromSeconds(2));
                }
            }
        }
        catch (OperationCanceledException)
        {
            // normal shutdown
        }
        finally
        {
            try { consumer.Close(); } catch (Exception ex) { _log.LogDebug(ex, "Kafka consumer close failed"); }
            _log.LogInformation("Activity consumer stopped");
        }
    }
}
