FROM python:3.11-slim

# fpcalc (Chromaprint) + ffmpeg for acoustic fingerprinting (plan §9 stage 4).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libchromaprint-tools ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --no-dev --no-install-project

COPY backend/app ./app

EXPOSE 8000
CMD ["uv", "run", "--no-cache", "--no-dev", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
