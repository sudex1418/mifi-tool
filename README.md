# mifi-tool

[![tests](https://github.com/sudex1418/mifi-tool/actions/workflows/tests.yml/badge.svg)](https://github.com/sudex1418/mifi-tool/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPL%203.0-blue.svg)](LICENSE)

A command-line tool and a local bilingual (Arabic/English) web dashboard for a **T-ELEK-4G-412B**
MiFi (model **TM3-E**, Android 4.4.4), driven over **ADB** and the device's own
HTTP admin API.

It was built for a device whose stock UI is fragile, whose admin daemon stops
answering after a while, and which reboots itself when the SIM has no working
data bundle. The tool makes the useful parts reliable: status, SMS export,
USSD/balance with an automatic 3G fallback, network mode, Wi-Fi hotspot,
APN/device info, diagnostics, and an explicit reboot.

> **No carrier-specific values are hardcoded.** USSD codes are supplied by you,
> the ADB serial is discovered automatically, and nothing is tied to one SIM.

| العربية (RTL) | English (LTR) |
| --- | --- |
| ![Arabic dashboard](docs/dashboard-ar.png) | ![English dashboard](docs/dashboard-en.png) |

## Features

- **Status** — network type, operator, SIM state, uptime, SMS count, and the
  last error, assembled from ADB + the device API.
- **SMS** — list, filter unread, and export to CSV / HTML / JSON. Dates are
  normalized tolerantly (this ROM stores seconds, and some rows are corrupt).
- **USSD / balance** — temporarily switches the modem to 3G, sends your code,
  reads the on-screen dialog, and restores the original network mode. Works
  with one-shot replies and interactive menus (`ussd reply` / `ussd cancel`).
- **Network** — show and set LTE / 3G mode.
- **Wi-Fi hotspot** — show and change the device's own SSID / password
  (clients are disconnected; a warning is printed).
- **APN / device info** — read-only views of the vendor API.
- **Doctor** — checks ADB, the port forward, the admin API, SMS capability,
  the command inventory, and any half-finished network change; `--fix`
  repairs the journaled change.
- **Local dashboard** — a single self-contained page in **Arabic or English**
  (RTL/LTR) with live status, an SMS table with downloads, a USSD box, and
  diagnostics/reboot controls. It follows the browser language on first visit
  and remembers the choice.
- **`--json`** on the commands that matter, for scripting.

## How it works

1. `adb` talks to the device (props, shell, forward, reboot).
2. The vendor admin daemon listens on `tcp:8000`; the tool maintains
   `adb forward tcp:8099 tcp:8000` and speaks JSON to `himiapi/json` with a
   login session.
3. All processes share one session file guarded by `flock`; a stale or empty
   response triggers **one** re-login, then a clear `ApiDead` error.
4. USSD is a journaled state machine: write `pending.json` → set netmode 2 →
   wait for a CS network → send the call intent → read `uiautomator dump` →
   restore the original mode (or keep 3G if asked). If the process dies or the
   device reboots mid-flight, `mifi doctor --fix` restores it.
5. SMS is read through `content query --uri content://sms`; the dashboard is a
   FastAPI app serving one static HTML file (no build step, no CDN).

## Requirements

- Linux or macOS with `adb` on `PATH` (tested on Linux).
- Python **3.10+**.
- The MiFi connected over USB with ADB enabled, and its web admin interface
  available on the device at `tcp:8000`.
- For **SMS reading only**: a platform-signed helper already installed on the
  device that shares `android.uid.shell`. It is **not distributed here**.
  Without it, SMS commands fail with a permission error; everything else works.

> **Why no APK is bundled:** the helper must be signed with a key the device
> trusts. A prebuilt APK would only install on devices with the same platform
> key, cannot be audited, and would mean shipping a privileged binary. This
> project ships source only; install your own helper build if your device
> allows it. The repository also never ships signing keys.

## Quick start

```bash
git clone https://github.com/sudex1418/mifi-tool.git
cd mifi-tool
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

python3 bin/mifi config set --pass '<device-admin-password>'
python3 bin/mifi doctor
python3 bin/mifi status
python3 bin/mifi serve          # http://127.0.0.1:8765
```

Or install it as a package and use the `mifi` entry point:

```bash
pip install -e .
mifi status
```

The serial is discovered from `adb devices`. If several devices are attached,
pin one once:

```bash
mifi config set --serial <serial>
```

## CLI

```text
mifi status [--json]
mifi sms list [--limit N] [--unread] [--json]
mifi sms export [--dir DIR]                 # CSV + HTML + JSON

mifi ussd send '<code>' [--keep-3g] [--cancel] [--json]
mifi ussd reply '<text>'                    # finish an open interactive menu
mifi ussd cancel                            # close it and restore the network

mifi net show
mifi net set lte|3g

mifi wifi show
mifi wifi set '<ssid>' '<password>'         # 8–32 character password

mifi apn show
mifi device info
mifi device reboot --yes

mifi doctor [--fix] [--json]
mifi serve [--port 8765] [--host 127.0.0.1]
mifi config set [--pass P] [--user U] [--serial S]
```

Examples:

```bash
mifi ussd send '*100#'                 # use your carrier's balance code
mifi ussd send '*100#' --keep-3g       # leave the modem on 3G
mifi ussd reply 1                      # choose option 1 in an open menu
mifi doctor --fix                      # repair a pending network change
mifi sms export --dir ./export
```

## Dashboard

```bash
mifi serve
# open http://127.0.0.1:8765
```

The page is bilingual: status cards, an SMS tab with downloads, a USSD panel
with the 3G warning and a reply box, and a diagnostics tab with "fix" and a
double-confirmed reboot. Use the **English / العربية** button in the header to
switch language and direction (LTR/RTL); the choice is stored in the browser.
It polls `/api/state` every 10 seconds and never stacks polls while the device
is busy or a request is still running.

## Configuration and security

- Settings live in `~/.config/mifi_tool/config.json` (mode `600`).
- `MIFI_PASS` overrides the stored password for a single run.
- The dashboard has **no authentication** and binds to `127.0.0.1` by default.
  Do not expose it to a network. If you use `--host`, put a real
  authenticating proxy in front of it.
- The admin password is sent to the device over the USB-forwarded HTTP channel,
  exactly like the stock web UI does.
- No telemetry, no cloud calls, no data leaves the machine.

## Known limitations

- **USSD works only on 3G/2G.** On LTE the modem fails immediately with
  `UNSOL_ON_USSD 2` because Android 4.4 has no IMS/VoLTE. The tool switches to
  3G and restores LTE automatically (or keeps 3G with `--keep-3g`).
- **The device reboots itself every ~7–10 minutes** when the SIM has no working
  data bundle; a vendor service broadcasts `ACTION_REBOOT`. The tool does not
  hide or disable that.
- **The vendor daemon can stop answering** (empty bodies) until the device is
  rebooted. The tool reports a clear error and suggests a reboot; it never
  reboots on its own.
- **No Wi-Fi repeater / WISP mode.** The firmware exposes a single `wlan0` in AP
  mode on `bridge1`, with no client supplicant, no `iw`/`iwconfig`, and no root;
  enabling it would require modifying the system.
- **No SMS sending**, no root/AT access, no IMEI or password changes.
- Tested on the T-ELEK-4G-412B (TM3-E) firmware described above. Other
  `himi`-based MiFi devices may work, but are untested.

## Troubleshooting

```bash
mifi doctor            # what is wrong?
mifi doctor --fix      # repair a journaled network change
mifi status --json     # machine-readable snapshot
```

- `API: empty response` → the vendor daemon is down; reboot the device.
- `no device` → check the USB cable and `adb devices`.
- `multiple devices` → `mifi config set --serial <serial>`.
- USSD times out → the modem did not reach 3G; try again or check signal.

## Development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The suite (80+ tests) is hermetic: it uses recorded API/SMS/USSD fixtures and
fake ADB objects, so no device is needed. See [CONTRIBUTING.md](CONTRIBUTING.md)
and [docs/DESIGN.md](docs/DESIGN.md).

## License

Copyright (C) 2026 Saeed Habib.

This program is free software: you can redistribute it and/or modify it under
the terms of the **GNU General Public License v3.0** as published by the Free
Software Foundation. It is distributed **without any warranty**. See
[LICENSE](LICENSE).

Unofficial project; not affiliated with T-ELEK or any carrier. Use at your own
risk: switching network modes briefly drops connectivity.

## العربية

أداة سطر أوامر ولوحة ويب محلية ثنائية اللغة (عربية/إنجليزية) لإدارة راوتر **T-ELEK-4G-412B**
(الموديل **TM3-E**، Android 4.4.4) عبر ADB وخادم الويب الداخلي.

**المزايا:** الحالة، قراءة/تصدير الرسائل، USSD والرصيد مع تحويل تلقائي إلى 3G
وعودة LTE، وضع الشبكة، نقطة اتصال الواي فاي، APN، التشخيص والإصلاح، وإعادة
تشغيل صريحة.

اللوحة تفتح بلغة المتصفح؛ زر **English / العربية** في أعلى الصفحة يبدّل اللغة
والاتجاه (RTL/LTR) ويتذكّر اختيارك.

**البدء السريع:**

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python3 bin/mifi config set --pass '<كلمة-مرور-الإدارة>'
python3 bin/mifi doctor
python3 bin/mifi status
python3 bin/mifi serve      # http://127.0.0.1:8765
```

**أمثلة:**

```bash
python3 bin/mifi ussd send '<كود-المشغّل>'
python3 bin/mifi ussd reply 1
python3 bin/mifi ussd cancel
python3 bin/mifi sms export --dir ./export
python3 bin/mifi doctor --fix
```

**مهم:** USSD يعمل على 3G/2G فقط؛ الأداة تحوّل مؤقتاً ثم تعيد LTE. الجهاز
يعيد تشغيل نفسه كل ~7–10 دقائق إذا لم توجد باقة إنترنت فعّالة، وخادمه قد يتوقف
حتى إعادة التشغيل. لا يوجد مكرر واي فاي، ولا إرسال SMS، ولا روت/AT. اللوحة
محلية بلا مصادقة — لا تعرّضها للشبكة. رخصة GPL-3.0.
