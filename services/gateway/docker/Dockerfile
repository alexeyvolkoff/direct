# Minimal self-hosted Direct Gateway v2 container
# Build from repository root:
#   docker build -f services/gateway/docker/Dockerfile -t direct-gateway .

FROM node:22-alpine AS deps
WORKDIR /app
COPY services/gateway/package.json ./
RUN npm install --omit=dev

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production
ENV PORT=8080
ENV STATIC_DIR=/app/public
ENV KEY_PINS_FILE=/data/key-pins.json

COPY --from=deps /app/node_modules ./node_modules
COPY services/gateway/package.json ./
COPY services/gateway/server.js ./
COPY services/gateway/hub.js ./
COPY services/gateway/static.js ./
COPY services/gateway/core ./core
# Copy built SPA (run `npm run build` in web/ before docker build)
COPY web/dist ./public

RUN mkdir -p /data && chown -R node:node /app /data
USER node

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8080/health || exit 1

CMD ["node", "server.js"]
