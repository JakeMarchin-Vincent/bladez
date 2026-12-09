# Evidence ledger v0.1

A small file that sits next to any output an agent makes. Each line is one claim from that output, with where it came from.

```
newsletter-v3/
  issue.md          the output
  evidence.jsonl    one JSON object per claim
  evidence.html     readable view, written by the checker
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
| `unverified` | The source could not be read (offline, blocked, or a record id). Never counts as sourced. |
| `exempt` | `opinion` or `common`. |

## Rules

- **Quote match.** The quote must appear in the source text. Case, spacing, curly quotes and dashes are normalised first. HTML tags are stripped.
- **Freshness.** Set by `lane`. Defaults: `lead-signal` 30 days, `market-stat` 365 days, `own-records` no limit, anything else 365 days.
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

Options: `--offline` (never fetch URLs), `--output FILE` (which file the ledger belongs to), `--now YYYY-MM-DD`, `--sources-root DIR` (extra folder local sources may come from).
