'use strict';
const { Pool } = require('pg');

function createPool(dbConfig, logger) {
  const pool = new Pool({
    host: dbConfig.host,
    port: dbConfig.port,
    database: dbConfig.database,
    user: dbConfig.user,
    password: dbConfig.password,
    max: dbConfig.max,
    ssl: dbConfig.ssl ? { rejectUnauthorized: false } : false,
    connectionTimeoutMillis: 5000,
    idleTimeoutMillis: 30000,
  });
  // Without this handler an idle-client error (e.g. DB restart) would crash the process.
  pool.on('error', (err) => logger.error('idle postgres client error', { error: err.message }));
  return pool;
}

module.exports = { createPool };
