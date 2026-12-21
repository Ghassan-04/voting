'use strict';

/**
 * Pure function: turn flat rows (one per poll option) into the payload sent to browsers.
 * rows: [{ poll_id, title, status, option_id, label, votes }] already ordered the way they should be shown.
 */
function buildResults(rows) {
  const polls = [];
  const byId = new Map();
  for (const row of rows) {
    let poll = byId.get(row.poll_id);
    if (!poll) {
      poll = { id: row.poll_id, title: row.title, status: row.status, total: 0, options: [] };
      byId.set(row.poll_id, poll);
      polls.push(poll);
    }
    poll.options.push({ id: row.option_id, label: row.label, votes: row.votes, percentage: 0 });
    poll.total += row.votes;
  }
  for (const poll of polls) {
    for (const option of poll.options) {
      option.percentage = poll.total === 0 ? 0 : Math.round((option.votes / poll.total) * 1000) / 10;
    }
  }
  return { total: polls.reduce((sum, p) => sum + p.total, 0), polls };
}

// Draft polls are never shown. Fixed query, no user input.
const RESULTS_SQL = `
  SELECT p.id AS poll_id, p.title, p.status, o.id AS option_id, o.label, COUNT(v.id)::int AS votes
    FROM polls p
    JOIN poll_options o ON o.poll_id = p.id
    LEFT JOIN votes v   ON v.option_id = o.id
   WHERE p.status <> 'draft'
   GROUP BY p.id, p.title, p.status, o.id, o.label, o.position
   ORDER BY CASE p.status WHEN 'open' THEN 0 ELSE 1 END, p.id DESC, o.position, o.id`;

/** Reads vote counts from PostgreSQL. Needs only SELECT on polls, poll_options and votes. */
async function fetchResults(pool) {
  const { rows } = await pool.query(RESULTS_SQL);
  return buildResults(rows);
}

module.exports = { buildResults, fetchResults };
