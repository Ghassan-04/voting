'use strict';
const http = require('http');
const path = require('path');
const express = require('express');
const { Server } = require('socket.io');
const { fetchResults } = require('./results');

function createServer({ config, pool, logger }) {
  const app = express();
  app.disable('x-powered-by');

  app.use((req, res, next) => {
    res.set({
      'X-Content-Type-Options': 'nosniff',
      'X-Frame-Options': 'DENY',
      'Content-Security-Policy': "default-src 'self'",
    });
    next();
  });

  app.get('/health', async (req, res) => {
    try {
      await pool.query('SELECT 1');
      res.status(200).json({ status: 'ok', database: 'up' });
    } catch (err) {
      logger.warn('health check failed: database unreachable', { error: err.message });
      res.status(503).json({ status: 'unhealthy', database: 'down' });
    }
  });

  // Current results over plain HTTP too (handy for curl / debugging).
  app.get('/api/results', async (req, res) => {
    try {
      res.json(await fetchResults(pool));
    } catch (err) {
      logger.error('failed to read results', { error: err.message });
      res.status(503).json({ error: 'Results temporarily unavailable' });
    }
  });

  app.use(express.static(path.join(__dirname, '..', 'public')));

  const httpServer = http.createServer(app);
  // WebSocket only: no HTTP long-polling fallback, so DevTools shows a single
  // persistent "websocket" connection instead of repeated polling requests.
  const io = new Server(httpServer, { transports: ['websocket'] });

  let latest = null; // last payload successfully read from the DB
  let latestJson = '';
  let timer = null;
  let polling = false;

  async function poll() {
    if (polling) return; // never overlap polls if the DB is slow
    polling = true;
    try {
      const results = await fetchResults(pool);
      const json = JSON.stringify(results);
      if (json !== latestJson) {
        latestJson = json;
        latest = results;
        io.emit('results', results); // push to every connected browser
        logger.info('results changed, broadcast to clients', {
          total: results.total,
          clients: io.engine.clientsCount,
        });
      }
    } catch (err) {
      logger.error('poll failed, will retry', { error: err.message });
    } finally {
      polling = false;
    }
  }

  io.on('connection', (socket) => {
    logger.debug('client connected', { id: socket.id });
    if (latest) socket.emit('results', latest);
    else poll();
  });

  function start() {
    return new Promise((resolve) => {
      httpServer.listen(config.port, () => {
        logger.info('result service listening', { port: httpServer.address().port });
        poll();
        timer = setInterval(poll, config.pollIntervalMs);
        resolve();
      });
    });
  }

  async function stop() {
    clearInterval(timer);
    await new Promise((resolve) => io.close(() => resolve())); // also closes httpServer
  }

  return { app, httpServer, io, start, stop, poll };
}

module.exports = { createServer };
