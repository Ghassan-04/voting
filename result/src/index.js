'use strict';
const { loadConfig } = require('./config');
const { createLogger } = require('./logger');
const { createPool } = require('./db');
const { createServer } = require('./server');

async function main() {
  let config;
  try {
    config = loadConfig();
  } catch (err) {
    process.stderr.write(JSON.stringify({ level: 'ERROR', service: 'result', message: err.message }) + '\n');
    process.exit(1);
  }
  const logger = createLogger(config.logLevel);
  const pool = createPool(config.db, logger);
  const server = createServer({ config, pool, logger });
  await server.start();

  let shuttingDown = false;
  async function shutdown(signal) {
    if (shuttingDown) return;
    shuttingDown = true;
    logger.info('shutting down', { signal });
    const force = setTimeout(() => process.exit(1), 10000);
    force.unref();
    try {
      await server.stop();
      await pool.end();
      logger.info('shutdown complete');
      process.exit(0);
    } catch (err) {
      logger.error('error during shutdown', { error: err.message });
      process.exit(1);
    }
  }
  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT', () => shutdown('SIGINT'));
}

main();
