"""
Sorts tariff events into measures: specific tariff actions (e.g. "US 50% tariff on Canadian cars")
with a status timeline (threatened -> announced -> delayed -> in effect -> reduced / dropped / struck down).

Numbers rule: a rate or deadline is kept only if Claude quotes the source sentence it came from,
the quote appears word for word in the event text, and the number/date is inside the quote.
Anything else is dropped to null and logged.

Dry run (no database writes, writes measures_review.md):
    venv/bin/python measures.py --sample 50 --dry-run
Save to Supabase (skips events already linked to a measure):
    venv/bin/python measures.py --sample 50 --write
The pipeline calls classify_new_events() on each run's newly saved events.
"""
import argparse
import json
import re
from datetime import date, datetime, timezone

from dotenv import load_dotenv
load_dotenv()

STAGES = ["threatened", "announced", "delayed", "in_effect", "reduced", "dropped", "struck_down"]
OPEN_STAGES = {"threatened", "announced", "delayed"}  # a deadline only matters while it hasn't happened yet
MAX_CANDIDATES = 40
# Routine trade-remedy paperwork (years-old AD/CVD orders, ITC patent cases): not threats, skipped without a Claude call
ROUTINE_FILING = re.compile(
    r"antidumping|anti-dumping|countervailing|administrative review|circumvention|sunset review|"
    r"notice of institution of investigation|section 337", re.I)
ORDINALS = {w: i for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
    "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(), 1)}
ORDINALS.update({"twenty-" + w: 20 + i for w, i in list(ORDINALS.items())[:9]})
ORDINALS.update({"thirtieth": 30, "thirty-first": 31})
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]

SYSTEM_PROMPT = """You maintain a ledger of tariff MEASURES and track whether each one actually happens.

A measure is ONE specific tariff action by ONE government against specific countries and/or products, e.g.
"US 50% tariff on Canadian cars, trucks and auto parts" or "Canada's retaliatory tariffs on US steel".
It is not a whole trade relationship, a trade deal in general, or market commentary.
If the same action's rate changes (25% threat becomes 50%), it is still the SAME measure.

Stages (what THIS article reports about the measure):
- threatened: an official says a tariff will or could be imposed; nothing formal yet
- announced: formally ordered, signed, or published, but not yet collected
- delayed: its start date HAS BEEN pushed back or it HAS BEEN paused. Talk of a possible or planned delay is not a
  delay: that stays "threatened" (or "mentioned").
- in_effect: the tariff is being collected
- reduced: its rate was cut or its scope narrowed, including by a trade deal
- dropped: cancelled, withdrawn, or fully exempted
- struck_down: ONLY when a court ruled it unlawful. A deal, cut, or withdrawal is never struck_down.
- mentioned: the article refers to it but reports no new development

Rules:
- Link the article only to measures it actually reports on. Opinion pieces, broad analysis, and articles with no
  specific tariff action get an empty list.
- One measure per issuing government + target country (+ products if the action is product-specific).
  When an article reports how an action applies to a specific country (its rate, start, cut, exemption), link it
  to THAT country's measure, creating it if needed, even if a broad multi-country measure for the same action
  exists. Link to the broad measure only when the article discusses the action as a whole without singling out
  a country. Never fold one country's rate into the broad measure.
- Skip routine trade-remedy paperwork (antidumping/countervailing duty reviews, ITC patent investigations).
- A pause or truce is not itself a measure: link the article to the tariff that is paused, with stage "delayed".
- Reuse an existing measure (by its number) whenever the article is about the same action. Only create a new
  measure (measure_number = -1) for a specific action not already listed, and never create one with stage "mentioned".
- NUMBERS: fill "rate" only if the article states the rate. Then "rate_quote" must be copied EXACTLY,
  character for character, from the article and contain that rate. Same for "deadline" (YYYY-MM-DD) and
  "deadline_quote". If unsure, leave them as empty strings. Never infer, estimate, or recall a number.
- targets: country (or EU) names only, e.g. ["Canada"]. For a broad or many-country action with no named
  countries, use [] rather than descriptions like "60 economies".
- legal_authority (e.g. "Section 232", "Section 301", "IEEPA"): only if the article names it, else "".
- For fields that don't apply, use "" or []."""

