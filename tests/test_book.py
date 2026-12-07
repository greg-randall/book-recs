import unicodedata

import pytest

from book import (Book, SearchResult, SimilarResult, author_matches, find_book, normalise, pick_seed, same_book,
                  title_tier, same_author)


def b(title, *authors, id="1", rank=1):
    return Book(rank=rank, id=id, title=title, authors=list(authors))


def test_book_dict_has_every_field():
    assert list(b("T", "A").to_dict()) == [
        "rank", "id", "title", "authors", "url", "language", "rating", "ratings_count", "readers_count",
        "series", "series_position", "narrators", "isbns", "asin", "description", "genres", "alternative_titles",
        "year", "duration_minutes", "cover_url", "raw"]
    assert b("T", "A").to_dict()["rating"] is None and b("T", "A").to_dict()["raw"] == {}


def test_result_dicts():
    similar = SimilarResult(source="x").to_dict()
    assert list(similar) == ["source", "seed", "error", "returned", "available", "limited_by_config",
                             "matched_on_title_only", "shared_with_others", "results"]
    assert similar["seed"] == {"asked": None, "matched": None} and similar["returned"] == 0
    assert list(SearchResult(source="x").to_dict()) == ["source", "error", "results"]


def test_filled_result_dicts():
    asked = {"title": "T", "author": "A"}
    similar = SimilarResult(source="x", asked=asked, matched=b("T", "A", id="9"), results=[b("U", "B")]).to_dict()
    assert similar["seed"] == {"asked": asked, "matched": {"id": "9", "title": "T", "authors": ["A"]}}
    assert similar["returned"] == 1 and similar["results"] == [b("U", "B").to_dict()]
    assert SearchResult(source="x", results=[b("U", "B")]).to_dict()["results"] == [b("U", "B").to_dict()]


def test_matching_names_and_titles():
    assert same_book(b("The Hobbit", "J.R.R. Tolkien"), b("The Hobbit", "JRR Tolkien"))
    assert same_book(b("Les Misérables", "Víctor Hugo"), b("Les Miserables", "Victor Hugo"))
    assert same_book(b("Dune (Dune, #1)", "Frank Herbert"), b("Dune", "Frank Herbert"))
    assert same_book(b("Wool: A Novel", "Hugh Howey"), b("Wool", "Hugh Howey"))
    assert not same_book(b("Dune", "Frank Herbert"), b("Dune Messiah", "Frank Herbert"))
    assert not same_book(b("Gone", "Michael Grant"), b("Gone", "Lisa Gardner"))
    assert not same_book(b("Dune"), b("Dune"))


def test_non_latin_titles_keep_their_text():
    assert normalise("Мастер и Маргарита") == "мастер и маргарита"
    assert not same_book(b("ノルウェイの森", "村上春樹"), b("海辺のカフカ", "村上春樹"))
    assert not same_book(b("!!!", "A"), b("???", "A"))
    assert not same_book(b("T", "???"), b("T", "!!!"))
    assert normalise("채식주의자") == "채식주의자"
    assert normalise("दिन") != normalise("दान")


def test_marks_outside_latin_and_greek_are_kept():
    pairs = [("パパ", "ハハ"), ("がき", "かき"), ("Край", "Краи"), ("мой", "мои"), ("कर्म", "करम"), ("กุ", "ก")]
    for first, second in pairs:
        assert normalise(first) != normalise(second), (first, second)
        assert not same_book(b(first, "A"), b(second, "A")), (first, second)
        assert same_book(b(first, "A"), b(unicodedata.normalize("NFD", first), "A")), first
    assert normalise("Край") == "край"


def test_latin_and_greek_accents_are_dropped():
    assert normalise("Les Misérables İ") == "les miserables i"
    assert normalise("Οδύσσεια") == normalise("Οδυσσεια")


def test_different_subtitles_are_different_books():
    assert not same_book(b("Dune: Part One", "A"), b("Dune: Part Two", "A"))


def test_find_book():
    target = b("Wool", "Hugh Howey")
    long = b("Wool: A Novel", "Hugh Howey", id="2")
    other = b("Wool: The Graphic Novel", "Hugh Howey", id="3")
    exact = b("Wool", "Hugh Howey", id="4")
    assert find_book(target, [long, exact]).id == "4"
    assert find_book(target, [long]).id == "2"
    assert find_book(target, [long, other]).id == "2"  # "A Novel" is only advertising
    assert find_book(target, [b("Wool: Omnibus", "Hugh Howey"), other]) is None
    assert find_book(long, [exact]).id == "4"
    assert find_book(long, [exact, b("WOOL", "Hugh Howey", id="5")]).id == "4"
    assert find_book(target, [long, b("Wool: a novel", "Hugh Howey", id="6")]).id == "2"
    assert find_book(target, [b("Wool", "Someone Else")]) is None
    assert find_book(target, []) is None


def test_pick_seed():
    books = [b("Summary of Project Hail Mary", "Quick Reads", id="1"), b("Project Hail Mary", "Andy Weir", id="2")]
    assert pick_seed(books, None).id == "1"
    assert pick_seed(books, "andy weir").id == "2"
    assert pick_seed(books, "Weir").id == "2"
    assert pick_seed(books, "Frank Herbert") is None
    assert pick_seed([], None) is None
    assert not author_matches("And", books[1])
    assert not author_matches("???", books[1])


