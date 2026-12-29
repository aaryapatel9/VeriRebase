# Contributing

## First change

Search [open issues](https://github.com/aaryapatel9/VeriRebase/issues) and pull requests before starting. Describe the behavior you plan to change on the issue so others can coordinate with you. For a small first patch, reduce a surprising document comparison to a fictional pair of passages. Explain which change you would expect and why. Keep the regression test separate from benchmark evaluation data.

Fork the repository, clone your fork and enter the checkout. A focused Python test run needs no Docker containers, model downloads or credentials.

```sh
git switch -c fix/passage-regression
uv sync --frozen --python 3.12
uv run --frozen pytest -q tests/test_diff.py
```

## Before opening a PR

Branch from main and open a focused draft pull request with tests and any migration notes. Mark it ready when the change is complete. Maintainers can squash and merge after review and passing checks. Use fictional data. Keep review respectful, specific and free of personal attacks. Document provenance before proposing datasets or model weights.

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

Keep schema_001, schema_002 and the passage splitter used for migration 002 reproducible. Preserve existing source, revision and passage IDs.

For model checks follow [the local CPU setup](docs/answers.md), then run `uv sync --frozen --extra models`. Set VR_TEST_MODELS to .models and VR_TEST_LLM to 1 before running pytest from that environment. The latter contacts the local Qwen server on port 18091 with fictional input. CI skips these two optional checks. The SDK packaging check installs the unpublished client before exercising the demo.
