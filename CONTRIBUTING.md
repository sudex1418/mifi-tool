# Contributing

Thanks for taking a look. This is a small, hardware-adjacent project, so a few
rules matter more than usual.

## Ground rules

- **Keep it universal.** Do not add carrier names, USSD codes, device serial
  numbers, APNs, or personal package IDs to the source, tests, README, or
  default configuration. Device-specific behavior belongs behind user input or
  configuration; tests must use generic fixtures.
- **Never commit signing keys, APKs, `*.dex`, `CERT.*`, credentials, exports,
  or session files.** They are in `.gitignore`; keep it that way.
- **Arabic user-facing text** is fine and encouraged; code comments and commit
  messages should be in English. Dashboard strings live in the `ar` and `en`
  dictionaries in `mifi/static/index.html` — keep both in sync.
- **No sending SMS, no root/AT, no IMEI changes.** Those are out of scope.

## Development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The suite is hermetic. If you add a route or a command, add a test for the
validation and the happy path. If you touch USSD, test the journal path:
a crash must leave `pending.json`, and `doctor --fix` must restore it.

## Pull requests

- Keep changes focused; one behavior per PR.
- Run the full suite and the JS syntax check if you edit the dashboard:
  extract the `<script>` block and run `node --check`.
- Update `README.md` and `docs/DESIGN.md` when behavior changes.
- Describe the device/firmware you tested on, and whether the change is
  generic or model-specific.

## Security

Please report security issues privately via GitHub Security Advisories rather
than a public issue. See [SECURITY.md](SECURITY.md).
