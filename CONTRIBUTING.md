# Contributing

## Reporting a problem

Open an issue with: the supply's model and firmware (`*IDN?`), how the server is run (stdio
or HTTP), what you asked for and what happened, and the server's output. For anything that
could switch an output on unexpectedly or get past a limit, see [SECURITY.md](SECURITY.md)
first.

## Working on the code

```bash
uv sync --extra dev
uv run pytest -v
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/
```

The tests need no hardware: they run against the mock supply in `src/siglent_spd_mcp/mock_psu.py`.
To try the server by hand against the mock, see "Local Testing Without Hardware" and "By
hand, without an MCP client" in the README.

## What a change needs

- Tests for the behaviour, including the refusals (a limit, a missing readback).
- No weakening of the safety layer without saying so in the pull request: limits, readback
  of setpoints, confirmed output-off, the run deadline, `send_raw` off by default.
- A statement of what was tested on a real supply and what only against the mock. The
  README says which models are verified on hardware; keep it true.
- A line in [CHANGELOG.md](CHANGELOG.md) for anything a user would notice.
