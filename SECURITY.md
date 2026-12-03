# Security

This server switches a power supply. Treat access to it as access to the bench.

## What it does

- Refuses voltages and currents above the lowest of the model's rating, `PSU_MAX_VOLTAGE` /
  `PSU_MAX_CURRENT` and the selected board input's limits, and refuses steps above the step
  limits.
- Reads setpoints back, and confirms from the instrument that an output is off.
- Ends a powered run at a fixed deadline, and confirms a shutdown at start-up.
- Over HTTP, requires a bearer token on any non-loopback address unless told otherwise, and
  without a token accepts only known host names.

## What it does not do

- **The watchdog runs on the host.** If the host or the network to the supply fails, nothing
  switches the output off. Use the supply's own protection and a physical off switch for
  anything that must not stay powered.
- **The token is not encryption.** Put the server behind HTTPS (a reverse proxy) if traffic
  leaves a network you control.
- **`send_raw` bypasses every check.** It is off unless `PSU_ENABLE_SEND_RAW` is set; leave
  it off for anything but operator diagnostics.
- **Limits are only as good as their configuration.** Without a board profile the limits are
  the model's maximum.
- The status decoding has not been verified on hardware for every model (see the README).

## Reporting a vulnerability

Please report privately through GitHub's "Report a vulnerability" on this repository's
Security tab, not in a public issue. Include the model, the firmware and the steps.
