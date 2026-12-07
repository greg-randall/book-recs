"""The result shape every source returns, and title/author matching."""

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml
from anyascii import anyascii
from nameparser import HumanName

SERIES_NUMBER = re.compile(r",\s*book\s+\d+(\.\d+)?\s*(?=:|$)", re.IGNORECASE)  # "Title, Book 1"
BRACKETED = re.compile(r"\([^)]*\)|\[[^\]]*\]")
# A site can send '?' where it lost a letter of a name ('Stanis?aw Lem', 'Karel ?apek'). In names, such a '?' is
# kept as LOST, a character no name uses, and matches any one character.
GARBLED = re.compile(r"\?(?=[^\W\d_])")
LOST = "\ua66e"


@dataclass
class Book:
    rank: int
    id: str
    title: str
    authors: list[str]
    url: str | None = None
    language: str | None = None
    rating: float | None = None
    ratings_count: int | None = None
    readers_count: int | None = None
    series: str | None = None
    series_position: float | None = None
    narrators: list[str] | None = None
    isbns: list[str] | None = None
    asin: str | None = None
    description: str | None = None
    genres: list[str] | None = None
    alternative_titles: list[str] | None = None
    year: int | None = None  # first published
    duration_minutes: int | None = None  # of the audiobook
    cover_url: str | None = None
    raw: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SearchResult:
    source: str
    error: str | None = None
    results: list[Book] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"source": self.source, "error": self.error, "results": [b.to_dict() for b in self.results]}


@dataclass
class SimilarResult:
    source: str
    asked: dict | None = None
    matched: Book | None = None
    error: str | None = None
    available: int | None = None
    limited_by_config: bool = False
    # True if the source names no authors, so nothing but the title says its list is for the right book.
    matched_on_title_only: bool = False
    # For such a list: how many of its titles some other source also suggests (set by resolve.py).
    shared_with_others: int | None = None
    results: list[Book] = field(default_factory=list)

    def to_dict(self) -> dict:
        matched = None
        if self.matched:
            matched = {"id": self.matched.id, "title": self.matched.title, "authors": list(self.matched.authors)}
        return {
            "source": self.source,
            "seed": {"asked": self.asked, "matched": matched},
            "error": self.error,
            "returned": len(self.results),
            "available": self.available,
            "limited_by_config": self.limited_by_config,
            "matched_on_title_only": self.matched_on_title_only,
            "shared_with_others": self.shared_with_others,
            "results": [b.to_dict() for b in self.results],
        }


def _drop_accents(text: str) -> str:
    """Remove combining marks from Latin and Greek letters. In other scripts they can make a different word."""
    kept, accented = [], False
    for c in text:
        if not unicodedata.category(c).startswith("M"):
            accented = unicodedata.name(c, "").startswith(("LATIN", "GREEK"))
        if not (accented and unicodedata.combining(c)):
            kept.append(c)
    return "".join(kept)


def _plain_latin(text: str) -> str:
    """Latin letters that are not an accented a to z (ł, ø, đ, æ) written with a to z. Other scripts are left."""
    return "".join(c if c.isascii() or not unicodedata.name(c, "").startswith("LATIN") else anyascii(c).lower()
                   for c in text)


def normalise(text: str) -> str:
    """Lower case, Latin letters without accents or strokes, no Greek accents, no bracketed notes, no punctuation.
    All scripts are kept."""
    decomposed = unicodedata.normalize("NFKD", text or "").casefold()
    plain = BRACKETED.sub(" ", _plain_latin(_drop_accents(unicodedata.normalize("NFKD", decomposed))))
    # The marks that are left (such as Indic vowel signs) are part of the word.
    words = "".join(c if c.isalnum() or unicodedata.category(c).startswith("M") else " " for c in plain).split()
    # Recompose what NFKD split: kept marks, and Korean syllables.
    return unicodedata.normalize("NFC", " ".join(w for w in words if any(c.isalnum() for c in w)))


def _name_words(name: str) -> list[str]:
    return normalise(GARBLED.sub(LOST, name or "")).split()


def _name_key(name: str) -> str:
    return "".join(_name_words(name))


def _agree(a: str, b: str) -> bool:
    """The same text, where a lost letter on either side stands for any one character."""
    return a == b or (len(a) == len(b) and all(x == y or LOST in (x, y) for x, y in zip(a, b)))


def _author_keys(book: Book) -> set[str]:
    return {_name_key(a) for a in book.authors if a} - {""}


@lru_cache(maxsize=1)
def _marketing() -> list[re.Pattern]:
    """The `marketing_subtitles` patterns of config.yaml."""
    with open(Path(__file__).resolve().parent / "config.yaml", encoding="utf-8") as handle:
        patterns = yaml.safe_load(handle).get("marketing_subtitles") or []
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _titles(title: str | None) -> tuple[str, str]:
    """The normalised full title, and the normalised part before any colon. A subtitle that is only publisher's
    advertising (`marketing_subtitles` in config.yaml) is not part of the full title."""
    plain = BRACKETED.sub(" ", unicodedata.normalize("NFKC", title or ""))
    plain = SERIES_NUMBER.sub("", plain)
    main, colon, subtitle = plain.partition(":")
    if colon and any(p.search(subtitle.strip()) for p in _marketing()):
        plain = main
    return normalise(plain), normalise(main)


def full_title(title: str | None) -> str:
    """The title as matching sees it: normalised, without bracketed notes or an advertising subtitle."""
    return _titles(title)[0]