LINK_SCHEMA = {
    "type": "object",
    "properties": {
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "measure_number": {"type": "integer", "description": "Number of an existing measure, or -1 for a new one"},
                    "new_measure": {
                        "type": "object",
                        "description": "Only used when measure_number is -1",
                        "properties": {
                            "title": {"type": "string"},
                            "issuer": {"type": "string", "description": "Government imposing it, e.g. 'United States', 'Canada'"},
                            "targets": {"type": "array", "items": {"type": "string"}},
                            "products": {"type": "array", "items": {"type": "string"}},
                            "legal_authority": {"type": "string"},
                        },
                        "required": ["title", "issuer", "targets", "products", "legal_authority"],
                        "additionalProperties": False,
                    },
                    "stage": {"type": "string", "enum": ["mentioned"] + STAGES},
                    "rate": {"type": "string"},
                    "rate_quote": {"type": "string"},
                    "deadline": {"type": "string"},
                    "deadline_quote": {"type": "string"},
                },
                "required": ["measure_number", "new_measure", "stage", "rate", "rate_quote", "deadline", "deadline_quote"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["links"],
    "additionalProperties": False,
}


# ---------- Numbers rule: pure functions, tested offline in test_measures.py ----------

def _norm(text):
    text = (text or "").lower()
    text = text.translate(str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                                         "\u2013": "-", "\u2014": "-", "\u00a0": " "}))
    return re.sub(r"\s+", " ", text).strip()


def verify_quote(quote, source):
    # The quote must be a real piece of the source, not a paraphrase
    q = _norm(quote)
    return len(q) >= 10 and q in _norm(source)


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


def verify_rate(rate, quote, source):
    nums = _numbers(rate)
    return bool(nums) and verify_quote(quote, source) and nums <= _numbers(quote)


def verify_deadline(deadline, quote, source):
    try:
        d = date.fromisoformat(deadline)
    except (TypeError, ValueError):
        return False
    q = _norm(quote)
    month = MONTHS[d.month - 1]
    # the quote has to name the month (or give the numeric date) and the day
    names_month = month in q or re.search(rf"\b{month[:3]}\.?\b", q) or d.isoformat() in q
    names_day = (str(d.day) in _numbers(q) or d.isoformat() in q
                 or any(ORDINALS[w] == d.day for w in re.findall(r"[a-z]+(?:-[a-z]+)?", q) if w in ORDINALS))
    return verify_quote(quote, source) and bool(names_month) and bool(names_day)


def verify_authority(authority, source):
    a = _norm(authority)
    return bool(a) and a in _norm(source)


def recompute_measure(timeline):
    """Derive a measure's state from its timeline (list of dicts with event_date, stage,
    reported_rate, reported_deadline). The timeline is the source of truth; this never guesses."""
    rows = sorted(timeline, key=lambda r: r["event_date"])
    real = [r for r in rows if r["stage"] != "mentioned"]
    status = "threatened"
    for r in real:
        if status in ("in_effect", "reduced") and r["stage"] in OPEN_STAGES:
            continue  # an older-sounding report after it's in effect doesn't undo it
        status = r["stage"]
    deadlines = [r["reported_deadline"] for r in rows if r.get("reported_deadline")]
    rates = [r["reported_rate"] for r in rows if r.get("reported_rate")]
    effective = [r["event_date"] for r in rows if r["stage"] == "in_effect"]
    return {
        "status": status,
        "first_seen_on": rows[0]["event_date"] if rows else None,
        "took_effect_on": effective[0] if effective else None,
        "delay_count": sum(r["stage"] == "delayed" for r in rows),
        "scheduled_for": deadlines[-1] if deadlines and status in OPEN_STAGES else None,
        "current_rate": rates[-1] if rates else None,
    }


def slugify(text, taken):
    base = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "measure"
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


# ---------- Claude call ----------

def candidate_measures(measures, event_countries):
    # Only show measures that could plausibly match, so the prompt stays small as the ledger grows
    countries = {c.lower() for c in event_countries or []} - {"united states", "us", "usa"}
    def relevant(m):
        involved = {c.lower() for c in m["targets"]} | {m["issuer"].lower()}
        return not countries or not m["targets"] or bool(involved & countries)
    picked = [m for m in measures if relevant(m)]
    return sorted(picked, key=lambda m: m["last_seen_on"], reverse=True)[:MAX_CANDIDATES]


def classify_event(client, event, candidates):
    listing = "\n".join(
        f"{i}. {m['title']} | issuer: {m['issuer']} | targets: {', '.join(m['targets'])} | "
        f"products: {', '.join(m['products']) or 'broad'} | status: {m['status']}"
        + (f" | rate: {m['current_rate']}" if m.get("current_rate") else "")
        + (f" | scheduled: {m['scheduled_for']}" if m.get("scheduled_for") else "")
        for i, m in enumerate(candidates)
    ) or "(none yet)"
    response = client.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=4000,
        system=SYSTEM_PROMPT,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": LINK_SCHEMA}},
        messages=[{
            "role": "user",
            "content": (
                f"EXISTING MEASURES:\n{listing}\n\n"
                f"ARTICLE (published {event['event_date']}):\nTitle: {event['title']}\n\n"
                f"{(event.get('raw_content') or '')[:6000]}"
            ),
        }],
    )
    usage = response.usage
    if response.stop_reason != "end_turn":
        return None, usage
    text = next((b.text for b in response.content if b.type == "text"), None)
    return (json.loads(text)["links"] if text else None), usage


