# Open items

What is left to do or decide on the source modules, as of 2026-12-03. How they work is in [the README](../README.md).

## Combining

`combine.py` merges and ranks the lists. Seen in the first five live runs (2026-12-03):

- **Missed pairs:** a series name before the colon (`Dune: House Atreides` and `House Atreides`). Author spellings (reversed names, `Jr.`, extra middle names) were fixed the same day with `nameparser`.
- **Bad data:** one site gave an author as `Andy (https://app.notion.com/...)`.
- **Wrong merges:** `I Am Number Four` with `I Am Number Four: The Lost Files: Zero Hour` was fixed (a title with two colons no longer matches its short form). A spin-off with one colon can still join if no site lists it beside the original.
- **Noise:** sheet music and soundtrack-like books, graphic novels and many volumes of one series appear in lists.

Still to deal with:

- No book identifier is shared across sites, so books must be matched on title and author, and on title alone for TasteDive.
- List order is each site's own ranking. How the sites produce it is unknown to us.
- Goodreads lists held no books by the seed's author in the runs we looked at, while LibraryThing's did.
- Duplicates and editions of the seed appear within one list (LibraryThing's Harry Potter list held Latin and Ancient Greek editions of the seed).
- Non-English books appear (a few in Audible and Goodreads lists). Sites without a language field can't be filtered by it. Whether to filter at all is undecided.
- A title-only list that shares nothing with the others (TasteDive for "Changing Planes" and "Gone") is probably about another book, though that is not confirmed.
- Books already read (known to Hardcover) are not left out.

## Data to tidy

1. **Series in titles.** TasteDive (`Ready Player Two (Ready Player One, #2)`) and LibraryThing (`The Golden Compass (His Dark Materials, Book 1)`) put the series in the title. Matching ignores it; moving it into `series` and `series_position` would help display.
2. **Stray quotes** in some whatshouldireadnext titles (`"Endurance": Shackleton's ...`).
3. **Joined authors.** whatshouldireadnext search once returned `James Patterson,Michael Ledwidge` as one name.
4. **Noise entries** (box sets, piano solos, radio dramatisations, study guides). Only LibraryThing has cleanup rules (`drop_titles`); a shared list with per-source additions could cover the rest, still printing each drop.

## Data we could ask for (each needs a live check first)

1. Goodreads search requests no ratings or language, so its candidates can't be ranked by popularity. Its similar books carry no series, genres, description, year or cover.
2. whatshouldireadnext search sorts by `popularity_score` but doesn't ask for it back.
3. Hardcover's `compilation` and `canonical_id` could help drop box sets and duplicate editions.
4. readow sends `popular`, one decimal per work; it stays in `raw`. It looks like readow's own popularity measure (looked into 2026-12-03, not confirmed): its search results are ordered by it (30 Hobbit rows), its similar list is not, and its page script and FAQ never mention it. Against Hardcover reader counts for 31 books it tracked broad differences (correlation of logs 0.76) but hardly at all among the 24 similar books of one seed (0.13).

## Known small bugs and rough edges

Checked on 2026-12-03:

- readow's own data has `?` where it lost a letter (`Stanis?aw Lem`). Author names allow for it; titles (`Las c?rceles de Piranesi`) don't.
- A name written `Saint-Exupéry, Antoine de` doesn't match `Antoine de Saint-Exupéry`.
- Matching treats a zero-width non-joiner as a space.
- A free-standing accent used as an apostrophe (`O´Brien`) doesn't match `O'Brien`. Fix: drop a mark whose base is a space.
- A Goodreads or Audible entry whose title is only spaces becomes a book with an empty title instead of being reported.
- Audible summaries lose text inside `CDATA` sections (the whole summary stays in `raw`).

Noted in code review while building, not rechecked since:

- A value for the Hardcover `authorization` header that is empty or contains a line break could be mis-hidden in error messages, and `curl_cffi` silently splits or strips malformed header values.
- Goodreads: a later page without a total overwrites `available`; a non-object entry abandons the page; a missing `pageInfo` gives a bare `KeyError`.
- Search errors are not all printed as they happen.
- Hardcover: an oddly shaped series entry drops that candidate; similar-book ids sent as text would be rejected.
- The "cap cut the list" message can overstate when a site returns exactly the cap.
- Voting: grouping by identical title can chain across different authors; with three or more sources a plain short title can join a subtitled book while another subtitled form also has votes (use `--pick`); two editions listed separately (as with "Sapiens") can block a subtitle match.

## Tests still thin

- TasteDive tests use made-up replies.
- readow's reading of replies and whatshouldireadnext's search have no tests.

## Ideas, not started

- An Open Library source.
