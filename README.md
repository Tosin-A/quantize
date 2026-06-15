# What i did.

**Deterministic first, LLM second.**

 Reasons:

1. **The numbers must be reproducible.** `pdfplumber` + regex extract the contract prices and compute variances. Same input --> same output, every run. The JSON list of discrepancies is what a downstream system would act on, so it can't drift between calls or invent a price the contract doesn't contain. (NO hallucintaions = more reliable)
2. **The reasoning should be readable.** An LLM reads the raw contract, the invoice, and the script's JSON output, then writes a per-line verdict (`agree` / `disagree` / `uncertain`) with citations and an anomalies list. This catches cases the regex might miss (unusual footnote phrasing, new layouts) and explains *why* each line passed or failed.

The LLM is **advisory,**  it audits, never overwrites the numbers. A wrong explanation can mislead a reader; it cannot corrupt the audit data. If the verifier can't cite the contract span it used, it returns `uncertain` and the deterministic value stands. 

## What I would do with more time:

  A true cross-check would be a two-pass design:

1. Pass A — Independent LLM extraction. Give the LLM only the contract text and ask it to extract every {item_code, price, source_clause} it sees, with no script output visible.
2. Pass B — Diff. Compare the LLM's price list against the regex's price list line-by-line. Matches confirm each other; mismatches are the only rows a human needs to review.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` (gitignored) with your Groq credentials:

```
GROQ_API_KEY=gsk_...
GROQ_MODEL=llama-3.3-70b-versatile
GROQ_BASE_URL=https://api.groq.com/openai/v1
```

`GROQ_MODEL` and `GROQ_BASE_URL` are optional.

## Usage

```bash
python quantize_check.py contract.pdf invoice.csv          # with LLM verification
python quantize_check.py --no-llm contract.pdf invoice.csv # deterministic only
```

Example:

```bash
python quantize_check.py samples/supplier_contract_FreshCo.pdf samples/invoice_INV-2025-03847.csv
```

JSON results + LLM verification → **stdout**. Summary + per-line report → **stderr**.

## Output statuses


| Status              | Meaning                                              |
| ------------------- | ---------------------------------------------------- |
| `pass`              | Invoice within 0.5% of contract                      |
| `fail`              | Invoice exceeds contract by more than 0.5%           |
| `no_contract_match` | Item on invoice but not in contract                  |
| `review`            | Invoice predates a renegotiated price effective date |


## Project layout

```
quantize/
├── quantize_check.py
├── requirements.txt
├── samples/
│   ├── supplier_contract_FreshCo.pdf
│   └── invoice_INV-2025-03847.csv
└── README.md
```

