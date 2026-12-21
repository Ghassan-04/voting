"""All SQL lives here, as parameterised queries (never string-formatted), so the rest of the app has no SQL in it."""
from typing import Optional

from psycopg import errors

# ================================================================ users
USER_COLUMNS = "id, username, email, role, status, failed_login_count, locked_until, last_login_at, created_at"


def create_user(conn, username: str, email: str, password_hash: str, role: str = "user") -> Optional[dict]:
    """Returns the new user, or None when the username/e-mail is already taken."""
    try:
        with conn.transaction():
            return conn.execute(
                f"INSERT INTO users (username, email, password_hash, role) VALUES (%s, %s, %s, %s) "
                f"RETURNING {USER_COLUMNS}",
                (username, email, password_hash, role),
            ).fetchone()
    except errors.UniqueViolation:
        return None


def get_user(conn, user_id: int) -> Optional[dict]:
    return conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE id = %s", (user_id,)).fetchone()


def get_user_for_login(conn, identifier: str) -> Optional[dict]:
    return conn.execute(
        f"SELECT {USER_COLUMNS}, password_hash FROM users "
        f"WHERE lower(username) = lower(%s) OR lower(email) = lower(%s) LIMIT 1",
        (identifier, identifier),
    ).fetchone()


def record_login_success(conn, user_id: int, new_hash: Optional[str] = None) -> None:
    conn.execute(
        "UPDATE users SET failed_login_count = 0, locked_until = NULL, last_login_at = now(), "
        "password_hash = COALESCE(%s, password_hash), updated_at = now() WHERE id = %s",
        (new_hash, user_id),
    )


def record_login_failure(conn, user_id: int, max_failures: int, lockout_minutes: int) -> bool:
    """Atomically count the failure; returns True when this failure locked the account."""
    row = conn.execute(
        """UPDATE users
              SET failed_login_count = CASE WHEN failed_login_count + 1 >= %(max)s THEN 0 ELSE failed_login_count + 1 END,
                  locked_until = CASE WHEN failed_login_count + 1 >= %(max)s
                                      THEN now() + make_interval(mins => %(mins)s) ELSE locked_until END,
                  updated_at = now()
            WHERE id = %(id)s
        RETURNING (locked_until IS NOT NULL AND locked_until > now()) AS locked""",
        {"max": max_failures, "mins": lockout_minutes, "id": user_id},
    ).fetchone()
    return bool(row and row["locked"])


def list_users(conn, search: str = "", limit: int = 25, offset: int = 0) -> list[dict]:
    like = f"%{search.lower()}%" if search else "%"
    return conn.execute(
        f"SELECT {USER_COLUMNS} FROM users WHERE lower(username) LIKE %s OR lower(email) LIKE %s "
        f"ORDER BY id LIMIT %s OFFSET %s",
        (like, like, limit, offset),
    ).fetchall()


def count_users(conn, search: str = "") -> int:
    like = f"%{search.lower()}%" if search else "%"
    return conn.execute(
        "SELECT count(*) AS n FROM users WHERE lower(username) LIKE %s OR lower(email) LIKE %s", (like, like)
    ).fetchone()["n"]


def set_user_status(conn, user_id: int, status: str) -> bool:
    return conn.execute(
        "UPDATE users SET status = %s, updated_at = now() WHERE id = %s", (status, user_id)
    ).rowcount == 1


def set_user_role(conn, user_id: int, role: str) -> bool:
    return conn.execute(
        "UPDATE users SET role = %s, updated_at = now() WHERE id = %s", (role, user_id)
    ).rowcount == 1


def count_active_admins(conn) -> int:
    return conn.execute("SELECT count(*) AS n FROM users WHERE role = 'admin' AND status = 'active'").fetchone()["n"]


