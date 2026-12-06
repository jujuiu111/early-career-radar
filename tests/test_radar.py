from datetime import date, datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from radar.opportunities import canonical_url, eligibility, merge, prepare
from radar.scan import current_records, render, scan
from radar.sources import linked_board, program_snapshot


NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def posting(**overrides):
    return {
        "company": "Example", "title": "Data Science Intern", "location": "New York",
        "url": "https://example.org/jobs/1", "external_id": "example:1",
        "category": "Jobs", "cycle": "Summer 2027", "status": "open", "posted": None,
        "description": "Data science. Undergraduates are encouraged to apply.", "official": True,
        **overrides,
    }


class EligibilityTests(unittest.TestCase):
    def test_years_degrees_and_uncertainty(self):
        for text, expected in [
            ("graduates between May 2027 and December 2028", "Ineligible"),
            ("graduation between December 2027 and 2029", "Confirmed eligible"),
            ("expected graduation date between June 2029 and May 2030", "Ineligible"),
            ("Class of 2029", "Confirmed eligible"),
            ("sophomores may apply", "Confirmed eligible"),
            ("undergraduates are welcome", "Likely eligible"),
            ("Research experience preferred", "Eligibility unclear"),
            ("Graduate students only", "Ineligible"),
            ("Must be a U.S. citizen or permanent resident", "Eligibility unclear"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(eligibility(text, 2029)[0], expected)
        phd = prepare(posting(title="PhD Data Science Intern"), 2029, NOW.date())
        self.assertEqual(phd["eligibility"], "Ineligible")

    def test_unknown_posting_date_and_tracking_parameters(self):
        self.assertIsNone(prepare(posting(), 2029, NOW.date())["posted"])
        self.assertEqual(
            canonical_url("https://example.org/job/?gh_jid=33&utm_campaign=tracking#details"),
            "https://example.org/job?gh_jid=33",
        )


class DeduplicationTests(unittest.TestCase):
    def test_cross_platform_reposts_and_later_cycles(self):
        records = {}
        original = posting(url="https://board.example/jobs/1?utm_source=feed", official=False)
        first = merge(records, prepare(original, 2029, NOW.date()), "feed", NOW.isoformat(), {"example:1"})
        records = json.loads(json.dumps(records))
        duplicate = posting(url="https://example.org/jobs/apply", title="Data Science Internship",
                            external_id="ats:1")
        key = merge(records, prepare(duplicate, 2029, NOW.date()), "ats", NOW.isoformat(), {"ats:1"})
        self.assertEqual(first, key)
        records[first]["application_status"] = "Saved"
        repost = {**duplicate, "external_id": "ats:2", "url": "https://example.org/jobs/repost"}
        self.assertEqual(first, merge(records, prepare(repost, 2029, NOW.date()), "ats", NOW.isoformat(), {"ats:2"}))
        state = {"sources": {
            "feed": {"active": ["example:1"], "success": NOW.isoformat()},
            "ats": {"active": ["ats:2"], "success": NOW.isoformat()},
        }, "records": records}
        self.assertEqual(current_records(state, NOW)[0][0][1]["url"], repost["url"])
        self.assertEqual(records[first]["application_status"], "Saved")
        other_cycle = {**repost, "cycle": "Summer 2028", "external_id": "ats:3"}
        self.assertNotEqual(first, merge(records, prepare(other_cycle, 2029, NOW.date()), "ats", NOW.isoformat(), {"ats:3"}))

    def test_simultaneous_requisitions(self):
        records = {}
        ids = {"example:1", "example:2"}
        for identity in ids:
            row = prepare(posting(external_id=identity, url=f"https://example.org/jobs/{identity}"), 2029, NOW.date())
            merge(records, row, "board", NOW.isoformat(), ids)
        self.assertEqual(len(records), 2)


class ScanTests(unittest.TestCase):
    def test_repeat_failure_closure_and_readme(self):
        config = {
            "boards": [{"kind": "lever", "slug": "example", "company": "Example"}],
            "programs": [], "directories": [], "graduation_year": 2029,
        }
        state = {}
        with patch("radar.scan.board_snapshot", return_value=([posting()], {})):
            scan(state, config, NOW)
            self.assertEqual(len(state["latest"]), 1)
            state = json.loads(json.dumps(state))
            scan(state, config, NOW + timedelta(hours=1))
            self.assertEqual(state["latest"], [])
            self.assertEqual(len(state["records"]), 1)
            self.assertIn("[Data Science Intern](https://example.org/jobs/1)", render(state, NOW))
        with patch("radar.scan.board_snapshot", side_effect=TimeoutError("test timeout")):
            scan(state, config, NOW + timedelta(hours=2))
        self.assertEqual(len(current_records(state, NOW + timedelta(hours=2))[0]), 1)
        self.assertFalse(current_records(state, NOW + timedelta(hours=51))[0])
        with patch("radar.scan.board_snapshot", return_value=([], {})):
            scan(state, config, NOW + timedelta(hours=3))
        self.assertFalse(current_records(state, NOW + timedelta(hours=3))[0])
        self.assertEqual(len(state["records"]), 1)

    def test_program_states_and_deadline(self):
        body = ("The Spring 2027 application opens on January 15, 2027. "
                "The deadline to apply is Monday, January 25th at 12pm noon.")
        source = {"url": "https://example.org/urap", "kind": "urap", "company": "Example",
                  "title": "Undergraduate Research", "location": "Berkeley"}
        with patch("radar.sources.page_allowed", return_value=True), patch("radar.sources.fetch", return_value=(body, {})):
            for day, status in [(1, "upcoming"), (15, "open"), (26, "closed")]:
                record = program_snapshot(source, date(2027, 1, day))
                self.assertEqual(record["status"], status)
                self.assertEqual(record["deadline"], "2027-01-25")

    def test_ats_link_discovery(self):
        self.assertEqual(linked_board("https://jobs.ashbyhq.com/example/123", "Example")["slug"], "example")
        self.assertIsNone(linked_board("https://jobs.ashbyhq.com.example.org/example", "Example"))


class BayAreaFocusTests(unittest.TestCase):
    def test_filters_existing_big_company_and_nonlocal_jobs_but_keeps_research(self):
        config = {"bay_area_max_team_size": 50, "boards": [
            {"kind": "ashby", "slug": "small", "size": 12, "location": "San Francisco, CA"},
            {"kind": "lever", "slug": "big", "size": 90, "location": "Oakland, CA"},
        ]}
        cases = [
            ("ashby:small", "local", "San Mateo, CA", "Jobs"),
            ("ashby:small", "other-city", "New York, NY", "Jobs"),
            ("lever:big", "big", "Oakland, CA", "Jobs"),
            ("program:suli", "research", "U.S. national laboratories", "Research"),
        ]
        state = {"records": {}, "sources": {}}
        for source, identity, location, category in cases:
            row = prepare(posting(external_id=identity, url=f"https://example.org/{identity}",
                                  location=location, category=category, company=identity),
                          2029, NOW.date())
            merge(state["records"], row, source, NOW.isoformat(), {identity})
            info = state["sources"].setdefault(source, {"success": NOW.isoformat(), "active": []})
            info["active"].append(identity)
        active, _ = current_records(state, NOW, config)
        self.assertEqual({row["external_id"] for _, row in active}, {"local", "research"})
        self.assertEqual(len(state["records"]), 4)
