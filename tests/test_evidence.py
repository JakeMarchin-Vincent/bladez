import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "evidence"))
import bladez_evidence as be  # noqa: E402

TODAY = dt.date(2026, 12, 9)


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "issue.md").write_text("Twelve venue licences were filed in north Perth.\n")
        (self.dir / "sources").mkdir()
        (self.dir / "sources" / "licences.html").write_text(
            "<html><body><p>There were <b>12 new&nbsp;licences</b> filed — mostly small bars.</p>"
            "<script>var x='hidden quote';</script></body></html>")
        self.rev = be.file_rev(self.dir / "issue.md")

    def tearDown(self):
        self.tmp.cleanup()

    def claim(self, **kw):
        base = {"id": "c1", "text": "Twelve venue licences were filed.", "type": "fact",
                "source": "sources/licences.html", "retrieved_at": "2026-12-08",
                "quote": "12 new licences filed - mostly small bars", "output_rev": self.rev,
                "lane": "market-stat"}
        base.update(kw)
        return base

    def write(self, *claims, raw=None):
        text = raw if raw is not None else "\n".join(json.dumps(c) for c in claims)
        (self.dir / "evidence.jsonl").write_text(text)

    def run_check(self, **kw):
        return be.check(self.dir, now=TODAY, **kw)

    def status(self, grading, i=0):
        return grading["componentResults"][i]["reason"].split(": ", 1)[1].split(" ")[0]

    def test_good_claim_is_sourced(self):
        self.write(self.claim())
        code, g = self.run_check()
        self.assertEqual(code, 0)
        self.assertTrue(g["pass"])
        self.assertEqual(g["score"], 1.0)
        self.assertTrue((self.dir / "evidence.html").is_file())

    def test_missing_source_is_held(self):
        self.write(self.claim(source=""))
        code, g = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(self.status(g), "held")

    def test_missing_quote_is_held(self):
        self.write(self.claim(quote=""))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_wrong_quote_is_held(self):
        self.write(self.claim(quote="11% of venues"))
        code, g = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("quote not found", g["componentResults"][0]["reason"])

    def test_script_text_does_not_count(self):
        self.write(self.claim(quote="hidden quote"))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_stale_source_is_held(self):
        self.write(self.claim(lane="lead-signal", retrieved_at="2026-10-01"))
        code, g = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("days old", g["componentResults"][0]["reason"])

    def test_future_date_is_held(self):
        self.write(self.claim(retrieved_at="2027-01-01"))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_hash_mismatch_is_held(self):
        self.write(self.claim(output_rev="sha256:" + "0" * 64))
        code, g = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("different version", g["componentResults"][0]["reason"])

    def test_edited_output_breaks_version_lock(self):
        self.write(self.claim())
        (self.dir / "issue.md").write_text("Edited after approval.\n")
        self.assertEqual(self.run_check()[0], 1)

    def test_offline_url_is_unverified_never_sourced(self):
        self.write(self.claim(source="https://example.org/licences"))
        code, g = self.run_check(offline=True)
        self.assertEqual(code, 1)
        self.assertEqual(self.status(g), "unverified")

    def test_opinion_and_common_are_exempt(self):
        self.write(self.claim(), self.claim(id="c2", type="opinion", source="", quote=""),
                   self.claim(id="c3", type="common", source="", quote=""))
        code, g = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(g["namedScores"]["exempt"], 2.0)

    def test_first_hand_record_counts(self):
        self.write(self.claim(type="first_hand", source="record:pr/270", quote="", retrieved_at=None))
        self.assertEqual(self.run_check()[0], 0)

    def test_local_source_outside_folder_is_unverified(self):
        self.write(self.claim(source="../../etc/passwd"))
        self.assertEqual(self.status(self.run_check()[1]), "unverified")

    def test_sources_root_allows_extra_folder(self):
        with tempfile.TemporaryDirectory() as other:
            (Path(other) / "note.txt").write_text("12 new licences filed - mostly small bars")
            self.write(self.claim(source=str(Path(other) / "note.txt")))
            self.assertEqual(self.run_check(sources_root=[other])[0], 0)

    def test_invalid_json_exits_2(self):
        self.write(raw="{not json")
        self.assertEqual(self.run_check()[0], 2)

    def test_bad_type_exits_2(self):
        self.write(self.claim(type="rumour"))
        self.assertEqual(self.run_check()[0], 2)

    def test_duplicate_id_exits_2(self):
        self.write(self.claim(), self.claim())
        self.assertEqual(self.run_check()[0], 2)

    def test_ambiguous_output_exits_2_unless_given(self):
        (self.dir / "issue.html").write_text("<p>x</p>")
        self.write(self.claim())
        self.assertEqual(self.run_check()[0], 2)
        self.assertEqual(self.run_check(output="issue.md")[0], 0)

    def test_html_view_escapes_text(self):
        self.write(self.claim(text="<script>alert(1)</script>"))
        self.run_check()
        page = (self.dir / "evidence.html").read_text()
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)

    def test_author_status_is_ignored(self):
        self.write(self.claim(source="", status="sourced"))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_cli_exit_code(self):
        self.write(self.claim(quote="11%"))
        code = be.main(["check", str(self.dir), "--now", "2026-12-09"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
