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
    tokens = set(tokenize(title, 32))
    if not tokens or not words:
        return 0.0
    total = 0.0
    for word in words:
        if word in tokens:
            total += 1
            continue
        best = 0.0
        for token in tokens:
            # Even a perfect match of the shorter string cannot exceed this bound.
            if 2 * min(len(word), len(token)) < max(best, 0.65) * (
                len(word) + len(token)
            ):
                continue
            matcher = SequenceMatcher(None, word, token, autojunk=False)
            if matcher.quick_ratio() >= max(best, 0.65):
                best = max(best, matcher.ratio())
        if best < 0.65:
            return 0.0
        total += best
    average = total / len(words)
    return average if average >= 0.72 else 0.0


def fragments(words):
    fragments = []
    for word in sorted((w for w in words if len(w) >= 4), key=len, reverse=True)[:3]:
        for start in (0, (len(word) - 3) // 2, len(word) - 3):
            fragment = word[start : start + 3]
            if fragment not in fragments:
                fragments.append(fragment)
    return fragments
