"""
Re-analyze old events that contain figures their source doesn't support, via the
Message Batches API (half price; results within 24h, usually under 1h).

  venv/bin/python backfill_batch.py plan [reenrich.log]   free: list events to redo + cost estimate
  venv/bin/python backfill_batch.py submit [max_events]   create the batch from backfill_plan.json
  venv/bin/python backfill_batch.py clear-trade-values    free: blank trade values the source doesn't state
  venv/bin/python backfill_batch.py collect               save finished results to Supabase
"""
from dotenv import load_dotenv
load_dotenv()

import json
import re
import sys

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

from analyze import SYSTEM_PROMPT, ANALYSIS_SCHEMA
from db import supabase

PLAN_FILE = "backfill_plan.json"
BATCH_FILE = "backfill_batch_id.txt"
TEXT_FIELDS = ["claude_summary", "consumer_impact", "retaliation_risk", "historical_context",
               "inflation_implications", "supply_chain_implications"]
# Numbers that are names or dates, not claims: years, Section 232/301/201/122, S&P 500
IGNORE = {"232", "301", "201", "122", "500"}
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Measured 2026-11-28: ~1,700 input + ~1,200 output tokens per call, plus some thinking.
# Sonnet 5.5 is $2/$10 per million; the Batch API halves that.
EST_COST_PER_EVENT = 0.0125


def fetch_all_events():
    events, page = [], 0
    cols = "id, title, raw_content, trade_value_billions, " + ", ".join(TEXT_FIELDS)
    while True:
        rows = supabase.table("tariff_events").select(cols).order("created_at", desc=True) \
            .order("id").range(page * 1000, page * 1000 + 999).execute().data
        events += rows
        if len(rows) < 1000:
            return events
        page += 1


# Legal citations ("19 U.S.C. 1675", "19 CFR 351.213", "Section 232") are references, not claims
CITATION = re.compile(r"\b\d+\s*(?:CFR|C\.F\.R\.|U\.S\.C\.|USC)\s*[\d.()a-z\-]*|(?:[Ss]ection|§)\s*[\d.()a-z\-]+")


def numbers(text):
    text = CITATION.sub(" ", text or "")
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(text)}


def unsupported_figures(event):
    source = numbers(event["title"] + " " + (event.get("raw_content") or "")[:2000])
    found = set()
    for field in TEXT_FIELDS:
        for n in numbers(event.get(field)):
            if n in source or n in IGNORE:
                continue
            if re.fullmatch(r"(19|20)\d\d", n):  # a year
                continue
            if re.fullmatch(r"\d", n):  # 1-9: counts like "two-thirds", "3 sentences"
                continue
            found.add(n)
    return found


def bad_trade_value(event):
    v = event.get("trade_value_billions")
    return bool(v) and str(v).rstrip("0").rstrip(".") not in numbers(event["title"] + " " + (event.get("raw_content") or "")[:2000])


def plan(log_path=None):
    events = fetch_all_events()
    done = set()
    if log_path:
        # reenrich.py --all numbers events 1..N in the same order as fetch_all_events()
        for line in open(log_path):
            m = re.match(r"\[(\d+)/\d+\] Done", line)
            if m:
                done.add(int(m.group(1)))
    todo, clear_tv = [], []
    for i, e in enumerate(events, start=1):
        if i in done:
            continue
        if bad_trade_value(e):
            clear_tv.append(e["id"])
        figs = unsupported_figures(e)
        if figs:
            todo.append({"id": e["id"], "title": e["title"], "figures": sorted(figs)[:5]})
    json.dump(todo, open(PLAN_FILE, "w"), indent=1)
    json.dump(clear_tv, open("backfill_clear_trade_value.json", "w"))
    print(f"{len(clear_tv)} have a trade value the source doesn't state (cleared free with: clear-trade-values)")
    print(f"{len(events)} events total, {len(done)} already re-analyzed")
    print(f"{len(events) - len(done)} not yet re-analyzed; {len(todo)} of those contain unsupported figures")
    print(f"Estimated batch cost: ${len(todo) * EST_COST_PER_EVENT:.2f}")
    for t in todo[:5]:
        print(f"  e.g. {t['title'][:60]} -> {t['figures']}")
    print(f"Saved to {PLAN_FILE}")


def submit(max_events=None):
    todo = json.load(open(PLAN_FILE))
    if max_events:
        todo = todo[:int(max_events)]
    ids = [t["id"] for t in todo]
    rows = {}
    for i in range(0, len(ids), 200):
        for r in supabase.table("tariff_events").select("id, title, raw_content").in_("id", ids[i:i + 200]).execute().data:
            rows[r["id"]] = r
    requests = []
    for event_id in ids:
        e = rows[event_id]
        # Same request as analyze.analyze_event, minus the cache_control (batch requests run independently)
        content = e.get("raw_content") or e["title"]
        requests.append(Request(
            custom_id=event_id,
            params=MessageCreateParamsNonStreaming(
                model="claude-sonnet-5-5",
                max_tokens=8000,
                system=SYSTEM_PROMPT,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}},
                messages=[{"role": "user", "content": (
                    "Analyze this US tariff event and return the full structured analysis.\n\n"
                    f"Title: {e['title']}\n\nContent: {content[:2000]}")}],
            ),
        ))
    batch = anthropic.Anthropic().messages.batches.create(requests=requests)
    open(BATCH_FILE, "w").write(batch.id)
    print(f"Submitted {len(requests)} events as batch {batch.id} (est. ${len(requests) * EST_COST_PER_EVENT:.2f})")


def collect():
    client = anthropic.Anthropic()
    batch_id = open(BATCH_FILE).read().strip()
    batch = client.messages.batches.retrieve(batch_id)
    if batch.processing_status != "ended":
        c = batch.request_counts
        print(f"Still running: {c.processing} processing, {c.succeeded} done, {c.errored} errored")
        return
    saved = failed = 0
    in_tok = out_tok = 0
    for result in client.messages.batches.results(batch_id):
        if result.result.type != "succeeded":
            failed += 1
            continue
        msg = result.result.message
        in_tok += msg.usage.input_tokens
        out_tok += msg.usage.output_tokens
        text = next((b.text for b in msg.content if b.type == "text"), None)
        if msg.stop_reason != "end_turn" or not text:
            failed += 1
            continue
        a = json.loads(text)
        update = {f: a.get(f) for f in TEXT_FIELDS + [
            "winners", "losers", "affected_companies", "stocks_to_watch", "etfs_affected",
            "commodities_affected", "trade_value_billions", "tariff_rate_change"]}
        try:
            supabase.table("tariff_events").update(update).eq("id", result.custom_id).execute()
            saved += 1
        except Exception as err:
            print(f"  save failed for {result.custom_id}: {err}")
            failed += 1
    cost = (in_tok * 2 + out_tok * 10) / 1e6 / 2
    print(f"Saved {saved}, failed {failed}. Actual tokens: {in_tok:,} in / {out_tok:,} out = ${cost:.2f}")


def clear_trade_values():
    ids = json.load(open("backfill_clear_trade_value.json"))
    for i in range(0, len(ids), 200):
        supabase.table("tariff_events").update({"trade_value_billions": None}).in_("id", ids[i:i + 200]).execute()
    print(f"Cleared trade value on {len(ids)} events")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "plan":
        plan(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "submit":
        submit(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "clear-trade-values":
        clear_trade_values()
    elif cmd == "collect":
        collect()
    else:
        print(__doc__)
