# Local delivery usage

Domain: coding

Use Python 3.9 or newer to summarize one delivery from explicit local JSONL or
gzip JSONL paths. Repeat `--input` for exports from the same delivery, including
its coordination, implementation, approval, rework and rollback records. The
command reads the supplied files and prints JSON with aggregate counts and
fixed coverage reasons. It has no installation, credentials, or network step.

From the repository root, run the synthetic example.

```sh
python3 tools/usage-report/usage_report.py --input tools/usage-report/example.jsonl
```

Expect two requests and one duplicate. The entry and rework stages account for
105 tokens each. The grand total is 210 tokens, consisting of 200 input and
10 output. The 160 cache-read tokens are included in the 200 input tokens.

## Source coverage

| Source | Counted evidence and limits |
| --- | --- |
| Claude Code | Complete Agent SDK `assistant` messages with a stop reason and `message.id`. Compatible transcript rows use the same shape. Use `anthropic` and `message.id` to join a mirrored record. Partial messages without a matching completion leave a gap. The SDK result summary and streaming fragments carry no additional requests. [Agent SDK reference](https://code.claude.com/docs/en/agent-sdk/typescript#sdkassistantmessage) |
| Codex | Rollout `token_usage_record.payload.usage` with `response_id` under the `codex` namespace. Its turn and thread counters are summaries of overlapping usage. Older `event_msg.token_count` records with usage lack the response join and produce a gap. Model values come from the per-response record when present. [Rollout usage type](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/protocol.rs) · [Responses accounting](https://github.com/openai/codex/blob/main/codex-rs/codex-api/src/sse/responses.rs) |
| Trae | Use an independently verified backend capture exported as `aiwb.usage.v1`. Native formats have unverified semantics. Rows tagged with `"source":"trae"` and no supported schema report `unknown_trae_format`. Unrecognized layouts report `unknown_format`. |
| ACP | Raw `usage_update` shows context and cumulative cost, which may include child sessions. Raw usage without a backend join reports `unlinked_acp_usage`. Export a per-attempt backend record using the same provider and response identifier on both sides of the relay. [ACP prompt-turn protocol](https://agentclientprotocol.com/protocol/v1/prompt-turn#session-usage-updates) |

Plain `.jsonl` and gzip are supported. Other archive formats report
`unsupported_file_format`. Cut or malformed rows and unreadable files produce
coverage gaps while the tool reports independently countable records.
An empty gap map means the supplied records reconciled. It cannot establish
that the exporter captured every backend attempt. Client adapters are verified
with synthetic records following the documented shapes.

## Export normalized records

The [synthetic fixture](example.jsonl) shows the request format. Set `schema`
to `aiwb.usage.v1` and `kind` to `request`. Use a stable provider namespace and
the backend attempt ID as `request_id`. A retry that reaches the backend gets
its own ID. Without stable identity, the report leaves a gap. Conflicting token
counts for the same ID leave the group unresolved. Supply the actual model when
known and specify the stage as `entry`, `coordination`, `implementation`,
`approval`, `rework`, `rollback`, or `unattributed`. Missing or conflicting
stage evidence is counted under `unattributed`.

- Use `mode: total_input` when `usage.input_tokens` includes cache reads and
  writes. Use `mode: split_input` when it reports fresh input. The other fields
  are `cache_read_tokens`, `cache_write_tokens`, `output_tokens`, and
  `reasoning_output_tokens`. Reasoning is part of output. The Anthropic adapter
  uses the summed fresh, read and write counts as its input total.
  [Anthropic cache accounting](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#how-do-i-calculate-total-input-tokens-from-the-usage-fields)
- Use `kind: snapshot` for cumulative counters that advance once per backend
  attempt. Set `counter_id` and `epoch` to stable strings. Sequence zero is the
  baseline at the start of the interval and omits `request_id`. It may contain
  preexisting totals. Number subsequent samples consecutively, with the ID and
  stage of the attempt that produced each increment. Begin a new epoch with its
  own baseline after a reset. A decrease within an epoch leaves its remaining
  samples unresolved. A sequence gap leaves that interval unresolved and later
  contiguous samples can still be counted. A direct request and a counter
  increment with the same provider and attempt ID reconcile together.
- Use `kind: gap` to declare known capture omissions. Leave unavailable counts
  absent or `null`. Use zero where the source establishes zero. An incomplete
  aggregate is `null` with a `known_subtotals` entry and counts under
  `missing_values`.

## Price and compare

`--prices prices.json` accepts a JSON array with one entry per provider and
model. Each entry contains `provider`, `model`, and a
`per_million_usd_micros` object with rates for `fresh_input_tokens`,
`cache_read_tokens`, `cache_write_tokens`, and `output_tokens`. A rate of
`2000000` means 2 USD per million tokens. Include explicit zero rates for
noncharged buckets with nonzero usage. Supply matching rates for the service
and model in the capture. The amount under `estimated_usd` covers the requests
the tool could price, with the rest under `unknown_estimate_requests`.

To include previously verified billing debits, supply `aiwb.usage.v1` rows with
`kind: debit`, `provider`, `request_id`, `receipt_id`, and `usd_micros`.
The report matches the supplied receipt to the counted attempt. Unmatched and
conflicting receipts remain visible. Use billing evidence you already verified.
Token rates and client-reported ACP cost cannot establish a debit.

Use `--against reference.jsonl` to produce two ledgers. To request an aggregate
token ratio after independently confirming that both captures are complete,
pass `--complete-captures` and the same acceptance-scope identifier under
`--scope` and `--against-scope`. The ratio is reference tokens divided by
current tokens and requires one known matching provider/model, positive totals,
and no reported gaps. `comparison.withheld` identifies unmet conditions.

Run the offline CLI tests with
`python3 -B tools/usage-report/test_usage_report.py`.
