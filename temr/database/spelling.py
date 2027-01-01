import unicodedata
from difflib import SequenceMatcher


def tokenize(text, max_words):
    text = unicodedata.normalize("NFKC", text[:512]).casefold()
    chars = (
        c if c.isalnum() or unicodedata.category(c).startswith("M") else " "
        for c in text
    )
    return [word[:40] for word in "".join(chars).split()[:max_words]]


def score(words, title):
    title_words = tokenize(title, 32)
    if not title_words:
        return 0.0
    scores = []
    for word in words:
        best = max(
            SequenceMatcher(None, word, token, autojunk=False).ratio()
            for token in title_words
        )
        if best < 0.65:
            return 0.0
        scores.append(best)
    score = sum(scores) / len(scores)
    return score if score >= 0.72 else 0.0


def fragments(words):
    fragments = []
    for word in sorted((w for w in words if len(w) >= 4), key=len, reverse=True)[:3]:
        for start in (0, (len(word) - 3) // 2, len(word) - 3):
            fragment = word[start : start + 3]
            if fragment not in fragments:
                fragments.append(fragment)
    return fragments
