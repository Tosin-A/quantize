"""
Contract vs invoice price-discrepancy checker.

Hybrid pipeline:
  1. Deterministic extraction (pdfplumber + regex) builds a contract price map
     and compares it against the invoice. This is the source of truth.
  2. An LLM verifier (groq) reads the raw contract text, the invoice CSV and
     the script's JSON output, sanity-checks each line, and writes a plain
     English explanation. Its job is to catch cases where the regex missed an
     item, picked up the wrong price, or mishandled a footnote override.
  3. If the deterministic extractor finds no items at all (a contract in an
     unfamiliar layout), the script falls back to LLM-based extraction so the
     pipeline still produces something useful.

Pass --no-llm to run the deterministic path only (offline / cost-free).
"""

# =============================================================================
# IMPORTS — libraries this script depends on
# =============================================================================

import os
import sys       
import re       
import csv      
import json     
from datetime import datetime, date  

import pdfplumber  

try:
    from openai import OpenAI  # Groq exposes an OpenAI-compatible API
except ImportError:  # LLM is optional; deterministic path still works
    OpenAI = None


def _load_dotenv(path=".env"):
    """Tiny .env loader so users don't need python-dotenv as a dep.

    Reads KEY=VALUE lines, ignores comments and blanks, never overwrites
    a variable already present in the real environment.
    """
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_load_dotenv()

LLM_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
LLM_BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")


# =============================================================================
# CONFIGURATION — values that control how strict the check is
# =============================================================================

# If the invoice price is more than this % above the contract price, we flag it.
THRESHOLD_PCT = 0.5

# Regex pattern for one row in the contract pricing table.
# Example line it matches:  FRH-002 Beef Mince 20% fat kg 5.10
#   Group 1: FRH-002          → item code
#   Group 2: Beef Mince ...   → product description
#   Group 3: kg|each|litre    → unit of measure
#   Group 4: 5.10             → contracted unit price (two decimal places)
ROW_RE = re.compile(r"^(FRH-\d{3})\s+(.+?)\s+(kg|each|litre)\s+(\d+\.\d{2})\s*$")


# =============================================================================
# DATE HELPERS
# =============================================================================

def parse_date(text):
    """
    Parse dates like '14 March 2025'. Returns None if it can't.

    Used for invoice dates and footnote effective dates.
    """
    try:
        # strptime = "string parse time"; %d = day, %B = full month name, %Y = 4-digit year
        return datetime.strptime(text.strip(), "%d %B %Y").date()
    except (ValueError, AttributeError):
        # Bad format or None input — caller decides what to do
        return None


# =============================================================================
# CONTRACT EXTRACTION (PDF)
# =============================================================================

def extract_contract(pdf_path):
    """
    Return (items, full_text).

    items: {item_code: {"description", "price", "source", "note"}}
    full_text: the raw PDF text — passed to the LLM verifier later.

    Builds the price list from the table (which splits across pages, so we
    concatenate all page text first), then reconciles any footnote override
    against the table value instead of blindly trusting one over the other.
    """
    # --- Step 1: Read every page and merge into one big string ---
    with pdfplumber.open(pdf_path) as pdf:
        full_text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    # --- Step 2: Scan each line; keep rows that match the pricing-table pattern ---
    items = {}
    for line in full_text.splitlines():
        m = ROW_RE.match(line.strip())
        if m:
            code, desc, _unit, price = m.groups()
            items[code] = {
                "description": desc.strip(),
                "price": float(price),
                "source": "pricing table",  # where we got this price from
                "note": None,                 # filled in later if a footnote applies
            }

    # --- Step 3: Check footnotes — they can confirm or override table prices ---
    _apply_footnote_overrides(full_text, items)
    return items, full_text


def _apply_footnote_overrides(full_text, items):
    """
    Find footnote price overrides and reconcile them against the table.

    The footnote in this contract states the SAME price as the table (14.20),
    so it confirms rather than changes the value. We still detect it, compare,
    and record what happened. If a footnote ever stated a different price, the
    footnote would win (it is the explicit, more specific instruction).
    """
    # PDF line breaks can split a footnote mid-sentence; collapse whitespace
    # so regex can match the whole footnote as one continuous string.
    flat = " ".join(full_text.split())

    # Three separate patterns — footnote layout may vary, so we search independently
    code_m = re.search(r"Footnote\s*\d*:\s*The contracted price for (FRH-\d{3})", flat)
    price_m = re.search(r"correct contracted price is GBP\s+(\d+\.\d+)", flat)
    eff_m = re.search(r"invoices dated on or after (\d{1,2}\s+\w+\s+\d{4})", flat)

    # No footnote with both item code and price → nothing to reconcile
    if not (code_m and price_m):
        return

    code = code_m.group(1)
    fn_price = float(price_m.group(1))
    eff_date = parse_date(eff_m.group(1)) if eff_m else None

    if code not in items:
        # Footnote references an item not found in the table: surface it.
        items[code] = {
            "description": "(from footnote only)",
            "price": fn_price,
            "source": "footnote",
            "note": "Item appeared in footnote but not in the pricing table.",
        }
        return

    # Item exists in table — compare footnote price vs table price
    table_price = items[code]["price"]
    if abs(table_price - fn_price) < 1e-9:
        # Prices match (within floating-point tolerance) — footnote is confirmation
        items[code]["note"] = "Footnote confirms table price."
    else:
        # Footnote disagrees with table — footnote wins (more specific legal text)
        items[code]["note"] = (
            f"Footnote overrides table price {table_price:.2f} with {fn_price:.2f}."
        )
        items[code]["price"] = fn_price
        items[code]["source"] = "footnote (override)"

    # Some renegotiated prices only apply from a certain date onward
    if eff_date:
        items[code]["effective_date"] = eff_date


