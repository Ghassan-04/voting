using Npgsql;

namespace VoteWorker;

/// <summary>Writes votes to PostgreSQL using a pooled NpgsqlDataSource and parameterized SQL.</summary>
public sealed class PostgresVoteStore : IVoteStore
{
    // vote_id is UNIQUE (db/migrations): a repeated message inserts 0 rows.
    // (poll_id, option_id) is a composite foreign key, so an option can only be counted in its own poll;
    // a message pointing at a deleted poll/option raises SQLSTATE 23503 and is dead-lettered.
    private const string InsertSql = @"
        INSERT INTO votes (vote_id, poll_id, option_id, cast_at)
        VALUES (@vote_id, @poll_id, @option_id, @cast_at)
        ON CONFLICT (vote_id) DO NOTHING";

    private readonly NpgsqlDataSource _dataSource;

    public PostgresVoteStore(NpgsqlDataSource dataSource) => _dataSource = dataSource;

    public static NpgsqlDataSource CreateDataSource(WorkerOptions o)
    {
        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = o.PostgresHost,
            Port = o.PostgresPort,
            Database = o.PostgresDb,
            Username = o.PostgresUser,
            Password = o.PostgresPassword,
            MaxPoolSize = o.PostgresPoolMax,
            Timeout = 5,          // seconds to open a connection
            CommandTimeout = 10,  // seconds per command
            SslMode = o.PostgresSsl ? SslMode.Require : SslMode.Disable,
            TrustServerCertificate = o.PostgresSsl,
        };
        return new NpgsqlDataSourceBuilder(builder.ConnectionString).Build();
    }

    public async Task<InsertResult> InsertAsync(VoteMessage vote, CancellationToken ct)
    {
        try
        {
            await using var cmd = _dataSource.CreateCommand(InsertSql);
            cmd.Parameters.AddWithValue("vote_id", vote.VoteId);
            cmd.Parameters.AddWithValue("poll_id", vote.PollId);
            cmd.Parameters.AddWithValue("option_id", vote.OptionId);
            cmd.Parameters.AddWithValue("cast_at", vote.CastAt.UtcDateTime);

            var rows = await cmd.ExecuteNonQueryAsync(ct);
            return rows == 1 ? InsertResult.Inserted : InsertResult.Duplicate;
        }
        catch (PostgresException ex) when (ex.SqlState is not null &&
                                           (ex.SqlState.StartsWith("22") || ex.SqlState.StartsWith("23")))
        {
            // Class 22 = data exception, class 23 = integrity violation: retrying cannot help.
            throw new PermanentStoreException($"PostgreSQL rejected the vote ({ex.SqlState}): {ex.MessageText}", ex);
        }
        // Anything else (connection refused, timeout, DB restarting, missing table...) is
        // rethrown as-is and treated as transient by VoteProcessor, which retries.
    }
}
