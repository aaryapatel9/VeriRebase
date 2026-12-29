FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
ARG VR_EXTRA=""
RUN uv sync --frozen $VR_EXTRA
ENV PATH="/srv/.venv/bin:$PATH" PYTHONPATH=/srv
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY packages packages
COPY migrations migrations
COPY tests tests
COPY alembic.ini ./

COPY benchmarks benchmarks
