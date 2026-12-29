# Changelog

Changes that a user of the server would notice. Dates are when the change was merged.

## Unreleased

- The server sends safety rules to the model when a client connects: ask the user before
  turning the output on, read the limits first, raise the voltage in steps, don't work around a
  refusal. `PSU_SAFETY_INSTRUCTIONS=off` leaves them out. The limits enforced in code are
  unchanged and apply either way.

## 0.2.0 (2026-12-03)

First public release.

- **Renamed from `psu-mcp` to `siglent-spd-mcp`** (repository, package and command; the
  Python module is `siglent_spd_mcp`). The `psu-mcp` command is kept as an alias, and the
  `PSU_*` settings are unchanged, so existing setups keep working.
- README: what has been tested on hardware and what has not.
- NOTICE.md, CONTRIBUTING.md, SECURITY.md; `uv.lock` tracked (#7).
- README: using the server and the supply by hand, without an MCP client (#6, 2026-12-03).
  The `.env` note is corrected: the server does not read the file itself.
- Fixed run limits and verified instrument state (#5, 2026-11-22): limits from a board
  profile (`PSU_BOARD_PROFILE`, `PSU_BOARD_INPUT`); setters read the setpoint back;
  `output_off` confirms OFF; the run deadline is fixed at the first `output_on` and is not
  extended by later calls; a restart confirms a shutdown before a new run; `send_raw` is off
  unless `PSU_ENABLE_SEND_RAW` is set.
- HTTP without a token: requests are accepted only for known host names, against DNS
  rebinding (#4, 2026-11-19).
- Auto-off: outputs are switched off by a watchdog (`PSU_AUTO_OFF_MINUTES`, default 30)
  (#3, 2026-11-19; made a fixed run deadline by #5).
- Streamable HTTP transport with a bearer token (`--transport http`); the server refuses to
  listen on a non-loopback address without a token (#2, 2026-11-17).
- SPD1168X support corrected: one channel, limits from the detected model, status decoding,
  gaps in the safety checks closed (#1, 2026-11-17).

## 0.1.0 (2026-03-23)

First version: SCPI over TCP to Siglent SPD supplies, tools for identity, measurement,
setpoints, output and presets, voltage and current limits with a step limit, a mock supply.
