using Microsoft.Extensions.Logging;

namespace VoteWorker;

/// <summary>
/// Liveness signal for the container HEALTHCHECK (the worker has no web port).
/// The processor calls <see cref="Beat"/> every time it successfully talks to Redis,
/// including when the queue is empty. If Redis or Postgres hangs or the loop stops,
/// the file's modified time goes stale and the HEALTHCHECK turns unhealthy.
/// </summary>
public sealed class HeartbeatFile
{
    private static readonly long MinIntervalMs = 1000; // touch the file at most once per second
    private readonly string _path;
    private readonly ILogger<HeartbeatFile> _log;
    private long _lastBeatMs = -10_000;
    private bool _warned;

    public HeartbeatFile(string path, ILogger<HeartbeatFile> log)
    {
        _path = path;
        _log = log;
    }

    /// <summary>Same default as <see cref="WorkerOptions.HealthFile"/>, without needing the full config.</summary>
    public static string ResolvePath() =>
        string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("WORKER_HEALTH_FILE"))
            ? Path.Combine(Path.GetTempPath(), "worker-healthy")
            : Environment.GetEnvironmentVariable("WORKER_HEALTH_FILE")!;

    /// <summary>Used by the container HEALTHCHECK: true if the file exists and was touched recently.</summary>
    public static bool IsFresh(string path, TimeSpan maxAge)
    {
        try
        {
            var info = new FileInfo(path);
            return info.Exists && DateTime.UtcNow - info.LastWriteTimeUtc < maxAge;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return false;
        }
    }

    public void Beat()
    {
        var now = Environment.TickCount64;
        if (now - Interlocked.Read(ref _lastBeatMs) < MinIntervalMs) return;
        Interlocked.Exchange(ref _lastBeatMs, now);

        try
        {
            using (File.Open(_path, FileMode.Create, FileAccess.Write, FileShare.ReadWrite)) { }
            File.SetLastWriteTimeUtc(_path, DateTime.UtcNow);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            if (_warned) return; // don't spam the log
            _warned = true;
            _log.LogWarning(ex, "Cannot write health file {Path}", _path);
        }
    }
}
