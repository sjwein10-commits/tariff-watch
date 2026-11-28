"""
Backfill intelligence fields for existing events.
Run: cd ~/tariff-watch && venv/bin/python reenrich.py            (only events missing analysis)
     cd ~/tariff-watch && venv/bin/python reenrich.py --all      (re-analyze every event)
     add --start N to resume an --all run from event N (1-based, newest first)
"""
from dotenv import load_dotenv
load_dotenv()

import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from db import supabase
from analyze import analyze_event

CONCURRENCY = 8

NEW_FIELDS = [
    "winners", "losers", "affected_companies",
    "inflation_implications", "supply_chain_implications",
    "stocks_to_watch", "etfs_affected", "commodities_affected",
]

print_lock = threading.Lock()


def enrich(event, index, total):
    title = event["title"]
    # Never feed old AI output back in as "source": its numbers may be made up
    content = event.get("raw_content") or title
    try:
        analysis = analyze_event(title, content)
    except Exception as err:
        with print_lock:
            print(f"[{index}/{total}] ERROR — {err} — {title[:50]}")
        return False

    if not analysis:
        with print_lock:
            print(f"[{index}/{total}] SKIP — {title[:60]}")
        return False

    update = {field: analysis.get(field) for field in NEW_FIELDS}
    update["consumer_impact"] = analysis.get("consumer_impact")
    update["retaliation_risk"] = analysis.get("retaliation_risk")
    update["historical_context"] = analysis.get("historical_context")
    update["claude_summary"] = analysis.get("claude_summary")
    # Overwrite even when omitted, so old estimated figures get cleared
    update["trade_value_billions"] = analysis.get("trade_value_billions")
    update["tariff_rate_change"] = analysis.get("tariff_rate_change")

    try:
        supabase.table("tariff_events").update(update).eq("id", event["id"]).execute()
    except Exception as err:
        with print_lock:
            print(f"[{index}/{total}] SAVE FAILED — {err} — {title[:50]}")
        return False

    companies = len(analysis.get("affected_companies") or [])
    stocks = len(analysis.get("stocks_to_watch") or [])
    with print_lock:
        print(f"[{index}/{total}] Done — {companies} cos, {stocks} stocks — {title[:55]}")
    return True


def run():
    redo_all = "--all" in sys.argv
    start = int(sys.argv[sys.argv.index("--start") + 1]) if "--start" in sys.argv else 1

    # Supabase caps a query at 1000 rows, so page through
    events, page = [], 0
    while True:
        query = supabase.table("tariff_events").select("id, title, raw_content")
        if not redo_all:
            query = query.is_("winners", "null")
        rows = query.order("created_at", desc=True).order("id").range(page * 1000, page * 1000 + 999).execute().data
        events += rows
        if len(rows) < 1000:
            break
        page += 1

    total = len(events)
    events = events[start - 1:]
    print(f"{total} events need enrichment — running {CONCURRENCY} parallel workers\n")

    succeeded = 0
    failed = 0

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        futures = {
            pool.submit(enrich, event, i + start, total): event
            for i, event in enumerate(events)
        }
        for future in as_completed(futures):
            if future.result():
                succeeded += 1
            else:
                failed += 1

    print(f"\nFinished. {succeeded} enriched, {failed} failed.")


if __name__ == "__main__":
    run()
