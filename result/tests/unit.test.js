'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { buildResults } = require('../src/results');
const { loadConfig } = require('../src/config');

const row = (poll_id, option_id, label, votes, extra = {}) => ({ poll_id, title: `Poll ${poll_id}`, status: 'open', option_id, label, votes, ...extra });

test('buildResults: no polls gives an empty payload', () => {
  assert.deepStrictEqual(buildResults([]), { total: 0, polls: [] });
});

test('buildResults: zero votes gives 0% and no division by zero', () => {
  const r = buildResults([row(1, 10, 'Tea', 0), row(1, 11, 'Coffee', 0)]);
  assert.strictEqual(r.total, 0);
  assert.deepStrictEqual(r.polls[0].options.map((o) => o.percentage), [0, 0]);
});

test('buildResults: percentages are per poll and rounded to 1 decimal', () => {
  const r = buildResults([row(1, 10, 'Tea', 1), row(1, 11, 'Coffee', 2), row(2, 20, 'Yes', 5), row(2, 21, 'No', 5), row(2, 22, 'Maybe', 0)]);
  assert.strictEqual(r.total, 13);
  assert.deepStrictEqual(r.polls.map((p) => p.total), [3, 10]);
  assert.deepStrictEqual(r.polls[0].options.map((o) => o.percentage), [33.3, 66.7]);
  assert.deepStrictEqual(r.polls[1].options.map((o) => o.percentage), [50, 50, 0]);
});

test('buildResults: keeps the order of the rows and supports any number of options', () => {
  const r = buildResults([row(7, 1, 'A', 1), row(7, 2, 'B', 1), row(7, 3, 'C', 1), row(7, 4, 'D', 1)]);
  assert.deepStrictEqual(r.polls[0].options.map((o) => o.label), ['A', 'B', 'C', 'D']);
  assert.strictEqual(r.polls[0].options[0].percentage, 25);
});

test('loadConfig: requires POSTGRES_PASSWORD', () => {
  assert.throws(() => loadConfig({}), /POSTGRES_PASSWORD/);
});

test('loadConfig: reads env and defaults to the restricted runtime role', () => {
  const c = loadConfig({ POSTGRES_PASSWORD: 'x', RESULT_PORT: '9000' });
  assert.strictEqual(c.port, 9000);
  assert.strictEqual(c.db.host, 'localhost');
  assert.strictEqual(c.db.user, 'votes_app');
});

test('loadConfig: rejects non-integer numbers', () => {
  assert.throws(() => loadConfig({ POSTGRES_PASSWORD: 'x', RESULT_PORT: 'abc' }), /RESULT_PORT/);
});

test('loadConfig: reads POSTGRES_PASSWORD from POSTGRES_PASSWORD_FILE', () => {
  const fs = require('fs');
  const os = require('os');
  const path = require('path');
  const file = path.join(os.tmpdir(), `pg-secret-${process.pid}`);
  fs.writeFileSync(file, 'from-file\n');
  try {
    assert.strictEqual(loadConfig({ POSTGRES_PASSWORD_FILE: file }).db.password, 'from-file');
  } finally {
    fs.unlinkSync(file);
  }
});
