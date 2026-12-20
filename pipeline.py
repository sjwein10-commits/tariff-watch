from dotenv import load_dotenv
load_dotenv()

import re
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from itertools import chain, zip_longest

from db import supabase
from fetch import fetch_federal_register, fetch_news, fetch_google_news, add_full_text
from analyze import analyze_event, find_duplicates, find_irrelevant
from dedupe import find_near_duplicates
from notify import revalidate_site
from measures import classify_new_events

MAX_NEW_EVENTS_PER_RUN = 12
CONCURRENCY = 4
DEDUPE_DAYS = 5
TARIFF_KEYWORDS = {"tariff", "tariffs", "duty", "duties", "trade war", "import tax", "customs", "section 301", "section 232", "trade deal", "trade agreement"}
STORY_SLUGS = ["us-china-trade-war", "canada-mexico-tensions", "steel-aluminum", "liberation-day", "phase-one-deal"]


def fetch_all(column):
    # Supabase caps each response at 1000 rows, so page through the whole table
    rows, start, page_size = [], 0, 1000
    while True:
        page = supabase.table("tariff_events").select(column).range(start, start + page_size - 1).execute().data
        rows.extend(page)
        if len(page) < page_size:
            return rows
        start += page_size


def normalize_title(title):
    return re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()[:80]


def is_relevant(event):
    text = (event["title"] + " " + event.get("raw_content", "")).lower()
    return any(kw in text for kw in TARIFF_KEYWORDS)


def interleave(*sources):
    # Alternate between sources so one noisy feed can't fill the whole per-run cap
    return [e for e in chain.from_iterable(zip_longest(*sources)) if e]


def analyze(event):
    try:
        headline_only = event.get("content_source") == "snippet" and event.get("source_type") == "news"
        return event, analyze_event(event["title"], event.get("raw_content", ""), headline_only)
    except Exception as e:
        print(f"    Analysis failed for '{event['title'][:60]}': {e}")
        return event, None


def drop_irrelevant(events):
    # Keyword matching lets through stories that only mention tariffs in passing; Haiku screens them out.
    # Federal Register notices come from a tariff-only search, so only news is checked.
    news = [e for e in events if e.get("source_type") == "news"]
    if not news:
        return events
    try:
        junk = find_irrelevant(news)
    except Exception as err:
        print(f"Relevance check failed, keeping all: {err}")
        return events
    for i in sorted(junk):
        print(f"  Not tariff news: {news[i]['title'][:70]}")
    print(f"Dropped {len(junk)} off-topic articles")
    drop = {id(news[i]) for i in junk}
    return [e for e in events if id(e) not in drop]


def drop_same_story(events):
    # Wire stories get rewritten by dozens of outlets; exact-title matching misses those.
    # Federal Register notices are distinct documents, so only news is checked.
    news = [e for e in events if e.get("source_type") == "news"]
    if not news:
        return events
    since = (date.today() - timedelta(days=DEDUPE_DAYS)).isoformat()
    recent = supabase.table("tariff_events").select("title").eq("source_type", "news").gte("event_date", since).execute().data
    recent_titles = [r["title"] for r in recent]

    # Free first pass: close rewrites of the same headline. Still runs if the Claude check fails.
    near = find_near_duplicates([e["title"] for e in news], recent_titles)
    for i, match in sorted(near.items()):
        print(f"  Repeat of '{match[:50]}': {news[i]['title'][:60]}")
    drop = {id(news[i]) for i in near}
    remaining = [e for i, e in enumerate(news) if i not in near]

    # Claude catches the same event under a differently worded headline
    if remaining:
        try:
            dupes = find_duplicates([e["title"] for e in remaining], recent_titles)
            drop |= {id(remaining[i]) for i in dupes}
        except Exception as err:
            print(f"Duplicate check failed, keeping the rest: {err}")
    print(f"Dropped {len(drop)} repeats of stories already covered ({len(near)} by headline match)")
    return [e for e in events if id(e) not in drop]


def drop_known_urls(events, existing_urls):
    # Google News links are only resolved to the outlet's URL after fetching full text,
    # so an article already saved (or picked up twice this run) only shows up now.
    # Dropping it here, before analysis, saves a Sonnet call per repeat.
    seen, kept = set(existing_urls), []
    for e in events:
        if e["source_url"] in seen:
            print(f"  Already have this article: {e['title'][:60]}")
            continue
        seen.add(e["source_url"])
        kept.append(e)
    return kept


def refresh_story_counts():
    for slug in STORY_SLUGS:
        count = supabase.table("tariff_events").select("id", count="exact").contains("story_tags", [slug]).limit(1).execute().count
        supabase.table("stories").update({"event_count": count}).eq("slug", slug).execute()


def run():
    print("Fetching tariff events...")
    existing = fetch_all("source_url, title")
    existing_urls = {r["source_url"] for r in existing if r["source_url"]}
    existing_titles = {normalize_title(r["title"]) for r in existing if r["title"]}

    candidates = interleave(fetch_federal_register(days_back=7), fetch_google_news(days_back=7), fetch_news(days_back=7))

    new_events, seen_titles = [], set(existing_titles)
    for e in candidates:
        key = normalize_title(e["title"])
        if e["source_url"] in existing_urls or key in seen_titles or not is_relevant(e):
            continue
        seen_titles.add(key)
        new_events.append(e)

    print(f"Found {len(new_events)} new events (skipped {len(candidates) - len(new_events)} duplicates or irrelevant)")
    new_events = drop_irrelevant(new_events)
    new_events = drop_same_story(new_events)
    if len(new_events) > MAX_NEW_EVENTS_PER_RUN:
        print(f"Capping at {MAX_NEW_EVENTS_PER_RUN}")
        new_events = new_events[:MAX_NEW_EVENTS_PER_RUN]

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        new_events = list(pool.map(add_full_text, new_events))
    got = sum(e["content_source"] == "article" for e in new_events)
    print(f"Got full text for {got} of {len(new_events)} events")
    new_events = drop_known_urls(new_events, existing_urls)

    saved, saved_rows = 0, []
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for event, analysis in pool.map(analyze, new_events):
            if not analysis:
                print(f"  Skipped: {event['title'][:70]}")
                continue
            row = {k: v for k, v in event.items() if k != "content_source"}  # not a DB column
            saved_rows += supabase.table("tariff_events").insert({**row, **analysis}).execute().data
            print(f"  Saved [{event['content_source']}] ({analysis['claude_impact_score']}/10 {analysis['claude_impact_label']}): {event['title'][:70]}")
            saved += 1

    refresh_story_counts()
    if saved_rows:
        classify_new_events(saved_rows)  # sort into measures; a failure here never loses the saved events
    if saved:
        revalidate_site()
    print(f"\nDone. {saved} new events saved.")


if __name__ == "__main__":
    run()
