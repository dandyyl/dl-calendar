import sys
import unittest
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import generate_ics as calendar


class CalendarTests(unittest.TestCase):
    def test_public_fitness_feed_hides_notion_details(self):
        url = "https://www.notion.so/" + "training-" * 20
        session = dict(date="2026-11-30", dur=30, week="", kind="A",
                       ex=[], sets="", ecc="", rir="", wheel="", url=url,
                       title="测试", uid="fitness-event")
        result = calendar.build_ics([session], (20, 30), 60)
        self.assertEqual(calendar.verify(result), (1, 2, []))
        self.assertNotIn(url, result)
        self.assertNotIn("URL:", result)
        self.assertNotIn("CATEGORIES:", result)
        self.assertNotIn("X-WR-CALDESC:", result)
        self.assertNotIn("测试", result)
        self.assertEqual(result.count("DESCRIPTION:"), 2)
        self.assertIn("SUMMARY:日程", result)
        self.assertIn("DTSTART:20261130T123000Z", result)
        self.assertIn("DTEND:20261130T130000Z", result)
        self.assertIn("TRIGGER:PT0M", result)
        self.assertIn("TRIGGER;RELATED=START:PT90M", result)
        self.assertIn("UID:fitness-event-fitness-workout", result)

    def test_generic_dates_and_stable_output(self):
        schema = {"When": {"type": "date"}, "Subject": {"type": "title"}}
        pages = []
        for suffix, start, end in [
            ("all", "2026-11-30", "2026-12-02"),
            ("timed", "2026-11-30T20:30:00+08:00", "2026-11-30T21:15:00+08:00"),
        ]:
            pages.append({
                "id": suffix, "last_edited_time": "2026-11-29T00:00:00Z",
                "properties": {"When": {"date": {"start": start, "end": end}},
                               "Subject": {"title": [{"plain_text": "会议,测试"}]}},
            })
        first = calendar.build_generic_ics(pages, schema, "测试", "", "", timezone.utc)
        second = calendar.build_generic_ics(list(reversed(pages)), schema, "测试", "", "", timezone.utc)
        self.assertEqual(first, second)
        self.assertEqual(calendar.verify(first, alarms_per_event=0, allow_empty=True), (2, 0, []))
        self.assertIn("DTSTART;VALUE=DATE:20261130", first)
        self.assertIn("DTEND;VALUE=DATE:20261203", first)
        self.assertIn("DTSTART:20261130T123000Z", first)
        self.assertIn("DTEND:20261130T131500Z", first)
        self.assertIn(r"SUMMARY:会议\,测试", first)
        empty = calendar.build_generic_ics([], schema, "测试", "", "", timezone.utc)
        self.assertEqual(calendar.verify(empty, alarms_per_event=0, allow_empty=True), (0, 0, []))
        self.assertIn("BEGIN:VTIMEZONE", empty)
        with self.assertRaisesRegex(ValueError, "CALENDAR_DATE_PROPERTY"):
            calendar.build_generic_ics([], schema, "测试", "Missing", "", timezone.utc)

    def test_query_paginates_and_skips_archived_rows(self):
        with patch.object(calendar, "notion_request", side_effect=[
            {"results": [{"object": "page", "id": "first"}],
             "has_more": True, "next_cursor": "next"},
            {"results": [{"object": "page", "id": "second"},
                         {"object": "page", "id": "deleted", "in_trash": True}],
             "has_more": False},
        ]) as request:
            pages = calendar.notion_query("/data_sources/example/query", "test",
                                          calendar.DATA_SOURCE_VERSION)
        self.assertEqual([page["id"] for page in pages], ["first", "second"])
        self.assertEqual(request.call_args.args[-1]["start_cursor"], "next")
