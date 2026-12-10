import json

import anthropic

client = anthropic.Anthropic()

SYSTEM_PROMPT = "You are an international trade economist and investment analyst who specializes in US tariff policy and its effects on prices, supply chains, equities, and global trade relationships. When analyzing events, be specific — name real companies, tickers, ETFs, and commodities. NUMBERS RULE: only state a number (dollar amount, percentage, tariff rate, price change, CPI effect, trade volume) if that exact figure appears in the source content you are given. Never estimate, extrapolate, or recall figures from memory. If the source gives no figure, describe the direction and scale in words (e.g. 'likely to raise appliance prices', 'a modest effect on inflation')."

ANALYSIS_TOOL = {
    "name": "store_tariff_analysis",
    "description": "Store structured analysis of a US tariff event",
    "input_schema": {
        "type": "object",
        "properties": {
            "products": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Affected product categories, e.g. ['Steel', 'Aluminum']",
            },
            "countries": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Affected countries, e.g. ['China', 'Canada']",
            },
            "tariff_rate_change": {
                "type": "string",
                "description": "Rate change as stated in the source, e.g. '0% → 25%' or 'New 10% baseline'. If the source states no rate, write 'Not stated'.",
            },
            "trade_value_billions": {
                "type": "number",
                "description": "Annual trade value affected in billions USD, ONLY if the source content states this figure. Omit this field otherwise; do not estimate.",
            },
            "claude_summary": {
                "type": "string",
                "description": "3 sentences: what happened, who is directly affected, and the immediate economic consequence.",
            },
            "claude_impact_score": {
                "type": "integer",
                "description": "Impact score 1 (minor procedural change) to 10 (historic, economy-wide effect)",
            },
            "claude_impact_label": {
                "type": "string",
                "enum": ["Low", "Medium", "High", "Critical"],
            },
            "affected_sectors": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Economic sectors affected, e.g. ['Automotive', 'Agriculture', 'Technology']",
            },
            "consumer_impact": {
                "type": "string",
                "description": "1-2 sentences explaining the real-world effect on everyday consumers — mention specific products. Include a price change only if the source states it.",
            },
            "retaliation_risk": {
                "type": "string",
                "description": "1-2 sentences on whether affected countries are likely to retaliate, what form it might take, and what US exports are most at risk.",
            },
            "historical_context": {
                "type": "string",
                "description": "1-2 sentences placing this in the context of US trade history — compare to prior tariff actions, trade wars, or relevant precedents.",
            },
            "story_tags": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [
                        "us-china-trade-war",
                        "canada-mexico-tensions",
                        "steel-aluminum",
                        "liberation-day",
                        "phase-one-deal",
                    ],
                },
                "description": "Story thread slugs this event belongs to. Can be empty array if none apply.",
            },
            "winners": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["category", "description"],
                },
                "description": "Industries, sectors, or company types that benefit from this tariff action. Name specific domestic producers, substitutes, or geographies that gain competitive advantage. Include 2-4 winners.",
            },
            "losers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["category", "description"],
                },
                "description": "Industries, sectors, or company types hurt by this tariff action. Include importers, manufacturers with foreign inputs, and affected end consumers. Include 2-4 losers.",
            },
            "affected_companies": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "ticker": {"type": "string"},
                        "impact": {"type": "string", "enum": ["positive", "negative", "mixed"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["name", "ticker", "impact", "reason"],
                },
                "description": "Specific publicly traded companies most affected. Include 4-8 companies with real ticker symbols. Only include companies with material impact.",
            },
            "inflation_implications": {
                "type": "string",
                "description": "2-3 sentences on the inflationary effect. Mention specific price categories and CPI components. Describe magnitude in words unless the source states a figure.",
            },
            "supply_chain_implications": {
                "type": "string",
                "description": "2-3 sentences on supply chain disruption. Which supply chains are at risk? What sourcing shifts might occur? Which regions absorb the shock?",
            },
            "stocks_to_watch": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "ticker": {"type": "string"},
                        "name": {"type": "string"},
                        "direction": {"type": "string", "enum": ["up", "down"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["ticker", "name", "direction", "reason"],
                },
                "description": "4-6 individual stocks most directly impacted. Mix of winners and losers. Use real ticker symbols.",
            },
            "etfs_affected": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "ticker": {"type": "string"},
                        "name": {"type": "string"},
                        "direction": {"type": "string", "enum": ["up", "down"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["ticker", "name", "direction", "reason"],
                },
                "description": "2-4 sector or thematic ETFs affected. E.g. XME (metals), KWEB (Chinese internet), XBI (biotech), SOXX (semiconductors).",
            },
            "commodities_affected": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "direction": {"type": "string", "enum": ["up", "down"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["name", "direction", "reason"],
                },
                "description": "Commodities impacted — steel, soybeans, oil, lithium, copper, etc. Include 1-4 relevant commodities.",
            },
        },
        "required": [
            "products",
            "countries",
            "tariff_rate_change",
            "claude_summary",
            "claude_impact_score",
            "claude_impact_label",
            "affected_sectors",
            "consumer_impact",
            "retaliation_risk",
            "historical_context",
            "story_tags",
            "winners",
            "losers",
            "affected_companies",
            "inflation_implications",
            "supply_chain_implications",
            "stocks_to_watch",
            "etfs_affected",
            "commodities_affected",
        ],
    },
}


