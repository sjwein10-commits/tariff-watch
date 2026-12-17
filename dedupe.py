"""Offline title cleaning and near-duplicate detection for news headlines.

Wire stories get republished by many outlets with small edits ("Trump" vs "President Trump",
reordered clauses, an outlet name tacked on). Exact title matching misses those; this module
catches the close rewrites for free, before the paid Claude check looks at what's left.
It is deliberately strict: a missed duplicate costs one extra analysis, but a false match
would silently drop a real story.
"""
import re

# Words that carry no meaning about which story it is
STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "for", "with", "by", "from",
    "as", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those",
    "after", "over", "into", "amid", "about", "than", "up", "out", "new", "says", "say", "said",
    "will", "would", "could", "may", "can", "has", "have", "had", "not", "no", "what", "how", "why",
    "who", "president", "report", "reports", "news", "live", "update", "updates", "exclusive",
}
# Spellings that mean the same thing in tariff headlines
SYNONYMS = {"u.s.": "us", "u.s": "us", "usa": "us", "america": "us", "american": "us",
            "united states": "us", "e.u.": "eu", "european union": "eu", "u.k.": "uk", "britain": "uk"}

SIMILARITY_THRESHOLD = 0.6  # tuned on a month of saved headlines; see test_dedupe.py
MIN_TOKENS = 4              # very short headlines share words by chance, so never match them


def clean_title(title, source=None):
    """Strip the outlet name that Google News appends, e.g. 'Deal signed - Reuters'.
    With the feed's <source> name we strip it exactly (even if it repeats or contains a hyphen);
    without one, fall back to dropping a trailing ' - Outlet'."""
    title = (title or "").strip()
    if source:
        suffix = re.compile(r"\s+[-|–—]\s+" + re.escape(source.strip()) + r"\s*$", re.IGNORECASE)
        while suffix.search(title):
            title = suffix.sub("", title)
        return title
    return re.sub(r"\s+-\s+[^-]+$", "", title)


def title_tokens(title):
    """The meaningful words of a headline, normalized so small rewrites compare equal."""
    text = title.lower()
    for phrase, repl in SYNONYMS.items():
        if " " in phrase or "." in phrase:
            text = text.replace(phrase, repl)
    words = re.findall(r"[a-z0-9$%]+", text.replace("’", "'").replace("'s", ""))
    tokens = set()
    for w in words:
        w = SYNONYMS.get(w, w)
        if w in STOPWORDS or len(w) < 2:
            continue
        # Crude plural/verb stemming: tariffs -> tariff, signs -> sign, talks -> talk
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        tokens.add(w)
    return tokens


def similarity(a, b):
    """Jaccard similarity of two token sets: shared words / all words."""
    if len(a) < MIN_TOKENS or len(b) < MIN_TOKENS:
        return 0.0
    return len(a & b) / len(a | b)


def find_near_duplicates(candidates, recent, threshold=SIMILARITY_THRESHOLD):
    """Indexes of candidate titles that closely match a recent saved title or an earlier candidate.
    Returns {index: matched_title} so the caller can log what each one repeated."""
    known = [(t, title_tokens(t)) for t in recent]
    dupes = {}
    for i, title in enumerate(candidates):
        tokens = title_tokens(title)
        match = next((t for t, k in known if similarity(tokens, k) >= threshold), None)
        if match is not None:
            dupes[i] = match
        else:
            known.append((title, tokens))  # only kept titles can be matched by later ones
    return dupes
