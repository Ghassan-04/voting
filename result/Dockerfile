FROM node:27.0.0-alpha.0.3.0-bookworm-slim AS deps
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev
FROM node:27.0.0-alpha.0.3.0-bookworm-slim AS deploy
WORKDIR /app
RUN groupadd -r app && useradd -r -g app app 
COPY --from=deps --chown=app:app /app/node_modules ./node_modules
COPY --chown=app:app package.json ./
COPY --chown=app:app src ./src
COPY --chown=app:app public ./public
USER app
EXPOSE 8081
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD node -e "require('http').get('http://127.0.0.1:8081/health', {timeout: 2000}, r => { r.resume(); process.exit(r.statusCode === 200 ? 0 : 1) }).on('timeout', function(){ this.destroy() }).on('error', () => process.exit(1))"
CMD ["node" , "src/index.js"]