# ---------- Applying links ----------

def apply_links(event, links, candidates, ledger, rejections):
    """Validate Claude's links against the source text and add them to the ledger. Returns what was linked."""
    source = f"{event['title']}\n{event.get('raw_content') or ''}"
    applied = []
    for link in links:
        rate, deadline = link["rate"].strip(), link["deadline"].strip()
        if rate and not verify_rate(rate, link["rate_quote"], source):
            rejections.append({"event": event["title"], "kind": "rate", "value": rate, "quote": link["rate_quote"]})
            rate = ""
        if deadline and not verify_deadline(deadline, link["deadline_quote"], source):
            rejections.append({"event": event["title"], "kind": "deadline", "value": deadline, "quote": link["deadline_quote"]})
            deadline = ""

        n = link["measure_number"]
        if 0 <= n < len(candidates):
            measure = candidates[n]
        elif n == -1 and link["stage"] != "mentioned":
            new = link["new_measure"]
            authority = new["legal_authority"].strip()
            if authority and not verify_authority(authority, source):
                rejections.append({"event": event["title"], "kind": "legal_authority", "value": authority, "quote": ""})
                authority = ""
            measure = {
                "slug": slugify(new["title"], {m["slug"] for m in ledger}),
                "title": new["title"], "issuer": new["issuer"] or "United States",
                "targets": new["targets"], "products": new["products"],
                "legal_authority": authority or None, "timeline": [],
            }
            ledger.append(measure)
        else:
            continue  # bad number, or a new measure with nothing to report
        if any(r["event_id"] == event["id"] for r in measure["timeline"]):
            continue  # one link per event per measure (the table's primary key)

        measure["timeline"].append({
            "event_id": event["id"], "event_title": event["title"], "event_date": event["event_date"],
            "stage": link["stage"],
            "reported_rate": rate or None, "rate_quote": link["rate_quote"] if rate else None,
            "reported_deadline": deadline or None, "deadline_quote": link["deadline_quote"] if deadline else None,
        })
        measure.update(recompute_measure(measure["timeline"]))
        measure["last_seen_on"] = max(r["event_date"] for r in measure["timeline"])
        applied.append((measure, measure["timeline"][-1]))
    return applied


# ---------- Dry run ----------

def write_review(path, ledger, unlinked, rejections, usage_total, n_events, skipped=()):
    lines = [f"# Measures dry run ({n_events} events)\n",
             f"{len(ledger)} measures, {len(unlinked)} events linked to nothing, {len(skipped)} routine filings skipped, "
             f"{len(rejections)} numbers rejected.\n",
             f"Tokens: {usage_total['input']:,} input, {usage_total['output']:,} output.\n"]
    for m in sorted(ledger, key=lambda m: (-len(m["timeline"]), m["title"])):
        lines.append(f"\n## {m['title']}")
        lines.append(f"issuer: {m['issuer']} | targets: {', '.join(m['targets'])} | products: {', '.join(m['products']) or 'broad'}"
                     f" | authority: {m['legal_authority'] or '-'}")
        lines.append(f"**status: {m['status']}** | rate: {m['current_rate'] or '-'} | scheduled: {m['scheduled_for'] or '-'}"
                     f" | delays: {m['delay_count']} | took effect: {m['took_effect_on'] or '-'}\n")
        for r in sorted(m["timeline"], key=lambda r: r["event_date"]):
            lines.append(f"- {r['event_date']} **{r['stage']}**: {r['event_title']}")
            if r["reported_rate"]:
                lines.append(f"  - rate {r['reported_rate']}: \"{r['rate_quote']}\"")
            if r["reported_deadline"]:
                lines.append(f"  - deadline {r['reported_deadline']}: \"{r['deadline_quote']}\"")
    lines.append("\n## Rejected numbers (dropped to null)\n")
    lines += [f"- {r['kind']} `{r['value']}` in \"{r['event'][:80]}\": quote \"{r['quote']}\"" for r in rejections] or ["(none)"]
    lines.append("\n## Events linked to nothing\n")
    lines += [f"- {e['event_date']}: {e['title']}" for e in unlinked] or ["(none)"]
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


MEASURE_COLUMNS = ("slug", "title", "issuer", "targets", "products", "legal_authority", "status", "current_rate",
                   "scheduled_for", "first_seen_on", "took_effect_on", "delay_count")
EVENT_COLUMNS = "id,title,event_date,raw_content,countries,source_type"


