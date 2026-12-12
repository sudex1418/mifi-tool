"""Read and export SMS from the device's content provider.

The shell UID can only read SMS because a platform-signed helper with shared
uid android.uid.shell is installed. This ROM stores `date` in seconds, not
milliseconds, and some rows carry a negative/garbage clock; those are kept
raw and shown as "غير معروف".
"""
from __future__ import annotations

import csv
import datetime
import html
import json
import re
from pathlib import Path

TYPE_AR = {
    1: "وارد",
    2: "صادر",
    3: "مسودة",
    4: "صادر (outbox)",
    5: "فشل الإرسال",
    6: "في قائمة الانتظار",
}

MIN_TS = 946684800      # 2000-01-01
MAX_TS = 4102444800     # 2100-01-01
MS_THRESHOLD = 10 ** 11  # anything bigger is milliseconds

ROW_RE = re.compile(
    r"(?ms)^Row: \d+ _id=(\d+), address=(.*?), date=(-?\d+), "
    r"type=(\d+), read=(\d+), body=(.*?)(?=^Row: |\Z)"
)


def _normalize_ts(raw: int) -> str | None:
    value = raw
    if abs(value) >= MS_THRESHOLD:
        value = value / 1000.0
    if value <= MIN_TS or value >= MAX_TS:
        return None
    try:
        return datetime.datetime.fromtimestamp(value).strftime(
            "%Y-%m-%dT%H:%M:%S"
        )
    except (OverflowError, OSError, ValueError):
        return None


def parse_row(line: str) -> dict | None:
    m = re.match(
        r"(?s)^Row: \d+ _id=(\d+), address=(.*?), date=(-?\d+), "
        r"type=(\d+), read=(\d+), body=(.*)$",
        line.strip("\r\n"),
    )
    if not m:
        return None
    address = m.group(2)
    body = m.group(6)
    if body.endswith("\r\n"):
        body = body[:-2]
    raw = int(m.group(3))
    return {
        "id": int(m.group(1)),
        "address": "" if address == "null" else address,
        "date_raw": raw,
        "date_iso": _normalize_ts(raw),
        "type": int(m.group(4)),
        "read": int(m.group(5)),
        "body": body,
    }


def _parse_all(output: str) -> list[dict]:
    rows = []
    for m in ROW_RE.finditer(output):
        parsed = parse_row(m.group(0))
        if parsed:
            rows.append(parsed)
    return rows


def sort_messages(msgs: list[dict]) -> list[dict]:
    valid = [m for m in msgs if m.get("date_iso")]
    invalid = [m for m in msgs if not m.get("date_iso")]
    valid.sort(key=lambda m: m["date_raw"], reverse=True)
    invalid.sort(key=lambda m: m.get("id", 0), reverse=True)
    return valid + invalid


def list_messages(adb, limit: int | None = None) -> list[dict]:
    out = adb.shell(
        "content query --uri content://sms "
        "--projection _id,address,date,type,read,body",
        timeout=60.0,
    )
    msgs = sort_messages(_parse_all(out))
    if limit is not None:
        msgs = msgs[:limit]
    return msgs


def _display_date(msg: dict) -> str:
    iso = msg.get("date_iso")
    if not iso:
        return "غير معروف"
    return iso.replace("T", " ")[:16]


def export(adb, outdir: Path) -> dict[str, Path]:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    msgs = list_messages(adb)
    rows = []
    for m in msgs:
        row = dict(m)
        row["dt"] = _display_date(m)
        row["type_ar"] = TYPE_AR.get(m["type"], str(m["type"]))
        rows.append(row)

    json_path = outdir / "sms.json"
    json_path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    csv_path = outdir / "sms.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["#", "التاريخ", "الرقم/المرسل", "النوع",
                         "مقروءة", "النص"])
        for n, r in enumerate(rows, 1):
            writer.writerow([n, r["dt"], r["address"], r["type_ar"],
                             "نعم" if r["read"] else "لا", r["body"]])

    trs = []
    for n, r in enumerate(rows, 1):
        trs.append(
            "<tr><td>%d</td><td class='nowrap'>%s</td><td class='addr'>%s</td>"
            "<td>%s</td><td><div class='body'>%s</div></td></tr>" % (
                n, html.escape(r["dt"]), html.escape(r["address"]),
                html.escape(r["type_ar"]),
                html.escape(r["body"]).replace("\n", "<br>"))
        )
    doc = """<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8">
<title>رسائل MiFi</title><style>
body{font-family:Tahoma,"Segoe UI",Arial,sans-serif;background:#f5f6f8;color:#111;margin:24px}
h1{font-size:20px} .meta{color:#666;margin-bottom:16px}
table{border-collapse:collapse;width:100%%;background:#fff;box-shadow:0 1px 4px #0002}
th,td{border-bottom:1px solid #e6e6e6;padding:10px;vertical-align:top;text-align:right}
th{background:#263238;color:#fff;position:sticky;top:0}
tr:hover td{background:#fafafa}
.nowrap{white-space:nowrap;direction:ltr;text-align:right;color:#555;font-size:13px}
.addr{white-space:nowrap;direction:ltr;text-align:right;font-weight:bold}
.body{white-space:normal;line-height:1.7;font-size:15px}
</style></head><body><h1>رسائل الـ MiFi</h1>
<div class="meta">عدد الرسائل: %d — تم التصدير: %s</div>
<table><thead><tr><th>#</th><th>التاريخ</th><th>المرسل</th><th>النوع</th><th>النص</th></tr></thead>
<tbody>%s</tbody></table></body></html>""" % (
        len(rows),
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "".join(trs),
    )
    html_path = outdir / "sms.html"
    html_path.write_text(doc, encoding="utf-8")

    return {"json": json_path, "csv": csv_path, "html": html_path}
