FROM node:22-alpine
WORKDIR /app
COPY server.cjs /app/server.cjs
RUN mkdir -p /data/locks && chown -R node:node /app /data
USER node
ENV PORT=3000 RESERVATION_TTL_SECONDS=300 LOCK_DIR=/data/locks
EXPOSE 3000
CMD ["node", "/app/server.cjs"]
