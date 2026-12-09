# Evidence ledger v0.1

A small file that sits next to any output an agent makes. Each line is one claim from that output, with where it came from.

```
newsletter-v3/
  issue.md          the output
  evidence.jsonl    one JSON object per claim
  evidence.html     readable view, written by the checker
  sources/          local copies of sources (optional)
```

## A claim

```json
{"id":"c1","text":"Twelve venue licences were filed in north Perth since October.","type":"fact","source":"https://example.org/licences","retrieved_at":"2026-12-08","quote":"12 new licences","output_rev":"sha256:…","lane":"market-stat"}
```

Schema: [`schema.json`](schema.json).

## Claim types

| Type | Meaning | Rule |
|---|---|---|
| `fact` | Numbers, dates, names, prices, quotes, trends, comparisons | Needs a source and an exact quote. Otherwise it is held. |
| `first_hand` | Something we did or saw ourselves | Source is a record or link. Quote checked when the source can be read. |
| `opinion` | Advice or a view, worded as one | Exempt. Must not be phrased as fact. |
| `common` | Common knowledge | Exempt. |

## Statuses

The checker works out the status itself. It ignores the `status` the author wrote.

| Status | When |
|---|---|
| `sourced` | The quote is found in the source, the source is fresh enough, and the output hash matches. |
| `held` | Missing source or quote, quote not found, too old, or written for a different version of the output. |
| `unverified` | The source could not be read (offline, blocked, malformed, or a record id on a `fact`). Never counts as sourced. |
| `exempt` | `opinion` or `common`. |

## Rules

- **The claim must be in the output.** `text` (12+ characters) has to appear in the output file. Otherwise it is held.
- **Quote match.** The quote must appear in the source text. Case, spacing, curly quotes and dashes are normalised first. HTML is reduced to visible text, and a quote cannot run across two separate blocks. Quotes need at least 8 characters and 2 words.
- **Sources.** An `http(s)` URL, a file inside `sources/` (or a `--sources-root`), or a `record:<kind>/<id>` id such as `record:pr/270`. A claim can never cite its own output or ledger. Other schemes are not read.
- **Network.** Localhost and private addresses are never fetched unless `--allow-private-network` is passed. Redirects must stay on public `http(s)` addresses. Known limit: the host is resolved before the fetch and again by the fetch itself, so a hostile DNS server on an untrusted network could switch answers in between.
- **Freshness.** Set by `lane`: `lead-signal` 30 days, `market-stat` 365 days, `own-records` no limit (local or record sources only). No lane means 365 days. An unknown lane is held.
- **Version lock.** `output_rev` must equal the sha256 of the output file. Approve one version, and the ledger is bound to it.
- **Private sources.** Store a path or record id and the quote. Never paste a private document into the ledger.

## Checker

```bash
python3 tools/evidence/bladez_evidence.py check path/to/output-folder
```

- Exit `0`: every fact and first-hand claim is sourced.
- Exit `1`: something is held or unverified.
- Exit `2`: the ledger is invalid.

It writes `evidence.html` and prints a result in the same shape as a promptfoo `GradingResult` (`pass`, `score`, `reason`, `namedScores`, `componentResults`).

Options: `--offline` (never fetch URLs), `--output FILE` (which file the ledger belongs to), `--now YYYY-MM-DD`, `--sources-root DIR` (extra folder local sources may come from), `--allow-private-network`.

`opinion` and `common` claims that contain a number are still exempt, but the reason warns that they may be facts. The Quality agent reviews them.

A `first_hand` claim citing a well-formed `record:` id counts as sourced on trust, and is labelled first-hand. A record resolver comes later.