def test_pick_seed_ranks_title_then_popularity():
    def c(id, title, *authors, readers=None, alt=None):
        return Book(rank=1, id=id, title=title, authors=list(authors), readers_count=readers, alternative_titles=alt)

    asked = "Harry Potter and the Sorcerer's Stone"
    guide = c("guide", asked + ": Spark Notes", "SparkNotes", "J.K. Rowling", readers=10)
    real = c("real", "Harry Potter and the Philosopher's Stone", "J.K. Rowling", readers=18560, alt=[asked])
    small = c("small", asked, "J.K. Rowling", readers=6)
    big = c("big", asked, "J.K. Rowling", readers=600)
    assert pick_seed([guide, real], "J.K. Rowling", asked) is real
    assert pick_seed([guide, real, small, big], "J.K. Rowling", asked) is big
    assert pick_seed([guide, real], None, asked) is guide  # alternative titles need an author
    other = c("other", "Something Else", "J.K. Rowling", readers=999999)
    assert pick_seed([c("first", "Unrelated", "J.K. Rowling"), other], None, asked).id == "first"
    assert same_book(c("a", asked, "J.K. Rowling"), real)
    assert not same_book(c("a", asked, "Someone"), real)


@pytest.mark.parametrize("subtitle, same", [
    ("PEN/Malamud Award-Winning Literary Short Stories", True), ("A Novel", True), ("The Bestselling Classic", True),
    ("A Reese's Book Club Pick", True), ("Armchair Travel for the Mind", False), ("A Novel of the Plague", False),
    ("Messiah", False)])
def test_advertising_subtitles_are_ignored(subtitle, same):
    assert (title_tier("Changing Planes", f"Changing Planes: {subtitle}") == 1) is same


@pytest.mark.parametrize("title, same", [
    ("Dune, Book 1", True), ("Dune, book 2.5", True), ("Dune, Book 1: A Novel", True), ("Dune, Book One", False),
    ("Dune, Bookbinder", False)])
def test_a_series_number_after_the_title_is_ignored(title, same):
    assert (title_tier("Dune", title) == 1) is same


@pytest.mark.parametrize("a, b, same", [
    ("Kurt Vonnegut", "Kurt Vonnegut Jr.", True), ("James Jr. Tiptree", "James Tiptree Jr.", True),
    ("Mary Shelley", "Mary Wollstonecraft Shelley", True), ("Cixin Liu", "Liu Cixin", True),
    ("J.K. Rowling", "J. K. Rowling", True), ("Le Guin, Ursula K.", "Ursula Le Guin", True),
    ("James S. A. Corey", "James Samuel Adams Corey", True), ("村上春樹", "村上春樹", True),
    ("Robert Anton Wilson", "Robert Charles Wilson", False), ("John Smith", "Jane Smith", False),
    ("Homer", "Homer Simpson", False), ("", "", False)])
def test_same_author(a, b, same):
    assert same_author(a, b) is same and same_author(b, a) is same


@pytest.mark.parametrize("longer, joins", [
    ("Kalpa Imperial: The Greatest Empire", True), ("Kalpa Imperial: The Lost Files: Zero Hour", False),
    ("Kalpa Imperial (Saga: One): The Greatest Empire", True), ("Kalpa Imperial: The Greatest Empire: A Novel", True)])
def test_a_title_with_two_subtitles_does_not_match_its_short_form(longer, joins):
    assert title_tier("Kalpa Imperial", longer) == title_tier(longer, "Kalpa Imperial") == (2 if joins else 3)


@pytest.mark.parametrize("a, b", [("Stanisław Lem", "Stanislaw Lem"), ("Søren Kierkegaard", "Soren Kierkegaard"),
                                  ("Đặng Thùy Trâm", "Dang Thuy Tram"), ("Stanis?aw Lem", "Stanisław Lem"),
                                  ("Karel ?apek", "Karel Čapek"), ("Y?ko Ogawa", "Ogawa Yōko"),
                                  ("Antoine de Saint-Exup?ry", "Antoine de Saint-Exupéry")])
def test_letters_with_strokes_and_lost_letters(a, b):
    assert same_author(a, b) and same_author(b, a)


@pytest.mark.parametrize("a, b", [("Stanis?aw Lem", "Stanisaw Lem"), ("Y?ko Ogawa", "Yoshiko Ogawa"),
                                  ("Why? Not", "Whya Not")])
def test_a_lost_letter_is_exactly_one_letter(a, b):
    assert not same_author(a, b)


def test_an_asked_name_finds_a_garbled_one():
    book = Book(rank=1, id="1", title="T", authors=["Karel ?apek"])
    assert author_matches("Capek", book) and author_matches("Karel Čapek", book) and not author_matches("Cap", book)


def test_other_scripts_are_not_rewritten():
    assert normalise("Станислав Лем") == "станислав лем" and normalise("Æsop — Straße") == "aesop strasse"
