#!/usr/bin/env python3
"""Bladez evidence ledger checker (v0.1). Standard library only.

Usage: python3 bladez_evidence.py check <dir> [--offline] [--output FILE]
                                         [--now YYYY-MM-DD] [--sources-root DIR]
Exit: 0 all fact/first-hand claims sourced, 1 something held/unverified, 2 invalid ledger.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

LEDGER = "evidence.jsonl"
VIEW = "evidence.html"
TYPES = {"fact", "first_hand", "opinion", "common"}
REQUIRED = ("id", "text", "type", "output_rev")
FRESHNESS_DAYS = {"lead-signal": 30, "market-stat": 365, "own-records": None}
DEFAULT_FRESHNESS = 365
MAX_FETCH_BYTES = 2_000_000
FETCH_TIMEOUT = 15
REV_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class LedgerError(Exception):
    pass


def normalise(text: str) -> str:
    text = html.unescape(text)
    text = (text.replace("‘", "'").replace("’", "'")
                .replace("“", '"').replace("”", '"')
                .replace("–", "-").replace("—", "-").replace(" ", " "))
    return re.sub(r"\s+", " ", text).strip().casefold()


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    return re.sub(r"(?s)<[^>]+>", " ", text)


def file_rev(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def load_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        raise LedgerError(f"no {LEDGER} in {path.parent}")
    claims, seen = [], set()
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            claim = json.loads(line)
        except json.JSONDecodeError as e:
            raise LedgerError(f"line {n}: not valid JSON ({e.msg})") from None
        if not isinstance(claim, dict):
            raise LedgerError(f"line {n}: must be a JSON object")
        for key in REQUIRED:
            if not isinstance(claim.get(key), str) or not claim[key].strip():
                raise LedgerError(f"line {n}: missing '{key}'")
        if claim["type"] not in TYPES:
            raise LedgerError(f"line {n}: type must be one of {sorted(TYPES)}")
        if not REV_RE.match(claim["output_rev"]):
            raise LedgerError(f"line {n}: output_rev must be sha256:<64 hex>")
        if claim["id"] in seen:
            raise LedgerError(f"line {n}: duplicate id '{claim['id']}'")
        seen.add(claim["id"])
        claims.append(claim)
    if not claims:
        raise LedgerError("ledger has no claims")
    return claims


def find_output(folder: Path, given: str | None) -> Path:
    if given:
        out = Path(given)
        out = out if out.is_absolute() else folder / out
        if not out.is_file():
            raise LedgerError(f"output file not found: {given}")
        return out
    files = [p for p in folder.iterdir()
             if p.is_file() and p.name not in (LEDGER, VIEW) and not p.name.startswith(".")]
    if len(files) != 1:
        raise LedgerError("cannot tell which file the ledger belongs to; pass --output")
    return files[0]


class Sources:
    def __init__(self, folder: Path, roots: list[Path], offline: bool):
        self.folder = folder.resolve()
        self.roots = [self.folder] + [r.resolve() for r in roots]
        self.offline = offline
        self.cache: dict[str, tuple[str | None, str]] = {}

    def read(self, source: str) -> tuple[str | None, str]:
        """Return (text, note). text is None when the source cannot be read."""
        if source not in self.cache:
            self.cache[source] = self._read(source)
        return self.cache[source]

    def _read(self, source: str) -> tuple[str | None, str]:
        if source.startswith(("http://", "https://")):
            if self.offline:
                return None, "offline"
            req = urllib.request.Request(source, headers={"User-Agent": "bladez-evidence/0.1"})
            try:
                with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                    body = resp.read(MAX_FETCH_BYTES + 1)
                    charset = resp.headers.get_content_charset() or "utf-8"
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
                return None, f"fetch failed: {getattr(e, 'reason', e)}"
            if len(body) > MAX_FETCH_BYTES:
                return None, "source too large"
            return strip_html(body.decode(charset, errors="replace")), "fetched"
        if re.match(r"^[a-z][a-z0-9+.-]*:", source):
            return None, "record id (not readable here)"
        path = Path(source)
        path = (path if path.is_absolute() else self.folder / path).resolve()
        if not any(path == r or r in path.parents for r in self.roots):
            return None, "local source outside allowed folders"
        if not path.is_file():
            return None, "local source missing"
        text = path.read_text(encoding="utf-8", errors="replace")
        return (strip_html(text) if path.suffix.lower() in (".html", ".htm") else text), "read"


def freshness_limit(lane: str | None) -> int | None:
    return FRESHNESS_DAYS.get(lane or "", DEFAULT_FRESHNESS)


def check_claim(claim: dict, rev: str, sources: Sources, today: dt.date) -> dict:
    ctype = claim["type"]
    result = {"id": claim["id"], "text": claim["text"], "type": ctype,
              "source": claim.get("source", ""), "quote": claim.get("quote", "")}
    if ctype in ("opinion", "common"):
        return {**result, "status": "exempt", "reason": "no source needed"}
    if claim["output_rev"] != rev:
        return {**result, "status": "held", "reason": "written for a different version of the output"}
    source = (claim.get("source") or "").strip()
    quote = (claim.get("quote") or "").strip()
    if not source:
        return {**result, "status": "held", "reason": "no source"}
    if ctype == "fact" and not quote:
        return {**result, "status": "held", "reason": "no quote"}

    limit = freshness_limit(claim.get("lane"))
    if limit is not None and ctype == "fact":
        raw = claim.get("retrieved_at")
        try:
            when = dt.date.fromisoformat(raw) if raw else None
        except ValueError:
            when = None
        if when is None:
            return {**result, "status": "held", "reason": "no valid retrieved_at date"}
        if when > today:
            return {**result, "status": "held", "reason": "retrieved_at is in the future"}
        age = (today - when).days
        if age > limit:
            return {**result, "status": "held", "reason": f"source is {age} days old (limit {limit})"}

    text, note = sources.read(source)
    if text is None:
        if ctype == "first_hand" and note.startswith("record id"):
            return {**result, "status": "sourced", "reason": "first-hand, cites own record"}
        return {**result, "status": "unverified", "reason": note}
    if not quote:  # first_hand with a readable source but no quote
        return {**result, "status": "sourced", "reason": "first-hand record found"}
    if normalise(quote) in normalise(text):
        return {**result, "status": "sourced", "reason": "quote found in source"}
    return {**result, "status": "held", "reason": "quote not found in source"}


def grade(results: list[dict], output_name: str) -> dict:
    counts = {s: sum(r["status"] == s for r in results)
              for s in ("sourced", "held", "unverified", "exempt")}
    needed = len(results) - counts["exempt"]
    passed = counts["held"] == 0 and counts["unverified"] == 0
    score = 1.0 if needed == 0 else counts["sourced"] / needed
    if passed:
        reason = f"all {needed} checkable claims in {output_name} are sourced"
    else:
        reason = (f"{counts['held']} held and {counts['unverified']} unverified "
                  f"of {needed} checkable claims in {output_name}")
    return {
        "pass": passed,
        "score": round(score, 4),
        "reason": reason,
        "namedScores": {k: float(v) for k, v in counts.items()},
        "componentResults": [
            {"pass": r["status"] in ("sourced", "exempt"),
             "score": 1.0 if r["status"] in ("sourced", "exempt") else 0.0,
             "reason": f"{r['id']}: {r['status']} ({r['reason']})"}
            for r in results
        ],
    }


MARK = {"sourced": "Sourced", "held": "Held", "unverified": "Unverified", "exempt": "Exempt"}


def render_html(results: list[dict], grading: dict, output_name: str, rev: str) -> str:
    e = html.escape
    rows = []
    for r in results:
        src = r["source"]
        link = (f'<a href="{e(src)}" rel="noopener noreferrer">{e(src)}</a>'
                if src.startswith(("http://", "https://")) else e(src))
        quote = f'<blockquote>{e(r["quote"])}</blockquote>' if r["quote"] else ""
        rows.append(
            f'<li class="c {r["status"]}"><p class="s">{MARK[r["status"]]}'
            f'<span>{e(r["reason"])}</span></p><p class="t">{e(r["text"])}</p>'
            f'{quote}<p class="src">{link}</p></li>')
    n = grading["namedScores"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Evidence · {e(output_name)}</title>
<style>
:root{{--ink:#1d211f;--mute:#5f6661;--line:#d9d5ca;--bg:#f4f1ea;--ok:#1f6b4f;--hold:#9a3b12;--unv:#6b5a12}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,sans-serif}}
main{{max-width:44rem;margin:0 auto;padding:2.5rem 1.25rem}}h1{{font-size:1.5rem;margin:0 0 .25rem;letter-spacing:-.01em}}
.meta{{color:var(--mute);font-size:.875rem;margin:0 0 2rem;word-break:break-all}}
.sum{{display:flex;gap:1.5rem;margin:0 0 2rem;padding:0;list-style:none}}.sum b{{display:block;font-size:1.5rem}}
ol{{list-style:none;padding:0;margin:0}}.c{{padding:1.25rem 0;border-top:1px solid var(--line)}}
.s{{margin:0;font-size:.875rem;font-weight:600}}.s span{{font-weight:400;color:var(--mute);margin-left:.5rem}}
.sourced .s{{color:var(--ok)}}.held .s{{color:var(--hold)}}.unverified .s{{color:var(--unv)}}.exempt .s{{color:var(--mute)}}
.t{{margin:.25rem 0}}blockquote{{margin:.5rem 0;padding-left:.75rem;border-left:2px solid var(--line);color:var(--mute)}}
.src{{margin:0;font-size:.875rem;color:var(--mute);word-break:break-all}}a{{color:inherit}}
</style></head><body><main>
<h1>{e(output_name)}</h1>
<p class="meta">{e(rev)}</p>
<ul class="sum"><li><b>{int(n['sourced'])}</b>Sourced</li><li><b>{int(n['held'])}</b>Held</li>
<li><b>{int(n['unverified'])}</b>Unverified</li><li><b>{int(n['exempt'])}</b>Exempt</li></ul>
<ol>{''.join(rows)}</ol>
</main></body></html>
"""