def load_ledger(supabase):
    """Every saved measure with its timeline, in the same shape the dry run builds in memory."""
    measures = supabase.table("measures").select("*").limit(10000).execute().data
    links = (supabase.table("measure_events")
             .select("*, tariff_events(title, event_date)").limit(100000).execute().data)
    by_id = {m["id"]: {**m, "timeline": []} for m in measures}
    for l in links:
        ev = l.pop("tariff_events") or {}
        by_id[l["measure_id"]]["timeline"].append(
            {**l, "event_title": ev.get("title"), "event_date": ev.get("event_date"), "deadline_quote": None})
    ledger = list(by_id.values())
    for m in ledger:
        m["last_seen_on"] = max((r["event_date"] for r in m["timeline"]), default=m["first_seen_on"])
    return ledger


def save(supabase, applied):
    """Write the new links and the recomputed measures. The CHECK constraints are the last line of defense."""
    for measure, row in applied:
        fields = {k: measure.get(k) for k in MEASURE_COLUMNS}
        if measure.get("id"):
            supabase.table("measures").update({**fields, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", measure["id"]).execute()
        else:
            measure["id"] = supabase.table("measures").insert(fields).execute().data[0]["id"]
        supabase.table("measure_events").upsert({
            "measure_id": measure["id"], "event_id": row["event_id"], "stage": row["stage"],
            "reported_rate": row["reported_rate"], "rate_quote": row["rate_quote"],
            "reported_deadline": row["reported_deadline"],
        }).execute()


def process_events(events, ledger, write=False, supabase=None, client=None):
    """Classify events oldest first. With write=True each event's links are saved before the next one,
    so a crash halfway loses nothing that was already done."""
    import anthropic
    client = client or anthropic.Anthropic()
    rejections, unlinked, skipped = [], [], []
    usage_total = {"input": 0, "output": 0}
    linked_events = {r["event_id"] for m in ledger for r in m["timeline"]}
    for i, event in enumerate(sorted(events, key=lambda e: e["event_date"]), 1):
        tag = f"[{i}/{len(events)}]"
        if event["id"] in linked_events:
            continue  # already classified on an earlier run
        if event.get("source_type") == "federal_register" and ROUTINE_FILING.search(event["title"]):
            skipped.append(event)
            print(f"{tag} routine filing, skipped: {event['title'][:60]}")
            continue
        candidates = candidate_measures(ledger, event.get("countries"))
        try:
            links, usage = classify_event(client, event, candidates)
        except anthropic.BadRequestError as e:
            if "credit balance" in str(e):
                raise SystemExit("Stopped: Anthropic API credits are used up. Add credits and re-run.")
            print(f"{tag} failed: {e}")
            continue
        except Exception as e:
            print(f"{tag} failed: {e}")
            continue
        usage_total["input"] += usage.input_tokens
        usage_total["output"] += usage.output_tokens
        applied = apply_links(event, links or [], candidates, ledger, rejections)
        if write and applied:
            save(supabase, applied)
        if not applied:
            unlinked.append(event)
        summary = "; ".join(f"{r['stage']} -> {m['title'][:50]}" for m, r in applied) or "no measure"
        print(f"{tag} {event['title'][:60]}\n    {summary}")
    return rejections, unlinked, skipped, usage_total


def classify_new_events(events):
    """Pipeline hook: classify freshly saved events into measures and save them. Never raises."""
    try:
        from db import supabase
        # Reuse the pipeline's client: under Workload Identity Federation the GitHub token
        # can be exchanged only once, so a second anthropic.Anthropic() would be rejected.
        from analyze import client
        ledger = load_ledger(supabase)
        before = len(ledger)
        rejections, _, _, usage = process_events(events, ledger, write=True, supabase=supabase, client=client)
        print(f"Measures: {len(ledger) - before} new, {len(rejections)} unsupported numbers dropped "
              f"({usage['input']:,} in / {usage['output']:,} out tokens)")
    except SystemExit as e:
        print(f"Measures skipped: {e}")
    except Exception as e:
        print(f"Measures step failed, events are still saved: {e}")


def run(sample, write):
    from db import supabase
    events = (supabase.table("tariff_events").select(EVENT_COLUMNS)
              .order("event_date", desc=True).order("created_at", desc=True)
              .limit(sample).execute().data)
    ledger = load_ledger(supabase) if write else []
    rejections, unlinked, skipped, usage = process_events(events, ledger, write=write, supabase=supabase)
    write_review("measures_review.md", ledger, unlinked, rejections, usage, len(events), skipped)
    print(f"\n{len(ledger)} measures, {len(rejections)} numbers rejected. "
          f"Tokens: {usage['input']:,} in / {usage['output']:,} out. Review: measures_review.md"
          + ("" if write else " (dry run: nothing saved)"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=50, help="how many of the most recent events")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="classify in memory, save nothing")
    mode.add_argument("--write", action="store_true", help="save measures to Supabase")
    args = parser.parse_args()
    run(args.sample, args.write)
