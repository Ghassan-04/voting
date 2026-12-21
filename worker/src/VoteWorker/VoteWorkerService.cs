using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace VoteWorker;

/// <summary>Hosts the processor; the host's stopping token drives graceful shutdown.</summary>
public sealed class VoteWorkerService : BackgroundService
{
    private readonly VoteProcessor _processor;
    private readonly ILogger<VoteWorkerService> _log;

    public VoteWorkerService(VoteProcessor processor, ILogger<VoteWorkerService> log)
    {
        _processor = processor;
        _log = log;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _log.LogInformation("Vote worker started");
        try
        {
            await _processor.RunAsync(stoppingToken);
        }
        catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
        {
            // normal shutdown
        }
        _log.LogInformation(
            "Vote worker stopped. stored={Stored} duplicates={Duplicates} deadLettered={DeadLettered}",
            _processor.Stored, _processor.Duplicates, _processor.DeadLettered);
    }
}
