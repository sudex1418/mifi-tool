import tempfile
import unittest
from pathlib import Path

from mifi.sms import (
    TYPE_AR,
    export,
    list_messages,
    parse_row,
    sort_messages,
)


class SmsParseTest(unittest.TestCase):
    def test_parse_row_normal(self):
        row = ("Row: 0 _id=7, address=+249912345678, date=1765400000000, "
               "type=1, read=1, body=hi")
        m = parse_row(row)
        self.assertEqual(m["id"], 7)
        self.assertEqual(m["address"], "+249912345678")
        self.assertTrue(m["date_iso"])
        self.assertEqual(m["date_raw"], 1765400000000)

    def test_parse_row_seconds_date_is_valid(self):
        m = parse_row(
            "Row: 0 _id=54, address=Operator, date=1511775169, type=1, read=1, body=x"
        )
        self.assertEqual(m["date_iso"][:4], "2017")

    def test_parse_row_negative_date(self):
        m = parse_row(
            "Row: 0 _id=9, address=null, date=-1234, type=1, read=0, body=x"
        )
        self.assertIsNone(m["date_iso"])
        self.assertEqual(m["date_raw"], -1234)
        self.assertEqual(m["address"], "")

    def test_parse_row_multiline_body(self):
        m = parse_row(
            "Row: 0 _id=3, address=A, date=1511775169, type=1, read=1, "
            "body=line1\nline2"
        )
        self.assertEqual(m["body"], "line1\nline2")

    def test_bad_row_returns_none(self):
        self.assertIsNone(parse_row("garbage"))

    def test_sorted_with_invalid_last(self):
        msgs = [
            {"id": 1, "date_raw": -5, "date_iso": None},
            {"id": 2, "date_raw": 1765400000000, "date_iso": "2026-01-01T00:00:00"},
            {"id": 3, "date_raw": 1511775169, "date_iso": "2017-11-27T11:32:49"},
        ]
        self.assertEqual([m["id"] for m in sort_messages(msgs)], [2, 3, 1])


class FakeAdb:
    def __init__(self, out):
        self.out = out

    def shell(self, cmd, timeout=20.0):
        return self.out


class SmsListExportTest(unittest.TestCase):
    def test_list_messages_parses_rows_and_limit(self):
        out = (
            "Row: 0 _id=1, address=A, date=1511775169, type=1, read=1, body=one\n"
            "Row: 1 _id=2, address=B, date=1454947293, type=1, read=1, body=two\n"
        )
        msgs = list_messages(FakeAdb(out), limit=1)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["id"], 1)

    def test_export_writes_three_files(self):
        out = (
            "Row: 0 _id=1, address=A, date=1511775169, type=1, read=1, body=one\n"
            "Row: 1 _id=2, address=null, date=-5, type=2, read=0, body=two\n"
        )
        with tempfile.TemporaryDirectory() as d:
            paths = export(FakeAdb(out), Path(d))
            self.assertEqual({p.name for p in paths.values()},
                             {"sms.json", "sms.csv", "sms.html"})
            for p in paths.values():
                self.assertTrue(p.exists())
            html = paths["html"].read_text(encoding="utf-8")
            self.assertIn("غير معروف", html)
            self.assertIn('dir="rtl"', html)

    def test_type_labels_are_arabic(self):
        self.assertEqual(TYPE_AR[1], "وارد")


if __name__ == "__main__":
    unittest.main()
