# One image for the whole app: stage 1 builds the web page, stage 2 runs the server that also serves it.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
# app/main.py looks for the built page at ../web/dist, next to backend/.
COPY --from=web /web/dist /app/web/dist
ENV PATH="/app/backend/.venv/bin:$PATH"
# One process only: the per-conversation lock and Slack's duplicate-event memory live in this process.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