def _strict(schema):
    # Structured outputs require additionalProperties: false on every object
    if isinstance(schema, dict):
        schema = {k: _strict(v) for k, v in schema.items()}
        if schema.get("type") == "object":
            schema["additionalProperties"] = False
    elif isinstance(schema, list):
        schema = [_strict(v) for v in schema]
    return schema


ANALYSIS_SCHEMA = _strict(ANALYSIS_TOOL["input_schema"])


def analyze_event(title, raw_content, headline_only=False):
    note = (
        "\n\nNote: the full article was unavailable; you have only the headline and a short snippet. "
        "Do not invent details: keep claims to what the headline supports and say so where it matters."
        if headline_only else ""
    )
    response = client.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=8000,
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}},
        messages=[
            {
                "role": "user",
                "content": f"Analyze this US tariff event and return the full structured analysis.\n\nTitle: {title}\n\nContent: {raw_content[:6000]}{note}",
            }
        ],
    )

    if response.stop_reason != "end_turn":
        print(f"    Analysis stopped early ({response.stop_reason})")
        return None

    text = next((b.text for b in response.content if b.type == "text"), None)
    return json.loads(text) if text else None


DEDUPE_SCHEMA = {
    "type": "object",
    "properties": {"duplicates": {"type": "array", "items": {"type": "integer"}}},
    "required": ["duplicates"],
    "additionalProperties": False,
}


def find_duplicates(candidates, recent):
    # One call per run: which new headlines report a story we already have
    # (or that an earlier new headline already covers)?
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(candidates))
    known = "\n".join(f"- {t}" for t in recent) or "(none)"
    response = client.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=4000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": DEDUPE_SCHEMA}},
        messages=[{
            "role": "user",
            "content": (
                "These are news headlines about US tariffs. Return the numbers of NEW headlines that report the same "
                "news event as an ALREADY SAVED headline, or as a lower-numbered NEW headline. Same event means the same "
                "specific development (e.g. two outlets covering China extending its tariff truce), not just the same topic. "
                "Opinion pieces and analysis with a distinct angle are not duplicates.\n\n"
                f"ALREADY SAVED:\n{known}\n\nNEW:\n{numbered}"
            ),
        }],
    )
    if response.stop_reason != "end_turn":
        return set()
    text = next((b.text for b in response.content if b.type == "text"), None)
    return {i for i in json.loads(text)["duplicates"] if 0 <= i < len(candidates)} if text else set()


RELEVANCE_SCHEMA = {
    "type": "object",
    "properties": {"irrelevant": {"type": "array", "items": {"type": "integer"}}},
    "required": ["irrelevant"],
    "additionalProperties": False,
}


def find_irrelevant(events):
    # One cheap Haiku call per run screens out articles that only mention tariffs in passing,
    # so the Sonnet analysis budget goes to real tariff news.
    numbered = "\n".join(
        f"{i}. {e['title']} | {(e.get('raw_content') or '')[:300].strip()}" for i, e in enumerate(events)
    )
    response = client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=4000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": RELEVANCE_SCHEMA}},
        messages=[{
            "role": "user",
            "content": (
                "You screen articles for a site that tracks tariffs and trade policy. Return ONLY the numbers of articles "
                "that are clearly not about tariffs or trade: e.g. crime, sports, celebrity, weather, local services, or "
                "politics where tariffs are not part of the story. When in doubt, keep it: dropping a real tariff story is "
                "worse than keeping a weak one. Keep anything where a tariff, trade deal, trade dispute, customs action, or "
                "the effect of tariffs on prices, markets, companies, or countries is part of the story, even if it is not "
                "the headline.\n\n"
                f"ARTICLES (title | snippet):\n{numbered}"
            ),
        }],
    )
    if response.stop_reason != "end_turn":
        return set()
    text = next((b.text for b in response.content if b.type == "text"), None)
    return {i for i in json.loads(text)["irrelevant"] if 0 <= i < len(events)} if text else set()