# ================================================================ polls
def list_polls(conn, include_drafts: bool = False, user_id: Optional[int] = None) -> list[dict]:
    where = "" if include_drafts else "WHERE p.status <> 'draft'"
    return conn.execute(
        f"""SELECT p.id, p.title, p.description, p.status, p.created_at, p.opened_at, p.closed_at,
                   (SELECT count(*) FROM ballots b WHERE b.poll_id = p.id) AS ballots,
                   EXISTS (SELECT 1 FROM ballots b WHERE b.poll_id = p.id AND b.user_id = %s) AS voted
              FROM polls p {where}
          ORDER BY CASE p.status WHEN 'open' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END, p.id DESC""",
        (user_id,),
    ).fetchall()


def get_poll(conn, poll_id: int) -> Optional[dict]:
    poll = conn.execute(
        "SELECT id, title, description, status, created_by, created_at, opened_at, closed_at FROM polls WHERE id = %s",
        (poll_id,),
    ).fetchone()
    if poll:
        poll["options"] = conn.execute(
            "SELECT id, label, position FROM poll_options WHERE poll_id = %s ORDER BY position, id", (poll_id,)
        ).fetchall()
    return poll


def poll_vote_count(conn, poll_id: int) -> int:
    return conn.execute("SELECT count(*) AS n FROM votes WHERE poll_id = %s", (poll_id,)).fetchone()["n"]


def create_poll(conn, title: str, description: str, options: list[str], created_by: int) -> int:
    poll_id = conn.execute(
        "INSERT INTO polls (title, description, created_by) VALUES (%s, %s, %s) RETURNING id",
        (title, description, created_by),
    ).fetchone()["id"]
    for position, label in enumerate(options, start=1):
        conn.execute("INSERT INTO poll_options (poll_id, label, position) VALUES (%s, %s, %s)", (poll_id, label, position))
    return poll_id


def update_poll(conn, poll_id: int, title: str, description: str, options: Optional[list[str]]) -> None:
    """options=None keeps the existing options (used once votes exist)."""
    conn.execute("UPDATE polls SET title = %s, description = %s, updated_at = now() WHERE id = %s",
                 (title, description, poll_id))
    if options is not None:
        existing = conn.execute("SELECT id FROM poll_options WHERE poll_id = %s ORDER BY position, id", (poll_id,)).fetchall()
        for position, label in enumerate(options, start=1):
            if position <= len(existing):
                conn.execute("UPDATE poll_options SET label = %s, position = %s WHERE id = %s",
                             (label, position, existing[position - 1]["id"]))
            else:
                conn.execute("INSERT INTO poll_options (poll_id, label, position) VALUES (%s, %s, %s)",
                             (poll_id, label, position))
        for extra in existing[len(options):]:
            conn.execute("DELETE FROM poll_options WHERE id = %s", (extra["id"],))


def set_poll_status(conn, poll_id: int, status: str) -> bool:
    return conn.execute(
        """UPDATE polls SET status = %(s)s::varchar, updated_at = now(),
                  opened_at = CASE WHEN %(s)s::varchar = 'open' AND opened_at IS NULL THEN now() ELSE opened_at END,
                  closed_at = CASE WHEN %(s)s::varchar = 'closed' THEN now() WHEN %(s)s::varchar = 'open' THEN NULL ELSE closed_at END
            WHERE id = %(id)s""",
        {"s": status, "id": poll_id},
    ).rowcount == 1


def delete_poll(conn, poll_id: int) -> bool:
    return conn.execute("DELETE FROM polls WHERE id = %s", (poll_id,)).rowcount == 1


def poll_results(conn, poll_id: int) -> list[dict]:
    return conn.execute(
        """SELECT o.id, o.label, count(v.id)::int AS votes
             FROM poll_options o LEFT JOIN votes v ON v.option_id = o.id
            WHERE o.poll_id = %s GROUP BY o.id, o.label, o.position ORDER BY o.position, o.id""",
        (poll_id,),
    ).fetchall()