def main_title(title: str | None) -> str:
    """The normalised part of a title before any colon."""
    return _titles(title)[1]


@lru_cache(maxsize=None)
def _name_parts(name: str) -> tuple[str, str, tuple[str, ...]] | None:
    """The first name, last name and middle names. None if the name doesn't split into first and last."""
    parsed = HumanName(name)
    first, last = _name_key(parsed.first), _name_key(parsed.last)
    return (first, last, tuple(_name_words(parsed.middle))) if first and last else None


def _middles_agree(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """True if one name has no middle names, or they are the same, allowing initials."""
    if not a or not b or "".join(a) == "".join(b):
        return True
    return len(a) == len(b) and all(x == y or (min(len(x), len(y)) == 1 and x[0] == y[0]) for x, y in zip(a, b))


def same_author(a: str, b: str) -> bool:
    """The same name; or the same first and last name, in either order, with middle names that don't contradict
    each other ('Mary Shelley' and 'Mary Wollstonecraft Shelley', 'Liu Cixin' and 'Cixin Liu')."""
    key = _name_key(a)
    if not key or not _name_key(b):
        return False
    if _agree(key, _name_key(b)):
        return True
    parts_a, parts_b = _name_parts(a), _name_parts(b)
    if not (parts_a and parts_b):
        return False
    (first, last, middle), (other_first, other_last, other_middle) = parts_a, parts_b
    either_order = ((_agree(first, other_first) and _agree(last, other_last))
                    or (_agree(first, other_last) and _agree(last, other_first)))
    return either_order and _middles_agree(middle, other_middle)


def shared_author(a: Book, b: Book) -> bool:
    return any(same_author(x, y) for x in a.authors if x for y in b.authors if y)


def author_matches(asked: str, book: Book) -> bool:
    """True if `asked` names one of the authors, in full or by whole words such as a surname."""
    words = _name_words(asked)
    if not words:
        return False
    if any(_agree(_name_key(asked), key) for key in _author_keys(book)):
        return True
    return any(all(any(_agree(w, other) for other in _name_words(a)) for w in words) for a in book.authors if a)


def _colons(title: str | None) -> int:
    """The colons in a title, not counting any inside brackets or in an advertising subtitle."""
    plain = BRACKETED.sub(" ", unicodedata.normalize("NFKC", title or ""))
    parts = SERIES_NUMBER.sub("", plain).split(":")
    return sum(not any(p.search(part.strip()) for p in _marketing()) for part in parts[1:])


def title_tier(a: str | None, b: str | None) -> int:
    """How well two titles match: 1 the same, 2 the same with a subtitle left off one of them, 3 not a match.
    A title that still has two or more colons never matches its short form: what comes before the first one is
    then usually a series, not the book's name ('I Am Number Four: The Lost Files: Zero Hour')."""
    full_a, short_a = _titles(a)
    full_b, short_b = _titles(b)
    if not full_a or not full_b:
        return 3
    if full_a == full_b:
        return 1
    left_off = (short_a == full_b and _colons(a) < 2) or (full_a == short_b and _colons(b) < 2)
    return 2 if left_off else 3


def _also_called(book: Book, title: str | None) -> bool:
    """True if `title` is one of the book's alternative titles."""
    return any(title_tier(title, other) == 1 for other in book.alternative_titles or [])


def same_title(a: Book, b: Book) -> bool:
    """The same title, or one book's title listed among the other's alternative titles."""
    return title_tier(a.title, b.title) == 1 or _also_called(a, b.title) or _also_called(b, a.title)


def same_book(a: Book, b: Book) -> bool:
    """A shared author, and the same title (alternative titles count) or the same with a subtitle left off."""
    return shared_author(a, b) and (same_title(a, b) or title_tier(a.title, b.title) == 2)


def popularity(book: Book) -> int:
    """How many readers, or failing that ratings, the site reports; -1 if neither. Only comparable within a site."""
    count = book.readers_count if book.readers_count is not None else book.ratings_count
    return -1 if count is None else count


def find_book(target: Book, candidates: list[Book]) -> Book | None:
    """The candidate that is `target`: one with the same title, else one linked by an alternative title, else one
    that matches with a subtitle left off, provided all such matches have the same title. Among equals, the most
    popular, then the site's order."""
    matches = [c for c in candidates if same_book(target, c)]
    title = _titles(target.title)[0]
    exact = [c for c in matches if _titles(c.title)[0] == title]
    linked = [c for c in matches if same_title(target, c)]
    if exact or linked:
        # Level on popularity, a title written like the target's beats one with an advertising subtitle.
        return max(exact or linked, key=lambda c: (popularity(c), normalise(c.title) == normalise(target.title)))
    return max(matches, key=popularity) if len({_titles(c.title)[0] for c in matches}) == 1 else None


def pick_seed(candidates: list[Book], author: str | None, title: str | None = None) -> Book | None:
    """The candidate that best fits what was asked.

    With an author, only books with that author among theirs count. Then by title: the exact title, then (only
    when an author was given, as such lists are untidy) an alternative title, then a match with a subtitle left
    off. Within a level the most popular wins, then the site's order. If no title matches, the site's first.
    """
    fits = [c for c in candidates if not author or author_matches(author, c)]
    if not fits:
        return None

    def level(book: Book) -> int:
        tier = title_tier(title, book.title)
        if tier == 1:
            return 1
        if author and _also_called(book, title):
            return 2
        return 3 if tier == 2 else 4

    best = min(map(level, fits))
    if best == 4:
        return fits[0]
    return max((c for c in fits if level(c) == best), key=popularity)