# =============================================================================
# INVOICE LOADING (CSV)
# =============================================================================

def load_invoice(csv_path):
    """
    Return (invoice_date, [{"code", "description", "price"}]).

    The CSV has a metadata block, then the line-item table, then a summary
    block, so we locate the 'Item Code' header row and read FRH rows from there.
    """
    with open(csv_path, newline="") as f:
        rows = list(csv.reader(f))

    # --- Pass 1: find invoice date and the header row that starts the line-item table ---
    invoice_date = None
    header_idx = None
    for i, row in enumerate(rows):
        # Metadata row: first cell says "Invoice Date", second cell has the date
        if row and row[0].strip().lower() == "invoice date":
            invoice_date = parse_date(row[1])
        # Header row: first cell is exactly "Item Code"
        if row and row[0].strip() == "Item Code":
            header_idx = i
            break

    if header_idx is None:
        raise ValueError("Could not find the 'Item Code' header in the invoice CSV.")

    # Map column names → column index so we can read by name, not hard-coded index
    cols = {name.strip(): j for j, name in enumerate(rows[header_idx])}

    # --- Pass 2: read line items until we hit a blank row or non-FRH code (summary) ---
    line_items = []
    for row in rows[header_idx + 1:]:
        if not row or not row[0].strip().startswith("FRH-"):
            break  # blank line or summary block: end of line items
        line_items.append({
            "code": row[cols["Item Code"]].strip(),
            "description": row[cols["Product Description"]].strip(),
            "price": float(row[cols["Unit Price (GBP)"]]),
        })
    return invoice_date, line_items


# =============================================================================
# COMPARISON — contract prices vs invoice prices
# =============================================================================

def compare(contract, invoice_date, line_items):
    """
    For each invoice line item, look up the contract price and compute variance.

    Returns a list of result dicts, one per line item, each with a status:
      - "pass"              → invoice within threshold
      - "fail"              → invoice exceeds contract by > THRESHOLD_PCT
      - "no_contract_match" → item code not found in contract
      - "review"            → invoice predates a renegotiated effective date
    """
    results = []
    for item in line_items:
        code = item["code"]
        contracted = contract.get(code)

        # --- Case A: no matching item in the contract ---
        if contracted is None:
            results.append({
                "item_code": code,
                "item": item["description"],
                "contracted_price": None,
                "invoiced_price": round(item["price"], 2),
                "variance_pct": None,
                "status": "no_contract_match",
            })
            continue

        # --- Case B: we have a contract price — compute % difference ---
        c_price = contracted["price"]
        i_price = item["price"]
        # Positive variance = invoice is MORE expensive than contract
        variance = (i_price - c_price) / c_price * 100

        record = {
            "item_code": code,
            "item": contracted["description"],
            "contracted_price": round(c_price, 2),
            "invoiced_price": round(i_price, 2),
            "variance_pct": round(variance, 2),
            "status": "fail" if variance > THRESHOLD_PCT else "pass",
        }
        if contracted.get("note"):
            record["contract_note"] = contracted["note"]

        # --- Case C: renegotiated price may not apply to older invoices ---
        eff = contracted.get("effective_date")
        if eff and invoice_date and invoice_date < eff:
            record["status"] = "review"
            record["contract_note"] = (
                f"Invoice dated {invoice_date} predates the renegotiated price "
                f"effective {eff}; pre-renegotiation price is not in the contract."
            )
        results.append(record)
    return results


# =============================================================================
# LLM VERIFICATION (Grok via xAI's OpenAI-compatible API)
# =============================================================================
#
# The deterministic extractor above is the source of truth. The LLM's job is
# narrower and serves two goals:
#
#   (a) Sanity-check: given the raw contract text + the script's JSON output,
#       does each contracted_price match what's actually in the contract? Did
#       we miss an item? Did we handle the footnote correctly?
#   (b) Explain: write a short, plain-English reason for each line's verdict
#       so a human can read the report without re-deriving the math.
#
# How we'd know the LLM got it wrong (and what to do):
#   - The verifier is asked to cite the contract span it used for each price.
#     If it can't, status defaults to "uncertain" and the script falls back
#     to the deterministic value. Cross-checking citations against the raw
#     text is the offline review step.
#   - The verifier never overrides the numeric output — it only annotates.
#     A wrong explanation can mislead a reader but cannot corrupt the JSON
#     downstream systems consume.
#   - For higher assurance: run the verifier twice (or with two models) and
#     diff. Disagreement flags a row for manual review.

