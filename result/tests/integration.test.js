'use strict';
// Integration test against a REAL PostgreSQL (run db/migrate.py first; connect as the votes_app role).
// Skipped unless POSTGRES_PASSWORD is set. Uses a random-UUID vote rows and cleans them up.
const test = require('node:test');
const assert = require('node:assert');
const crypto = require('node:crypto');
const { io: connect } = require('socket.io-client');
const { loadConfig } = require('../src/config');
const { createLogger } = require('../src/logger');
const { createPool } = require('../src/db');
const { createServer } = require('../src/server');

const skip = process.env.POSTGRES_PASSWORD ? false : 'POSTGRES_PASSWORD not set';

test('result service: health, API and real-time Socket.IO updates', { skip }, async () => {
  const config = { ...loadConfig(), port: 0, pollIntervalMs: 100 };
  const logger = createLogger('error');
  const pool = createPool(config.db, logger);
  const server = createServer({ config, pool, logger });
  await server.start();
  const base = `http://localhost:${server.httpServer.address().port}`;
  const inserted = [];
  let client;
  let pollId;

  try {
    const health = await fetch(`${base}/health`);
    assert.strictEqual(health.status, 200);

    // a poll with two options, created the way the vote service would (votes_app may insert polls/options)
    const poll = (await pool.query("INSERT INTO polls (title, status) VALUES ('T: result test', 'open') RETURNING id")).rows[0].id;
    pollId = poll;
    const optionId = (await pool.query("INSERT INTO poll_options (poll_id, label, position) VALUES ($1, 'Tea', 1) RETURNING id", [poll])).rows[0].id;
    await pool.query("INSERT INTO poll_options (poll_id, label, position) VALUES ($1, 'Coffee', 2)", [poll]);
    const findPoll = (r) => r.polls.find((p) => p.id === poll);
    const before = await (await fetch(`${base}/api/results`)).json();
    assert.strictEqual(findPoll(before).total, 0);

    client = connect(base, { transports: ['websocket'] });
    const updates = [];
    client.on('results', (r) => updates.push(r));
    await new Promise((resolve) => client.on('connect', resolve));

    // insert a vote directly, as the worker would, and wait for the push
    const id = crypto.randomUUID();
    inserted.push(id);
    await pool.query(
      'INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES ($1, $2, $3, now())',
      [id, poll, optionId]
    );
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline && !updates.some((u) => findPoll(u) && findPoll(u).total === 1)) {
      await new Promise((r) => setTimeout(r, 50));
    }
    const last = updates[updates.length - 1];
    assert.ok(last, 'received at least one results event');
    const mine = findPoll(last);
    assert.strictEqual(mine.total, 1);
    assert.strictEqual(mine.options[0].label, 'Tea');
    assert.strictEqual(mine.options[0].votes, 1);
    assert.strictEqual(mine.options[0].percentage, 100);
  } finally {
    if (client) client.close();
    if (pollId) await pool.query('DELETE FROM polls WHERE id = $1', [pollId]); // cascades to options and votes
    await server.stop();
    await pool.end();
  }
});

test('result service: /health returns 503 when the database is unreachable', { skip }, async () => {
  const config = { ...loadConfig(), port: 0 };
  config.db.port = 1; // nothing listens here
  const logger = createLogger('error');
  const pool = createPool(config.db, logger);
  const server = createServer({ config, pool, logger });
  await server.start();
  try {
    const res = await fetch(`http://localhost:${server.httpServer.address().port}/health`);
    assert.strictEqual(res.status, 503);
  } finally {
    await server.stop();
    await pool.end();
  }
});
