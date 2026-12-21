using Npgsql;
using NpgsqlTypes;

namespace VoteWorker;

public sealed class PostgresActivityStore : IActivityStore
{
    // event_id is UNIQUE (db/migrations/0003_activity_log.sql): redelivery inserts 0 rows.
    private const string InsertSql = @"
        INSERT INTO activity_log (event_id, topic, event_type, actor_user_id, subject_type, subject_id, ip, data, occurred_at)
        VALUES (@event_id, @topic, @event_type, @actor_user_id, @subject_type, @subject_id, @ip, @data, @occurred_at)
        ON CONFLICT (event_id) DO NOTHING";

    private readonly NpgsqlDataSource _dataSource;

    public PostgresActivityStore(NpgsqlDataSource dataSource) => _dataSource = dataSource;

    public async Task<InsertResult> InsertAsync(string topic, ActivityEvent ev, CancellationToken ct)
    {
        try
        {
            await using var cmd = _dataSource.CreateCommand(InsertSql);
            cmd.Parameters.AddWithValue("event_id", ev.EventId);
            cmd.Parameters.AddWithValue("topic", topic);
            cmd.Parameters.AddWithValue("event_type", ev.Type!);
            cmd.Parameters.Add(new NpgsqlParameter("actor_user_id", NpgsqlDbType.Bigint) { Value = (object?)ev.ActorUserId ?? DBNull.Value });
            cmd.Parameters.Add(new NpgsqlParameter("subject_type", NpgsqlDbType.Varchar) { Value = (object?)ev.SubjectType ?? DBNull.Value });
            cmd.Parameters.Add(new NpgsqlParameter("subject_id", NpgsqlDbType.Varchar) { Value = (object?)ev.SubjectId ?? DBNull.Value });
            cmd.Parameters.Add(new NpgsqlParameter("ip", NpgsqlDbType.Varchar) { Value = (object?)ev.Ip ?? DBNull.Value });
            cmd.Parameters.Add(new NpgsqlParameter("data", NpgsqlDbType.Jsonb) { Value = ev.DataJson });
            cmd.Parameters.AddWithValue("occurred_at", ev.OccurredAt.UtcDateTime);

            var rows = await cmd.ExecuteNonQueryAsync(ct);
            return rows == 1 ? InsertResult.Inserted : InsertResult.Duplicate;
        }
        catch (PostgresException ex) when (ex.SqlState is not null &&
                                           (ex.SqlState.StartsWith("22") || ex.SqlState.StartsWith("23")))
        {
            // e.g. a value too long for its column: retrying cannot help.
            throw new PermanentStoreException($"PostgreSQL rejected the event ({ex.SqlState}): {ex.MessageText}", ex);
        }
    }
}
