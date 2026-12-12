# Design notes

This document describes the architecture and the device behavior the tool
relies on. It was written after probing a real **T-ELEK-4G-412B / TM3-E**
running Android 4.4.4, but unit-specific values (serial numbers, carrier
names, USSD codes, package names, credentials) are deliberately absent.
The README is authoritative for current behavior.

## 1. Goals

- One CLI that covers the useful operations without the fragile stock UI.
- A local bilingual (Arabic/English) dashboard with RTL/LTR switching that
  reuses the same core.
- Robust behavior on a device that reboots itself and whose admin daemon
  sometimes stops answering.
- A safe USSD flow: never leave the modem on 3G without a recovery record.
- JSON output for automation.

## 2. Non-goals

- Sending SMS.
- Root, raw AT access, IMEI changes, flashing, or unlocking.
- Changing the vendor's watchdog/reboot service.
- Wi-Fi repeater / WISP mode (see §10).

## 3. Device behavior

The firmware is Android 4.4.4 with a vendor web admin daemon and a set of
`get*`/`set*` JSON commands.

| Observation | Consequence |
| --- | --- |
| The admin daemon speaks JSON over HTTP on `tcp:8000`; ADB is available over USB. | The tool forwards `tcp:8099 → tcp:8000` and talks to `himiapi/json`. |
| Sessions expire; the daemon may answer with an empty body until reboot. | One re-login is attempted, then a typed `ApiDead` error is reported. |
| LTE has no circuit-switched domain (no IMS/VoLTE on 4.4). | USSD fails instantly on LTE and only works on 3G/2G. |
| The modem exposes its screen through `uiautomator`. | USSD text is read from `uiautomator dump`, not from an API. |
| A vendor service reboots the device when the data probe fails. | Rebooting every ~7–10 minutes without a working bundle is expected; the tool never hides it. |
| The SMS content provider is readable only by a process with a shell-level UID. | SMS requires a platform-signed helper already installed on the device. |

## 4. Architecture

```
mifi/
  config.py   settings (~/.config/mifi_tool/config.json, mode 600) + MIFI_PASS
  adb.py      typed adb wrapper: run/shell/forward/uptime/prop/reboot + discovery
  webapi.py   shared session, flock, login, call(), one retry
  ussd.py     USSD state machine + pending journal + restore
  sms.py      content-provider query, tolerant dates, CSV/HTML/JSON export
  status.py   one cheap state snapshot
  diag.py     doctor checks + journal repair
  cli.py      argparse commands and Arabic errors
  server.py   FastAPI routes
  static/index.html   single-file bilingual dashboard (RTL/LTR)
bin/mifi      no-install entry point
```

The core never imports FastAPI; the server is a thin adapter over the same
functions the CLI calls. Tests exercise the core with fake ADB/API objects.

## 5. Session handling

The vendor daemon is the only writer of its session state, and the tool cannot
assume that a new login keeps old sessions valid. Therefore:

- One session file (`~/.cache/mifi_tool/session.json`, mode 600) is shared by
  every process.
- A file lock (`flock`) serializes session reads/writes across processes.
- A request that gets an empty body, invalid JSON, or a `SessionOut` /
  `SessionTimeout` reply triggers **one** forced re-login and one retry.
- Any other non-ok reply is surfaced with the command name.

The in-process `WebApi` instance caches the session; a concurrent process may
still rotate it, which the retry path absorbs.

## 6. USSD state machine

```
validate code
  └─ if a non-dialog journal exists: restore it first
  └─ if an interactive journal exists: refuse (finish or cancel it first)
read current netmode
write pending {original_netmode, code, dialog_open:false, keep_3g}
set netmode = 2
wait for gsm.network.type ∈ {UMTS, HSPA, HSPAP, HSDPA, EDGE, GPRS}   (≤45 s)
wake screen, send CALL intent tel:<code>%23
poll uiautomator dump for MMI text + Send/Cancel buttons            (≤20 s)
read the last UNSOL_ON_USSD mode from the radio log
if mode == 2: fail
if interactive and not --cancel:
    update pending {dialog_open:true}; leave 3G and the dialog open
else:
    close dialog; restore original netmode; clear journal
```