# ================================================================ ballots (one vote per user per poll)
def claim_ballot(conn, poll_id: int, user_id: int) -> bool:
    """True if this user had not voted yet. The PRIMARY KEY makes this safe against double-clicks and races."""
    return conn.execute(
        "INSERT INTO ballots (poll_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (poll_id, user_id)
    ).rowcount == 1


def release_ballot(conn, poll_id: int, user_id: int) -> None:
    conn.execute("DELETE FROM ballots WHERE poll_id = %s AND user_id = %s", (poll_id, user_id))


def has_voted(conn, poll_id: int, user_id: int) -> bool:
    return conn.execute("SELECT 1 FROM ballots WHERE poll_id = %s AND user_id = %s", (poll_id, user_id)).fetchone() is not None


# ================================================================ dashboard statistics + activity feed
def overview(conn) -> dict:
    users = conn.execute(
        """SELECT count(*)::int AS total,
                  count(*) FILTER (WHERE status = 'active')::int AS active,
                  count(*) FILTER (WHERE status = 'suspended')::int AS suspended,
                  count(*) FILTER (WHERE role = 'admin')::int AS admins,
                  count(*) FILTER (WHERE created_at > now() - interval '7 days')::int AS new_7d
             FROM users"""
    ).fetchone()
    polls = conn.execute(
        """SELECT count(*)::int AS total,
                  count(*) FILTER (WHERE status = 'open')::int   AS open,
                  count(*) FILTER (WHERE status = 'draft')::int  AS draft,
                  count(*) FILTER (WHERE status = 'closed')::int AS closed
             FROM polls"""
    ).fetchone()
    votes = conn.execute(
        """SELECT count(*)::int AS total,
                  count(*) FILTER (WHERE cast_at > now() - interval '24 hours')::int AS last_24h
             FROM votes"""
    ).fetchone()
    ballots = conn.execute("SELECT count(*)::int AS total FROM ballots").fetchone()
    daily = conn.execute(
        """SELECT date_trunc('day', cast_at)::date AS day, count(*)::int AS votes
             FROM votes WHERE cast_at > now() - interval '7 days' GROUP BY 1 ORDER BY 1"""
    ).fetchall()
    return {"users": users, "polls": polls, "votes": votes, "ballots": ballots["total"], "daily_votes": daily}


def poll_summaries(conn) -> list[dict]:
    """Every non-draft poll with its option totals, for the dashboard."""
    polls = conn.execute(
        "SELECT id, title, status FROM polls WHERE status <> 'draft' ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, id DESC LIMIT 20"
    ).fetchall()
    for poll in polls:
        poll["results"] = poll_results(conn, poll["id"])
        poll["total"] = sum(r["votes"] for r in poll["results"])
    return polls


def recent_activity(conn, limit: int = 25, offset: int = 0, event_type: str = "", prefix: str = "") -> list[dict]:
    clauses, params = [], []
    if event_type:
        clauses.append("a.event_type = %s")
        params.append(event_type)
    if prefix:
        clauses.append("a.event_type LIKE %s")
        params.append(prefix.replace("%", "") + "%")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(
        f"""SELECT a.id, a.event_type, a.topic, a.actor_user_id, u.username AS actor_username,
                   a.subject_type, a.subject_id, a.ip, a.data, a.occurred_at, a.recorded_at
              FROM activity_log a LEFT JOIN users u ON u.id = a.actor_user_id
              {where} ORDER BY a.occurred_at DESC, a.id DESC LIMIT %s OFFSET %s""",
        (*params, limit, offset),
    ).fetchall()


def activity_types(conn) -> list[str]:
    return [r["event_type"] for r in conn.execute("SELECT DISTINCT event_type FROM activity_log ORDER BY 1").fetchall()]


def activity_pipeline_status(conn) -> dict:
    return conn.execute(
        "SELECT count(*)::int AS total, max(recorded_at) AS last_recorded, "
        "count(*) FILTER (WHERE event_type = 'user.login_failed' AND occurred_at > now() - interval '1 hour')::int AS failed_logins_1h "
        "FROM activity_log"
    ).fetchone()
