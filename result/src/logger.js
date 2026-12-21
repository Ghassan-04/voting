'use strict';

// Minimal structured logger: one JSON object per line on stdout (stderr for errors).
const LEVELS = { debug: 10, info: 20, warn: 30, error: 40 };

function createLogger(level = 'info') {
  const threshold = LEVELS[level] || LEVELS.info;
  function log(name, message, fields) {
    if (LEVELS[name] < threshold) return;
    const line = JSON.stringify({
      timestamp: new Date().toISOString(),
      level: name.toUpperCase(),
      service: 'result',
      message,
      ...fields,
    });
    (name === 'error' ? process.stderr : process.stdout).write(line + '\n');
  }
  return {
    debug: (m, f) => log('debug', m, f),
    info: (m, f) => log('info', m, f),
    warn: (m, f) => log('warn', m, f),
    error: (m, f) => log('error', m, f),
  };
}

module.exports = { createLogger };
