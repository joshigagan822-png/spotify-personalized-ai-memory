FROM python:3.13-slim AS catalog
WORKDIR /build
COPY scripts/index-catalog.py .
RUN python index-catalog.py catalog-index.sqlite

FROM node:26-slim
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx
WORKDIR /app
COPY --chown=node:node . .
COPY --from=catalog --chown=node:node /build/catalog-index.sqlite ./backend/catalog-index.sqlite
RUN mkdir -p runtime && chown node:node runtime
USER node
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s CMD node -e "fetch('http://127.0.0.1:8000/health/ready').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server.js"]
