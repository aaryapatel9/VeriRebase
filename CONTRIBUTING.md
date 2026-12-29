# Contributing

Branch from main and open a focused pull request with tests and any migration notes. Use fictional data. Keep review respectful, specific and free of personal attacks. Document provenance before proposing datasets or model weights.

Use Python 3.12, uv and Node 24. Run these from the repository root.

```sh
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy apps/api apps/worker packages
uv run pytest
npm --prefix apps/dashboard ci
npm --prefix apps/dashboard run check
```

Default tests use temporary SQLite databases. TEST_DATABASE_URL must point only to a disposable migrated database without a competing worker. The GitHub workflow demonstrates PostgreSQL setup and the Playwright smoke test. The smoke test uses Edge by default, or Chrome with BROWSER_CHANNEL=chrome and a dedicated TEST_KEY.

Keep schema_001 frozen. For the next migration, separate the new runtime metadata from this baseline. Preserve existing source and revision IDs.
