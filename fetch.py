import json
import requests
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import quote, urlparse

import trafilatura
from lxml import html as lxml_html

from dedupe import clean_title

MAX_TEXT_CHARS = 6000
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
}


def fetch_federal_register(days_back=7):
    since = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    resp = requests.get(
        "https://www.federalregister.gov/api/v1/documents.json",
        params={
            "conditions[term]": "tariff",
            "conditions[publication_date][gte]": since,
            "per_page": 50,
            "order": "newest",
            "fields[]": ["title", "publication_date", "html_url", "abstract", "raw_text_url"],
        },
        timeout=15,
    )
    try:
        resp.raise_for_status()
    except requests.exceptions.HTTPError as e:
        print(f"  Federal Register unavailable: {e}")
        return []

    events = []
    for r in resp.json().get("results", []):
        events.append({
            "title": r.get("title", ""),
            "event_date": r.get("publication_date", ""),
            "source_url": r.get("html_url", ""),
            "source_type": "federal_register",
            "raw_content": r.get("abstract") or r.get("title", ""),
            "full_text_url": r.get("raw_text_url"),
        })
    return events


def fetch_google_news(days_back=7):
    queries = [
        "Trump tariff",
        "US tariff impact consumers",
        "US trade war",
        "import tariff prices",
        "Section 232 tariff",
        "retaliatory tariffs United States",
        "trade deal tariffs",
    ]

    seen_urls = set()
    events = []
    cutoff = datetime.now() - timedelta(days=days_back)

    for query in queries:
        try:
            resp = requests.get(
                "https://news.google.com/rss/search",
                params={"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"},
                timeout=15,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()

            root = ET.fromstring(resp.content)
            items = root.findall(".//item")

            for item in items:
                url   = (item.findtext("link") or "").strip()
                title = (item.findtext("title") or "").strip()
                pub   = (item.findtext("pubDate") or "").strip()
                desc  = (item.findtext("description") or "").strip()
                outlet = (item.findtext("source") or "").strip()

                if not url or url in seen_urls:
                    continue

                # Parse date
                try:
                    pub_dt = datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %Z")
                except ValueError:
                    pub_dt = datetime.now()

                if pub_dt < cutoff:
                    continue

                seen_urls.add(url)
                events.append({
                    "title": clean_title(title, outlet),
                    "event_date": pub_dt.strftime("%Y-%m-%d"),
                    "source_url": url,
                    "source_type": "news",
                    "raw_content": desc or title,
                })

        except Exception as e:
            print(f"  Google News fetch failed for '{query}': {e}")

    return events


def fetch_news(days_back=7):
    api_key = os.environ.get("NEWS_API_KEY")
    if not api_key:
        return []

    since = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%S")
    resp = requests.get(
        "https://newsapi.org/v2/everything",
        params={
            "q": '"US tariff" OR "trade tariff" OR "import tariff"',
            "language": "en",
            "sortBy": "publishedAt",
            "from": since,
            "pageSize": 20,
            "apiKey": api_key,
        },
        timeout=15,
    )
    try:
        resp.raise_for_status()
    except requests.exceptions.HTTPError as e:
        print(f"  NewsAPI unavailable: {e}")
        return []

    events = []
    for a in resp.json().get("articles", []):
        events.append({
            "title": a.get("title", ""),
            "event_date": (a.get("publishedAt") or "")[:10],
            "source_url": a.get("url", ""),
            "source_type": "news",
            "raw_content": " ".join(filter(None, [a.get("description"), a.get("content")])),
        })
    return events


def decode_google_news_url(url):
    # Google News RSS links point at a page that forwards the browser with JavaScript,
    # so requests never reaches the article. The page holds a signed token; posting it
    # back to Google's batchexecute endpoint returns the real article URL.
    article_id = urlparse(url).path.split("/")[-1]
    page = requests.get(f"https://news.google.com/rss/articles/{article_id}", headers=BROWSER_HEADERS, timeout=10)
    page.raise_for_status()
    div = lxml_html.fromstring(page.text).xpath("//c-wiz/div[@jscontroller]")[0]
    sig, ts = div.get("data-n-a-sg"), div.get("data-n-a-ts")
    inner = (
        '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
        f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{article_id}",{ts},"{sig}"]'
    )
    resp = requests.post(
        "https://news.google.com/_/DotsSplashUi/data/batchexecute",
        data="f.req=" + quote(json.dumps([[["Fbv4je", inner]]])),
        headers={**BROWSER_HEADERS, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
        timeout=10,
    )
    resp.raise_for_status()
    return json.loads(json.loads(resp.text.split("\n\n")[1])[0][2])[1]


def fetch_article_text(url):
    resp = requests.get(url, headers=BROWSER_HEADERS, timeout=10)
    resp.raise_for_status()
    # trafilatura keeps the article body and drops menus, ads and footers
    return trafilatura.extract(resp.text) or ""


def add_full_text(event):
    """Swap the short RSS snippet or abstract for the real document text when we can get it.
    Sets content_source to 'article' or 'snippet' (paywalled/blocked sites stay 'snippet')."""
    event = dict(event)
    full_text_url = event.pop("full_text_url", None)
    try:
        if event["source_type"] == "federal_register" and full_text_url:
            text = requests.get(full_text_url, timeout=10).text
            text = re.sub(r"<[^>]+>", " ", text)  # raw_text_url wraps plain text in <pre>
        elif "news.google.com" in event["source_url"]:
            real_url = decode_google_news_url(event["source_url"])
            event["source_url"] = real_url  # link readers to the outlet, not Google's redirect page
            text = fetch_article_text(real_url)
        else:
            text = fetch_article_text(event["source_url"])
        text = re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", text)).strip()
        if len(text) > len(event.get("raw_content") or "") + 300:
            event["raw_content"] = text[:MAX_TEXT_CHARS]
            event["content_source"] = "article"
            return event
    except Exception as e:
        print(f"    Full text unavailable ({type(e).__name__}): {event['title'][:60]}")
    event["content_source"] = "snippet"
    return event