def check(folder: Path, *, offline=False, output=None, now=None, sources_root=None) -> tuple[int, dict]:
    folder = Path(folder)
    try:
        claims = load_ledger(folder / LEDGER)
        out = find_output(folder, output)
    except LedgerError as err:
        return 2, {"pass": False, "score": 0.0, "reason": f"invalid ledger: {err}",
                   "namedScores": {}, "componentResults": []}
    rev = file_rev(out)
    today = now or dt.date.today()
    sources = Sources(folder, [Path(p) for p in (sources_root or [])], offline)
    results = [check_claim(c, rev, sources, today) for c in claims]
    grading = grade(results, out.name)
    (folder / VIEW).write_text(render_html(results, grading, out.name, rev), encoding="utf-8")
    return (0 if grading["pass"] else 1), grading


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bladez-evidence", description="Check an evidence ledger.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check evidence.jsonl in a folder")
    c.add_argument("folder")
    c.add_argument("--offline", action="store_true", help="never fetch URLs")
    c.add_argument("--output", help="the output file the ledger belongs to")
    c.add_argument("--now", type=dt.date.fromisoformat, help="today's date (YYYY-MM-DD)")
    c.add_argument("--sources-root", action="append", default=[],
                   help="extra folder local sources may come from (repeatable)")
    r = sub.add_parser("rev", help="print the output_rev for a file")
    r.add_argument("file")
    args = ap.parse_args(argv)
    if args.cmd == "rev":
        print(file_rev(Path(args.file)))
        return 0
    code, grading = check(Path(args.folder), offline=args.offline, output=args.output,
                          now=args.now, sources_root=args.sources_root)
    print(json.dumps(grading, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