`ussd reply` reads the pending file, requires an interactive dialog, types the
reply (validated character set), taps Send, reads the next screen, and either
keeps the journal open (another menu) or restores the original network mode.
`ussd cancel` closes the dialog and restores. `doctor --fix` reads the same
journal and restores after a crash or reboot.

Codes are limited to `[*#+0-9]`; replies reject control characters and shell
metacharacters before they reach `adb shell`, which takes a single command
string.

`--keep-3g` is recorded in the journal so an interactive reply can honor it.

## 7. SMS parsing

`content query --uri content://sms --projection _id,address,date,type,read,body`
produces `Row:` lines. The parser keeps the raw timestamp and normalizes:

- Values with `abs(value) >= 10^11` are treated as milliseconds.
- Seconds are the norm on this ROM.
- Timestamps outside 2000-01-01 … 2100-01-01 become `date_iso = null`.
- Invalid dates are shown as "غير معروف" and sorted after valid messages.
- HTML export escapes every field; the dashboard builds rows with
  `textContent`, never `innerHTML`.

## 8. Status and polling

`status.state()` reads ADB properties, uptime, the SMS count, and the network
mode, tolerating an API failure without discarding the ADB half. It is
intentionally read-only and cheap enough for a dashboard poll.

The page polls every 10 seconds, skips a poll if the previous one has not
finished, and pauses polling while a USSD/network action is in flight. This
matters because a dead daemon can make one request take several seconds.

## 9. Dashboard and HTTP API

| Route | Method | Purpose |
| --- | --- | --- |
| `/` | GET | the single-page dashboard |
| `/api/state` | GET | status snapshot |
| `/api/sms` | GET | message list (`limit` 1…1000) |
| `/api/sms/export` | GET | download CSV / HTML / JSON |
| `/api/ussd` | POST | send a code (`code`, `keep_3g`) |
| `/api/ussd/reply` | POST | reply to an open menu |
| `/api/ussd/cancel` | POST | close and restore |
| `/api/net` | POST | set LTE / 3G |
| `/api/wifi` | POST | set hotspot SSID / password |
| `/api/doctor` | GET | run checks (`fix=true` repairs; `lang=en` localizes details) |
| `/api/reboot` | POST | requires `{"confirm": true}` |

The page ships both language dictionaries in its single script and switches
`<html lang/dir>`; no build step or server-side templates. Doctor details come
from the backend, so the page passes its `lang` to `/api/doctor`.

`MifiError` subclasses map to HTTP 503 with `{code, message}`. Validation errors
are 422; bad modes/SSIDs/passwords/reboot-without-confirm are 400.

## 10. Why no Wi-Fi repeater

The firmware was inspected: one `wlan0` in AP mode bridged with `rndis0`, no
second interface, no running client supplicant, no `iw`/`iwconfig`, and
`iptables` is rejected. Enabling a repeater would require root and system
modifications. It is out of scope.

## 11. Security model

- Local-only by default (`127.0.0.1`), no authentication, no telemetry.
- Credentials in a mode-600 file, or `MIFI_PASS` for one run; never logged.
- The dashboard is a control surface: do not expose it without an
  authenticating proxy.
- Reboot is always explicit; temporary changes are journaled and restored.
- The repository never ships signing keys, APKs, credentials, serial numbers,
  carrier names, or USSD codes.

## 12. Testing

`python -m unittest discover -s tests -v` runs the hermetic suite (80+ tests):

- config, ADB wrapper, and device discovery;
- web-api session/lock/retry behavior, including empty bodies and `SessionOut`;
- SMS parsing, date normalization, and all three export formats;
- USSD parsing, mode detection, 3G switch, journal/restore, interactive menus,
  reply/cancel, crash repair, and input validation;
- CLI mappings and exit codes;
- FastAPI routes, validation, and the bilingual page.

No test needs a real device. Live smoke tests were run separately against the
hardware and are not part of CI.

## 13. Extending

Keep the universal rule: no carrier names, USSD codes, serial numbers, or
personal package IDs in the source or default config. Put device- or
carrier-specific behavior behind user input or configuration, and add a test
with a generic fixture.