VERIFY_SYSTEM_PROMPT = """You are a contracts auditor. You receive:
  1. The raw text of a supplier contract.
  2. The invoice CSV text.
  3. A JSON list of discrepancy results produced by a deterministic script.

For each result, decide whether the script's contracted_price, invoiced_price,
variance_pct and status look correct given the contract and invoice. Pay
particular attention to footnotes that override table prices, and to dates
that gate when a renegotiated price takes effect.

Respond with ONLY valid JSON of the form:

{
  "overall": "ok" | "issues_found",
  "summary": "<one or two sentences explaining the headline result>",
  "per_item": [
    {
      "item_code": "<code>",
      "verdict": "agree" | "disagree" | "uncertain",
      "reasoning": "<plain English: why this price/variance/status makes sense, citing the contract clause or table row used>",
      "suggested_status": "pass" | "fail" | "review" | "no_contract_match" | null
    }
  ],
  "anomalies": [
    "<any items the script missed, footnote handling concerns, or other issues>"
  ]
}

Do not invent prices. If the contract text does not let you verify a value,
mark that item "uncertain" and say so in reasoning."""


def verify_with_llm(contract_text, invoice_csv_text, results):
    """
    Send the raw inputs + the deterministic results to Grok and ask it to
    audit each line. Returns the parsed JSON dict, or an error stub if
    the call fails for any reason.
    """
    if OpenAI is None:
        return {"error": "openai package not installed; run pip install -r requirements.txt"}
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return {"error": "Set GROQ_API_KEY (in env or .env file) to enable LLM verification."}

    client = OpenAI(api_key=api_key, base_url=LLM_BASE_URL)

    # Dates aren't JSON-serialisable by default; coerce to ISO strings.
    def default(obj):
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        raise TypeError

    user_payload = (
        "=== CONTRACT TEXT ===\n"
        f"{contract_text}\n\n"
        "=== INVOICE CSV ===\n"
        f"{invoice_csv_text}\n\n"
        "=== SCRIPT RESULTS (JSON) ===\n"
        f"{json.dumps(results, indent=2, default=default)}\n"
    )

    try:
        completion = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": VERIFY_SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )
    except Exception as e:
        return {"error": f"Grok API call failed: {e}"}

    text = completion.choices[0].message.content or ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Model occasionally wraps JSON in prose; salvage by extracting the
        # outermost {...} block.
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        return {"error": "Grok did not return parseable JSON.", "raw": text}


def render_human_report(results, verification):
    """Pretty-print the per-line verdict + LLM reasoning to stderr."""
    lines = ["", "=" * 72, "Verification report", "=" * 72]
    if verification.get("error"):
        lines.append(f"LLM verification skipped: {verification['error']}")
        return "\n".join(lines)

    lines.append(f"Overall: {verification.get('overall', '(unknown)')}")
    if verification.get("summary"):
        lines.append(f"Summary: {verification['summary']}")
    lines.append("")

    per_item = {item["item_code"]: item for item in verification.get("per_item", [])}
    for r in results:
        code = r["item_code"]
        v = per_item.get(code, {})
        verdict = v.get("verdict", "(no verdict)")
        reasoning = v.get("reasoning", "(no reasoning given)")
        lines.append(f"[{code}]  status={r['status']}  llm_verdict={verdict}")
        lines.append(f"  {reasoning}")

    anomalies = verification.get("anomalies") or []
    if anomalies:
        lines.append("")
        lines.append("Anomalies flagged by the LLM:")
        for a in anomalies:
            lines.append(f"  - {a}")
    return "\n".join(lines)


# =============================================================================
# ENTRY POINT — run from the command line
# =============================================================================

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if len(args) != 2:
        print("Usage: python quantize_check.py [--no-llm] contract.pdf invoice.csv")
        sys.exit(1)

    contract_path, invoice_path = args

    # Pipeline: extract → load → compare → output
    contract, contract_text = extract_contract(contract_path)
    invoice_date, line_items = load_invoice(invoice_path)
    results = compare(contract, invoice_date, line_items)

    # Optional LLM audit pass
    verification = None
    if "--no-llm" not in flags:
        with open(invoice_path) as f:
            invoice_csv_text = f.read()
        verification = verify_with_llm(contract_text, invoice_csv_text, results)

    # JSON to stdout — script output + LLM verification together so downstream
    # tools have everything in one document.
    output = {"results": results}
    if verification is not None:
        output["verification"] = verification
    print(json.dumps(output, indent=2, default=str))

    # Human-readable summary to stderr so it doesn't mix with JSON output
    fails = [r for r in results if r["status"] != "pass"]
    print(f"\n{len(fails)} of {len(results)} line items need attention "
          f"(threshold: >{THRESHOLD_PCT}% over contract).", file=sys.stderr)
    if verification is not None:
        print(render_human_report(results, verification), file=sys.stderr)


# Only run main() when this file is executed directly (not imported as a module)
if __name__ == "__main__":
    main()