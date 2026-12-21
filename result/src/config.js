'use strict';

const fs = require('fs');

// Docker secrets: read the value from the file named by <NAME>_FILE, else from <NAME>.
function secretFromEnv(env, name) {
  const file = env[`${name}_FILE`];
  if (!file) return env[name];
  try {
    return fs.readFileSync(file, 'utf8').trim();
  } catch (err) {
    throw new Error(`Cannot read ${name}_FILE '${file}': ${err.message}`);
  }
}

function intFromEnv(env, name, fallback) {
  const raw = env[name];
  if (raw === undefined || raw === '') return fallback;
  const value = Number.parseInt(raw, 10);
  if (!Number.isInteger(value) || String(value) !== String(raw).trim()) {
    throw new Error(`Environment variable ${name} must be an integer, got "${raw}"`);
  }
  return value;
}

function loadConfig(env = process.env) {
  const postgresPassword = secretFromEnv(env, 'POSTGRES_PASSWORD');
  if (!postgresPassword) {
    throw new Error('POSTGRES_PASSWORD is required');
  }
  return {
    port: intFromEnv(env, 'RESULT_PORT', 8081),
    pollIntervalMs: intFromEnv(env, 'RESULT_POLL_INTERVAL_MS', 1000),
    logLevel: (env.LOG_LEVEL || 'info').toLowerCase(),
    db: {
      host: env.POSTGRES_HOST || 'localhost',
      port: intFromEnv(env, 'POSTGRES_PORT', 5432),
      database: env.POSTGRES_DB || 'votes',
      user: env.POSTGRES_USER || 'votes_app', // the restricted runtime role, never the owner
      password: postgresPassword,
      max: intFromEnv(env, 'POSTGRES_POOL_MAX', 5),
      ssl: String(env.POSTGRES_SSL || 'false').toLowerCase() === 'true',
    },
  };
}

module.exports = { loadConfig };
