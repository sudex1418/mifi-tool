# Security policy

## Supported versions

The latest `main` branch is supported. This is a local tool, not a hosted
service.

## Design assumptions

- The dashboard has **no authentication** and binds to `127.0.0.1` by default.
  Exposing it to a network without an authenticating proxy is a
  misconfiguration, not a supported deployment.
- The device admin password is stored in `~/.config/mifi_tool/config.json`
  (mode `600`) or supplied through `MIFI_PASS`. It is never logged.
- No telemetry or external network calls are made by the tool itself.
- Reboots are explicit; temporary network changes are journaled and restored.

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting** (Security tab → Report a
vulnerability) instead of a public issue. Include:

- the affected version/commit,
- a minimal reproduction,
- the impact (for example: command injection, credential exposure, unsafe
  default),
- any device/firmware details that matter.

You should get an initial response within a few days. Please do not include
real credentials, serial numbers, or SMS contents in the report.
