import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "evidence"))
import bladez_evidence as be  # noqa: E402

TODAY = dt.date(2026, 12, 9)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "issue.md").write_text(
            "Twelve venue licences were filed in north Perth. Most cafes should start with rosters. "
            "Email still works. We shipped the Hohm flow in 3 weeks.\n")
        (self.dir / "sources").mkdir()
        (self.dir / "sources" / "licences.html").write_text(
            "<html><body><p>There were <b>12 new&nbsp;licences</b> filed — mostly small bars.</p>"
            "<script>var x='hidden quote';</script></body></html>")
        self.rev = be.file_rev(self.dir / "issue.md")

    def tearDown(self):
        self.tmp.cleanup()

    def claim(self, **kw):
        base = {"id": "c1", "text": "Twelve venue licences were filed in north Perth", "type": "fact",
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


class LedgerCase(Base):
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
        self.write(self.claim(), self.claim(id="c2", type="opinion", source="", quote="", text="Most cafes should start with rosters"),
                   self.claim(id="c3", type="common", source="", quote="", text="Email still works"))
        code, g = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(g["namedScores"]["exempt"], 2.0)

    def test_first_hand_record_counts(self):
        self.write(self.claim(type="first_hand", source="record:pr/270", quote="", retrieved_at=None,
                              text="We shipped the Hohm flow in 3 weeks"))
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
        (self.dir / "issue.md").write_text("<script>alert(1)</script>")
        self.write(self.claim(text="<script>alert(1)</script>", output_rev=be.file_rev(self.dir / "issue.md")))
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

    # --- review fixes (PR #9) ---
    def test_cannot_cite_own_output(self):
        self.write(self.claim(source="issue.md", quote="Twelve venue licences were filed"))
        self.assertEqual(self.status(self.run_check()[1]), "unverified")

    def test_cannot_cite_ledger(self):
        self.write(self.claim(source="evidence.jsonl", quote="Twelve venue licences were filed"))
        self.assertEqual(self.status(self.run_check()[1]), "unverified")

    def test_local_source_must_be_in_sources_folder(self):
        (self.dir / "loose.txt").write_text("12 new licences filed - mostly small bars")
        self.write(self.claim(source="loose.txt"))
        self.assertEqual(self.status(self.run_check(output="issue.md")[1]), "unverified")

    def test_claim_text_must_be_in_output(self):
        self.write(self.claim(text="Something the output never says"))
        g = self.run_check()[1]
        self.assertIn("not found in the output", g["componentResults"][0]["reason"])

    def test_junk_scheme_is_not_a_record(self):
        for src in ("file:///etc/passwd", "javascript:alert(1)", "x:y"):
            self.write(self.claim(type="first_hand", source=src, quote="", text="We shipped the Hohm flow in 3 weeks"))
            self.assertEqual(self.status(self.run_check()[1]), "unverified", src)

    def test_first_hand_readable_source_needs_quote(self):
        self.write(self.claim(type="first_hand", quote="", text="We shipped the Hohm flow in 3 weeks"))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_unknown_lane_is_held(self):
        self.write(self.claim(lane="lead-signals"))
        self.assertIn("unknown lane", self.run_check()[1]["componentResults"][0]["reason"])

    def test_own_records_does_not_exempt_outside_url(self):
        self.write(self.claim(lane="own-records", source="https://example.org/x", retrieved_at="2020-01-01"))
        self.assertIn("days old", self.run_check(offline=True)[1]["componentResults"][0]["reason"])

    def test_short_quote_is_held(self):
        self.write(self.claim(quote="12"))
        self.assertIn("too short", self.run_check()[1]["componentResults"][0]["reason"])

    def test_quote_cannot_span_blocks(self):
        (self.dir / "sources" / "two.html").write_text("<p>The count was 12</p><p>new licences in Perth</p>")
        self.write(self.claim(source="sources/two.html", quote="was 12 new licences"))
        self.assertEqual(self.status(self.run_check()[1]), "held")

    def test_wrong_field_types_exit_2(self):
        for bad in ({"retrieved_at": 20261208}, {"source": ["x"]}, {"quote": 5}):
            self.write(self.claim(**bad))
            self.assertEqual(self.run_check()[0], 2, bad)

    def test_invalid_utf8_exits_2(self):
        (self.dir / "evidence.jsonl").write_bytes(b"\xff\xfe{bad")
        self.assertEqual(self.run_check()[0], 2)

    def test_bom_is_accepted(self):
        (self.dir / "evidence.jsonl").write_text("\ufeff" + json.dumps(self.claim()))
        self.assertEqual(self.run_check()[0], 0)

    def test_nul_in_path_is_unverified_not_crash(self):
        self.write(self.claim(source="sources/a\u0000b"))
        self.assertEqual(self.status(self.run_check()[1]), "unverified")

    def test_view_symlink_is_replaced_not_followed(self):
        with tempfile.TemporaryDirectory() as other:
            target = Path(other) / "precious.txt"
            target.write_text("keep me")
            (self.dir / "evidence.html").symlink_to(target)
            self.write(self.claim())
            self.run_check(output="issue.md")
            self.assertEqual(target.read_text(), "keep me")
            self.assertFalse((self.dir / "evidence.html").is_symlink())

    def test_exempt_with_number_is_flagged(self):
        (self.dir / "issue.md").write_text("Most venues grew 11% this year.\n")
        rev = be.file_rev(self.dir / "issue.md")
        self.write(self.claim(type="common", source="", quote="", text="Most venues grew 11% this year", output_rev=rev))
        self.assertIn("has a number", self.run_check()[1]["componentResults"][0]["reason"])

    def test_malformed_record_is_unverified(self):
        for src in ("record:", "record:junk", "record: x/y"):
            self.write(self.claim(type="first_hand", source=src, quote="", text="We shipped the Hohm flow in 3 weeks"))
            self.assertEqual(self.status(self.run_check()[1]), "unverified", src)

    def test_tiny_claim_text_is_held(self):
        self.write(self.claim(text="a"))
        self.assertIn("too short", self.run_check()[1]["componentResults"][0]["reason"])

    def test_rev_subcommand(self):
        self.assertEqual(be.main(["rev", str(self.dir / "issue.md")]), 0)


class FetchCase(Base):
    def setUp(self):
        super().setUp()
        import http.server, threading
        page = b"<html><body><p>There were 12 new licences filed - mostly small bars.</p></body></html>"

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/redirect-file":
                    self.send_response(302); self.send_header("Location", "file:///etc/passwd"); self.end_headers(); return
                if self.path == "/big":
                    self.send_response(200); self.send_header("Content-Type", "text/plain"); self.end_headers()
                    self.wfile.write(b"x" * (be.MAX_SOURCE_BYTES + 10)); return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=bogus-charset")
                self.end_headers(); self.wfile.write(page)
            def log_message(self, *a): pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); super().tearDown()

    def test_private_host_blocked_by_default(self):
        self.write(self.claim(source=self.base + "/ok"))
        g = self.run_check()[1]
        self.assertIn("private", g["componentResults"][0]["reason"])

    def test_fetch_ok_with_bogus_charset(self):
        self.write(self.claim(source=self.base + "/ok"))
        self.assertEqual(self.run_check(allow_private_network=True)[0], 0)

    def test_redirect_to_file_is_unverified(self):
        self.write(self.claim(source=self.base + "/redirect-file"))
        self.assertEqual(self.status(self.run_check(allow_private_network=True)[1]), "unverified")

    def test_oversized_source_is_unverified(self):
        self.write(self.claim(source=self.base + "/big"))
        self.assertEqual(self.status(self.run_check(allow_private_network=True)[1]), "unverified")


if __name__ == "__main__":
    unittest.main()
