# book-recs

# Part 1: What this is, and how to start

## What it does

You name a book you liked. This asks seven book websites "what else would someone who liked this enjoy?" and turns their answers into one ranked list.

The seven are Goodreads, Audible, Hardcover, LibraryThing, readow, TasteDive and whatshouldireadnext.

## Why

Each site only knows what its own users do, and their lists differ a lot. In one test, for *Changing Planes* by Ursula K. Le Guin, the sites suggested 219 different books between them, and only 2 appeared on three or more lists. Looking in one place misses most of what is out there.

## Quick start

It is developed and tested on Python 3.10.

1. Get the code, then install the libraries and the browser used for two of the sites:

   ```
   git clone https://github.com/greg-randall/book-recs.git
   cd book-recs
   python3 -m pip install -r requirements.txt
   python3 -m camoufox fetch
   ```

2. Get two free personal keys, one for Hardcover and one for TasteDive. First make your own key file:

   ```
   cp -n .env.example .env
   ```

   **Hardcover**

   1. Sign in or sign up at [hardcover.app](https://hardcover.app).
   2. Go to [your account's Hardcover API page](https://hardcover.app/account/api) (account settings, then Hardcover API) and click **New API Key**.
   3. Give it a name, pick an expiry, and tick the read permissions only. It needs no write permissions.
   4. Copy the key into `.env` after `HARDCOVER_API_KEY=`.

   **TasteDive**

   1. Make an account at [tastedive.com](https://tastedive.com/account/signup).
   2. Go to [the API access page](https://tastedive.com/account/api_access) and request a key.
   3. Copy it into `.env` after `TASTEDIVE_API_KEY=`.

   `.env` then has two lines like this, with your own keys:

   ```
   HARDCOVER_API_KEY=paste-your-hardcover-key-here
   TASTEDIVE_API_KEY=paste-your-tastedive-key-here
   ```

   Keep that file to yourself; git ignores it. You can skip either key: that site is then listed under the results as contributing nothing, and the others still work. If Hardcover stops working later, check whether the key has expired.

3. Ask about a book:

   ```
   python3 recommend.py "Project Hail Mary" -a "Andy Weir"
   ```

   Each site gets a line as it answers, then the combined list is shown: books suggested by more sites, and higher up their lists, come first. The full list is saved in `results/`, named after the book (here `results/project-hail-mary.md`).

   The end of a real run, cut to the first five books:

   ```
   7 of 7 sites have Project Hail Mary by Andy Weir (14s).
    #   Book                   Author          Sites   Rating standing
   ────────────────────────────────────────────────────────────────────
    1   The Martian            Andy Weir           4               99%
    2   Dungeon Crawler Carl   Matt Dinniman       4               95%
    3   Dark Matter            Blake Crouch        4               75%
    4   Artemis                Andy Weir           4                6%
    5   Recursion              Blake Crouch        4               82%
   Showing 5 of 263 books.
   ```

   **Sites** is how many of the seven suggested the book. **Rating standing** compares its ratings with other books': 99% means rated higher than 99% of those seen so far.

**Always give the author with `-a`.** Many books share a title, and the sites also list study guides, adaptations and other books under similar names, so a title alone can find the wrong book or none at all. `--all` shows the whole list on screen.

To try random books from NPR's 2011 reader poll of the top 100 science fiction and fantasy books:

```
python3 recommend.py --random 10
```

# Part 2: For the interested

## How a lookup works

1. **Search.** Every site is asked to find the title.
2. **Agree.** Websites don't share a book numbering system, so the answers are compared by title and author. Each site "votes" for its best candidate, and a book needs more than half of the votes.
3. **Fetch.** Each site that has the agreed book is asked for its similar books. All sites are searched at the same time, and then fetched at the same time; each one still gets one request at a time.
4. **Report.** Everything comes back as one JSON document, with each site's list kept separate and in that site's own order. `combine.py` then merges them.

## How the lists are combined

`combine.py` reads a saved result and asks nothing of the sites.

- **Order.** Each site that lists a book gives it `1 / (60 + position)` points, and the points are added (reciprocal rank fusion). Ratings, genres and so on don't change the order.
- **The book you asked about** is left out, in the editions that can be recognised, and each one removed is listed.
- **A TasteDive list** that shares no title with another site is left out, and that is reported.
- **Nothing else is dropped.** Box sets, study guides, other books by the same author and other languages all stay.
- **Details** (ratings, readers, series, year, genres and so on) are shown for each site separately, never blended.
- **Rating standing** is the one blended number: how a book's ratings compare with other books on the same site, averaged over Goodreads, Hardcover and Audible (Audible's story rating, so narration doesn't count). 90% means rated higher than 90% of the books seen on those sites. It is blank when none of the three rates the book.

### Where the merging goes wrong

The sites share no ID number for a book, so entries are matched by comparing titles and author names as text. That fails in two ways:

- **One book appears twice.** One site writes `Dune: House Atreides`, putting the series name first, and another writes just `House Atreides`. They stay two entries, each credited with only some of the sites, so both rank lower than the book should.
- **Two books become one.** Sites often leave off a subtitle, so `Title` and `Title: Subtitle` by the same author are treated as one book when only one longer title fits and no site lists both. If the longer one is really a different book, such as a follow-up, it is folded into the original and its sites are counted for the wrong book.

## The `recommend.py` command

This is the one to use. It looks the book up, combines the lists and shows the result as a table.

| Option | Effect |
|---|---|
| `-a`, `--author` | Narrow the search by author |
| `--top N`, `--all` | How many books to show on screen (25 unless you say) |
| `--random N`, `--seed S` | N random books from `data/npr-top-100-sff.csv`; the seed repeats a choice. Where NPR lists a series, the `lookup_title` column names the book looked up, usually the first, chosen by hand |
| `--pick source=id` | Choose the book when the sites disagree |
| `--fresh` | Ask the sites again instead of using saved replies |

For each book it saves, in `results/`: the readable list (`.md`), the combined data (`.combined.json`), the raw lookup (`.result.json`) and the detailed messages (`.log`). A later lookup of the same title replaces them.

## `resolve.py` and `combine.py`

`recommend.py` does two jobs that can also be run separately. Both print JSON, for feeding other programs, with messages on stderr.

| Command | Job | Contacts the sites |
|---|---|---|
| `resolve.py` | Find the book on every site, vote, and fetch each site's similar books, kept as separate lists | Yes |
| `combine.py` | Merge a saved result from `resolve.py` into one ranked list, and write a readable copy in `results/` | No |
| `recommend.py` | Both, with progress and a table instead of JSON | Yes |

```
python3 resolve.py "Dune" -a "Frank Herbert" > result.json
python3 combine.py result.json > combined.json
```

Use the two halves to feed another program, or to combine a saved result again without asking the sites.

## When the sites don't agree

The lookup stops, shows each site's candidates, and prints what to add to your command to choose one:

```
python3 recommend.py "Gone" -a "Michael Grant" --pick goodreads=<id>
```

`--pick` may be given once per site, and works the same on `resolve.py`.

| `status` in the saved result | Meaning | Exit code |
|---|---|---|
| `agreed` | More than half of the voting sites chose the same book, or you used `--pick` | 0 |
| `unconfirmed` | Only one site found anything | 0 |
| `disagreement` | No book has a majority; nothing was fetched | 2 |
| `failed` | No site found the book, or a `--pick` id was not found | 1 |

With `--random`, the exit code is 1 if any of the books gave no list.

Agreement is not proof: every site may favour a famous book when you meant an obscure one with the same title.

## The sites

| Site | How it is reached | Key needed | Similar books returned in 21 test lookups | Worth knowing |
|---|---|---|---|---|
| Goodreads | Unofficial internal API | A public site key, collected automatically | 34 to 110 | |
| Audible | Public catalogue API | No | 0 to 45 | Lists audiobooks only |
| Hardcover | Official API | Yours, in `.env` | 0 to 100, usually 100 | The richest details |
| LibraryThing | Web pages in a browser | No | 50 to 117 | Slower; also lists films and games, which are filtered out |
| readow | The endpoints its web page uses | No | 25 to 30 | Searches by title only |
| TasteDive | API | Yours, in `.env` | 20 each | Names no authors (see below) |
| whatshouldireadnext | Search API, then the book page in a browser | A public site key, collected automatically | 5 each | Short lists |

The counts are for lookups where the site found the book.

**TasteDive needs care.** It never says who wrote a book, so it can't vote, and its list is matched on title alone. Such a list is marked `matched_on_title_only`, and `shared_with_others` counts how many of its titles another site also suggests. When that is 0 it may be about a different book of the same name.

## One site on its own

Each source is also a command:

```
python3 -m sources.hardcover "Dune" -a "Frank Herbert"     # similar books
python3 -m sources.hardcover "Dune" --search               # only the search candidates
python3 -m sources.hardcover --id 427393                   # similar books for this exact id
```

The exit code is 1 if the result has an `error`.

## What comes back

`resolve.py` prints:

| Key | Content |
|---|---|
| `asked` | The title and author you gave |
| `status`, `confirmed` | See the table above; `confirmed` is true only for `agreed` |
| `book` | Title and authors of the chosen book |
| `agreeing_sources` | The sites that have it |
| `candidates` | Every site's search results |
| `results` | Every site's similar books, in the shape below |

One site's result:

| Key | Content |
|---|---|
| `source` | Site name |
| `seed` | `asked` (your words) and `matched` (the id, title and authors that site used) |
| `error` | `null`, or what went wrong. If some books did arrive, they are kept and the message says the list is incomplete |
| `returned` | How many books are in `results` |
| `available` | How many the site says it has, or `null` |
| `limited_by_config` | True if `max_similar` cut the list |
| `matched_on_title_only`, `shared_with_others` | The title-only warning described above |
| `results` | The books |

Each book has `rank`, `id`, `title`, `authors`, and then `url`, `language`, `rating`, `ratings_count`, `readers_count`, `series`, `series_position`, `narrators`, `isbns`, `asin`, `description`, `genres`, `alternative_titles`, `year` (first published), `cover_url` and `raw`. A field a site doesn't give is `null`: nothing is guessed or borrowed from another site. `raw` holds what the site sent for that book.

Which details each site fills in for similar books (● nearly always, ◐ sometimes):

| | Goodreads | Audible | Hardcover | LibraryThing | readow | TasteDive | wsirn |
|---|---|---|---|---|---|---|---|
| authors, url | ● | ● | ● | ● | authors only | | ● |
| rating, ratings_count | ● | ● | ● | | | | |
| readers_count | | | ● | | | | |
| language | ● | ● | | | ● | | |
| series | | ◐ | ◐ | | | | |
| description | | ● | ● | | | ◐ | ● |
| genres | | ● | ● | | | | |
| year | | | ● | | | | |
| cover_url | | ● | ● | | ● | | ● |
| isbns | | | | | ● | | |
| narrators, asin | | ● | | | | | |

Search candidates differ somewhat: for example LibraryThing's carry readers and star ratings, which its recommendation lists don't.

## Settings

Everything adjustable is in `config.yaml`, with comments.

| Setting | Effect |
|---|---|
| `max_similar` | Cap on a site's list. `null` means everything the site offers (Audible is set to its maximum, 50). A cut is always reported |
| `delay_seconds` | Pause between requests to a site |
| `search_results`, `similar_results`, `page_size` | How much to ask for, where a site lets us say |
| `headless` | `false` shows the browser window |
| `drop_titles` | LibraryThing entries to leave out (films, games, records). Each drop is printed |
| `cache_days` | How long a saved reply or page is used before the site is asked again |
| `member_recommendations` | Include LibraryThing members' hand-picked suggestions |
| `marketing_subtitles` | Subtitles that are only advertising, ignored when comparing titles |
| `language_aliases` | Fixes for language names that aren't recognised |

## Saved replies

Each good reply from a site is saved and used again for `cache_days` (30), so looking a book up a second time is quick and gives the same lists. A progress line marked `(saved)` came from disk; `(partly saved)` means some requests were sent. `--fresh` (on `recommend.py`, `resolve.py` and each source module) asks the sites again.

## Where files go

| Path | Content | In git |
|---|---|---|
| `cache/replies/<site>/` | Replies from the sites, one file each. Older copies are kept, so the folder grows | No |
| `cache/pages/<site>/` | Pages loaded in the browser, kept the same way | No |
| `scratch/raw/<site>/` | Replies that were wrong in some way, saved whole. An error message names the file | No |
| `results/` | Combined lists, the data behind them, and logs | No |
| `cache/ratings.json` | Every rating `combine.py` has seen, which rating standings are measured against. Deleting it starts the standings over | No |
| `cache/keys.json` | The collected public keys and addresses | No |
| `.env` | Your keys | No |
| `docs/` | Open items | Yes |

## Adding a site

Put a file in `sources/` and a section in `config.yaml`. It is picked up automatically; there is no list to edit. Copy `sources/readow.py`, which is short. Details are in Part 3.

# Part 3: Deep down

## Code map

| File | Job |
|---|---|
| `book.py` | `Book`, `SearchResult`, `SimilarResult`, and all title and author matching |
| `resolve.py` | Search everywhere, vote, join, fetch |
| `combine.py` | Merge a saved result into one ranked list |
| `recommend.py` | The command for people: both of the above, with readable output |
| `replies.py` | Saved replies: file names, ages, what counts as a key |
| `sitekeys.py` | Collecting the two sites' public keys |
| `sources/__init__.py` | `discover()`: finds the source modules |
| `sources/common.py` | Requests, pacing, errors, secrets, caps, the per-module command line |
| `sources/<site>.py` | One site each |
| `browser.py` | Load a page in Camoufox. It imports nothing from this project, so it can be copied elsewhere |
| `config.yaml` | All settings |

## The source interface

A module in `sources/` is used if it has:

```python
NAME = "mysite"                                        # also its config.yaml section
def search(title, author=None, client=None): ...       # -> SearchResult
def similar_to(book_id, matched=None, client=None): ...  # -> SimilarResult
```

By convention it also has `similar(title, author=None, client=None)` (usually one call to `similar_via_search`) and ends with `sys.exit(cli(sys.modules[__name__]))` so it runs on its own. A module that fails to import, or lacks part of the interface, is reported and skipped; `common.py` is never treated as a source.

Its config section needs `delay_seconds`, `max_similar`, and either `impersonate` (a `curl_cffi` browser name, or `null` for plain `requests` with an optional `user_agent`) or `fetch: browser` if it only loads pages.

Helpers in `sources/common.py`:

| Helper | Use |
|---|---|
| `reporting(result)` | Wrap the body of `search` and `similar_to`. Anything raised, or appended to `run.problems`, ends up in `result.error`. Add keys to `run.secrets` to have them removed from it. Set `run.answered` once the site has replied usefully |
| `Client` | `get_json`, `post_json`, `get_text`. Paced, and every failure is a `SourceError` |
| `add_books` | Turn a list of site entries into `Book`s; an unreadable entry is quoted in the error instead of stopping the rest |
| `unexpected` | Save a reply that isn't the expected shape, and make an error naming the file |
| `get_page` | `get_text`, with a short message for a Cloudflare block |
| `apply_cap` | Apply `max_similar` and record it |
| `language_code` | Turn "English", "english" and so on into `en` |
| `read_token` | Read a key from `.env` |
| `squash` | Collapse runs of whitespace |

## Title and author matching (`book.py`)

**Normalising.** Case is folded; accents are removed from Latin and Greek letters only (in other scripts the marks can change the word); Latin letters such as `ł`, `ø`, `đ` and `æ` are compared as `l`, `o`, `d` and `ae` (using `anyascii`); anything in round or square brackets goes, as does punctuation. All scripts are kept.

**Two kinds of noise** are removed from a title before comparing: a trailing series number (`Title, Book 1`), and a subtitle that matches `marketing_subtitles` (`...: A Novel`).

**Title tiers.** 1: the same. 2: the same once the subtitle after a colon is left off one of them. 3: no match. A title with two or more colons never matches its short form (`I Am Number Four: The Lost Files: Zero Hour` is not `I Am Number Four`).

**Same author** means the same name, or (using `nameparser`) the same first and last name in either order with middle names that don't contradict each other: `Mary Shelley` is `Mary Wollstonecraft Shelley`, and `Cixin Liu` is `Liu Cixin`, but `Robert Anton Wilson` is not `Robert Charles Wilson`. Names that don't split into a first and last name must be the same. A `?` before a letter in a name stands for one lost letter and matches any character (`Stanis?aw Lem`); titles don't get this.

**Same book** means a shared author, and either the same title (a site's listed alternative titles count) or a tier 2 match.

**Choosing a site's candidate** (`pick_seed`). If you gave an author, only books by that author count; the name may be partial, such as a surname. Then the best level wins: exact title; an alternative title (only when an author was given); subtitle left off; otherwise the site's first result. Within a level the most readers, or failing that ratings, wins, then the site's order. Popularity is only compared within one site.

**Finding a given book among candidates** (`find_book`). Exact main title, else a link through alternative titles, else a subtitle match, but only if every such match has the same title.

## Voting and joining (`resolve.py`)

- Each site's `pick_seed` choice is its vote. A site whose candidates name no authors does not vote.
- Votes with the same title and a shared author are grouped. A short title joins a longer, subtitled one only if all the longer titles it matches are the same, and never if some site lists the short and long titles as two separate books. This stops a series name from swallowing its volumes.
- The winning group needs more than half of the votes. With only one vote the result is `unconfirmed`.
- Sites that voted otherwise, or not at all, are then searched for the winner using the longest agreed title, the union of authors and alternative titles, and any entirely different name the voters use. A match that differs only by subtitle is refused when it could be another book.
- A site without authors joins by exact title only.
- One site failing, in search or in fetching, never stops the others.

## Combining (`combine.py`)

- **Grouping.** Entries sharing an author are one book if they have the same title or an alternative title. A title with its subtitle left off joins a longer one only if a single longer title fits and no site lists the two separately. An entry without authors joins by exact title, only when one book has that title.
- **Within a site**, several editions count once, at the best position; the others are kept under `other_entries`.
- **Standing.** Each rating is first pulled toward the site's typical one, `(n × r + m × C) / (n + m)`, where `n` and `r` are the book's count and rating, `C` the mean rating in the pool and `m` the median count. The standing is the share of the pool with a lower adjusted value. The pool leans towards well-liked books, and is small until many lookups have been combined.

## Each source

**Goodreads** (`sources/goodreads.py`). GraphQL on an AWS AppSync endpoint: `getSearchSuggestions`, `getSimilarBooks` (paged by `nextPageToken`, with a guard against a repeating token), and `getBook` to name a book given only by `--id`. The key and address are the ones Goodreads' own pages use, collected as described under Collected keys. Search candidates carry no ratings or language, because the search query doesn't ask for them. In our runs its lists held no books by the seed's author.

**Audible** (`sources/audible.py`). `https://api.audible<domain>/1.0/catalog/products` and `.../products/{asin}/sims`, at most 50 per request. Contributors marked as translator, illustrator, editor, foreword writer and the like are not listed as authors. Audible's release date is the audiobook's, so it is deliberately not used as `year`. Some books have an empty similar list.

**Hardcover** (`sources/hardcover.py`). The official GraphQL API with your token, identifying itself honestly rather than imitating a browser. `search` returns search documents; similar books come from the seed's `cached_similar_book_ids` followed by one request for all of them, kept in the seed list's order. Genres of similar books are the `Genre` group of `cached_tags`; the other groups (moods, content warnings, tags) stay in `raw`. Search results can include summaries and study guides, which the voting rules normally pass over. Documented free limits when we built this: 5,000 requests a day, 60 a minute.

**LibraryThing** (`sources/librarything.py`). Pages are behind Cloudflare, so they load in Camoufox. Search uses the title only and reads the first page. A work page gives automatic recommendations, then members' picks (`raw.list` says which, and `raw.recommended_by` who). It is read with regular expressions, so a site redesign will break it; the page is then saved under `scratch/raw/`.

**readow** (`sources/readow.py`). `/titles/quick/0?tokens=` and `/transformer?id=`. It repeats rows, which are folded by `workId`. It has no lookup by id that we know of, so `--id` searches for the words in the id to find the title.

**TasteDive** (`sources/tastedive.py`). `/api/similar` with `q=book:<title>`. One request both names the match and lists similar items; names serve as ids. Colons and commas are left out of what is sent, because a colon gets the request refused and a comma starts a second book. Asking for more than the default was refused (see `similar_results` in `config.yaml`). Allowed: 300 requests an hour.

**whatshouldireadnext** (`sources/whatshouldireadnext.py`). Search goes to the site's Typesense index with the public key its own pages send (see Collected keys). Recommendations come from the structured data (JSON-LD `ItemList`) on the book page, loaded in the browser. An entry without its own page uses its title as its id.

## Requests, errors and secrets

- Requests to a site are at least `delay_seconds` apart.
- Goodreads, Audible, readow and TasteDive imitate Chrome through `curl_cffi`. Hardcover and whatshouldireadnext search send their own user agent.
- The one retry is for a collected key that stops working (see Collected keys). A bot check that doesn't clear is an error.
- Header values are replaced in every error message; keys sent in a web address (TasteDive) and echoed tokens (Hardcover) are removed too.
- The Goodreads and whatshouldireadnext keys are public ones those sites send to every visitor; they are collected, not stored in the project. Your own keys live only in `.env`, which git ignores.

## Collected keys (`sitekeys.py`)

Goodreads and whatshouldireadnext need the public key their own pages send. When there is none, the page is opened in Camoufox (a Goodreads book page; the whatshouldireadnext home page, typing in its search box) and the key and address are taken from the request it makes, then saved in `cache/keys.json`. This took 11 to 14 seconds per site on 2026-12-03.

| When a request fails with | What happens |
|---|---|
| HTTP 401, 403 or 404, or a server name that doesn't resolve | A new key and address are collected and the request is retried once |
| Anything else (slow, server error, too many requests) | Reported; the key is kept |
| The retry also fails | Reported, with how to set the key by hand |
| Collecting fails | Reported; the old key is kept and the other sites carry on |

Each site is collected at most once in a run. To set a key by hand, give both the key and the address under the site in `config.yaml`. A saved reply is used without contacting the site, so a dead key only shows on a new request.

## Saved replies (`replies.py`)

A file is `cache/replies/<site>/<label>_<hash>_<unix time>.json`. The hash is of the method, address, parameters and body; headers and key parameters are left out, so a new key still finds old replies. The body has to be in it, because Goodreads and Hardcover send every request to one address. The newest file for a hash is used if its time (from the name, not the file's date) is under `cache_days` old. Only replies that are JSON and report no `error` or `errors` are saved, with keys and tokens removed. A reply that is saved but later turns out to be unreadable is reused until it expires; `--fresh` gets a new one.

## The browser (`browser.py`)

```
python3 browser.py https://example.com > page.html
```

`fetch_page(url, wait_for, cache_dir, ...)` makes one attempt, waits for a Cloudflare-style check to clear, then for the page to go quiet and for the `wait_for` element. With a `cache_dir`, a complete page is saved with the time in its name and reused while younger than `max_age_days` (forever if not given); an incomplete one is returned but not saved. Pages saved before names carried a time are aged by the file's date.

## Tests

```
python3 -m pytest -q
ruff check book.py resolve.py combine.py recommend.py replies.py sitekeys.py browser.py sources tests
```

The tests run offline. The data in `tests/fixtures/` is real replies and pages from Goodreads, Audible, Hardcover, LibraryThing and whatshouldireadnext, mostly trimmed. TasteDive's test replies are written by hand, readow's replies and whatshouldireadnext's search have no tests of their own, and many tests build small made-up entries to cover odd cases. Passing tests say the code handles replies shaped like those; only a live run shows whether a site still sends that shape.

`pytest.ini` switches off a globally installed plugin (`asyncio`) that crashes test collection on the development machine.

## When a site breaks

1. Read that site's `error`. It names a saved copy of the offending reply when there is one.
2. Run it alone: `python3 -m sources.<site> "Dune" -a "Frank Herbert" --search`.
3. HTTP 401: for Hardcover or TasteDive, your key in `.env`. For Goodreads or whatshouldireadnext a new key is collected automatically; if that fails, the message says how to set one by hand.
4. A source returning stale or odd results: run the lookup again with `--fresh`.

## Known limits

The list of open items, including small bugs we know about, is in [docs/collectors-notes.md](docs/collectors-notes.md).

## License

[MIT](LICENSE).
