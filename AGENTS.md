# AGENTS.md

Guidance for AI coding agents working in this repository. Claude Code reaches
it through `CLAUDE.md`, which is a pointer at this file and nothing else.

## Work in a worktree, not in this checkout

**Cut a worktree and work in that, before making the first change.** The
failure this guards against is two agents editing one checkout at the same
time, and every part of it is quiet: each reads the other's half-finished
edits as its own, a suite fails for a reason nothing in the branch explains,
and a commit carries away work belonging to a change somebody else was in the
middle of. Nothing announces any of it, and the repository root is where a
person is most likely to be sitting.

So fetch, and cut a branch from `origin/main` into a worktree under
`.claude/worktrees/`, which is where this repository already keeps them and
which `.gitignore` already covers. `EnterWorktree` does it, an `Agent` given
`isolation: "worktree"` does it, and by hand it is
`git worktree add .claude/worktrees/<name> -b <name> origin/main`.

The suite runs in a worktree with no further setup, which is worth saying
because there is no virtual environment in one. `tests/harness.py` puts its
own root at the front of `sys.path` and of `PYTHONPATH`, and its own root is
the worktree, so an interpreter from anywhere imports the package under test
rather than whatever else is installed. It has to be an interpreter that has
`lanname` and `netflume`, though: one without them fails every suite at import
and says nothing about the code.

Three kinds of work stay in the main checkout, and all three are work a
worktree cannot see or cannot reach.

- **Anything about uncommitted work there.** Committing what is already in the
  tree, saying what has changed, or chasing a failure that only happens with
  those edits in place. A worktree has none of it.
- **Anything about the repository rather than the code**: pruning branches,
  tagging a release, listing or removing worktrees. These act on one shared
  git directory whichever checkout runs them, and a branch that is checked out
  in a worktree cannot be deleted at all.
- **Reading, when nothing is going to be written.** Answering a question or
  reviewing what is there costs a worktree nothing and gains nothing, and the
  checkout is likely to be the tree the question is about.

And being told to, which needs no reason.

## What this is, and what it is not

nettail is the console half of a NetFlow collector: it decides what a flow
looks like on a terminal. Two things it used to do were lifted out and are now
separate packages of their own.

- Decoding v5, v9 and IPFIX, templates, export gaps, advertised sampling
  rates: [netflume](https://github.com/mjaksn/netflume).
- Turning an address into a hostname over reverse DNS, mDNS and NetBIOS:
  [lanname](https://github.com/mjaksn/lanname).

A change about parsing a datagram or resolving a name almost certainly belongs
in one of those repositories rather than this one. What belongs here is
layout, colour, keys, the status bar and the exit summary.

Since 0.2.0 there is a second place the same display can appear: `--web`
serves it to a browser. That is a mirror rather than a second program. It
decides nothing about what a flow looks like; it is handed the cells the
terminal row was built from and lays them out in a table.

It has three things of its own now. One is the details dialog a click on a
row opens. That is not a mirror of anything, since there is nowhere on a
console to put it, but the rule above still holds inside it: every value in
that dialog is worked out and written out by the collector and the page names
no field, no flag and no protocol. See "Asking about a flow". Another is the
filter box, which decides which new flows one tab is sent and nothing else,
and the same rule holds there too: the collector does the matching and the
page draws what arrives. See "Filtering new flows". The third is a second
page, which searches the flows the store has kept, and the rule holds there
as well: the collector walks the store, draws every row and writes every
sentence, and the page sends what was typed and shows what comes back. See
"Searching stored flows".

## Data sensitivity: Level 2

This project handles records tied to a person or a device owner. Even where
they do not look sensitive, they may become sensitive when combined with
other data, so treat all of it as sensitive.

- Screenshots, sample output, logs, captures and fixtures taken from the
  author's own running of the software are personal data. Scrutinise every
  one before it is published anywhere: the repository, an issue, a pull
  request, a release, documentation, or a paste into another service.
- Prefer synthetic data in examples, tests and documentation. Use the address
  ranges and names reserved for documentation, not real ones.
- Screenshots added to the repository, debugging data the application
  collects, production user data and production infrastructure all need
  extra care on this project.
- Real data is shared only after a case by case check of exactly what will
  be shared, or through an established anonymisation process for that data
  source. Do not decide this alone: ask the author.
- Before adding code, assets or data that somebody else wrote, check that its
  licence allows the use and is compatible with this project's own licence.
  Keep the notices the licence requires, record the source and version, and
  add nothing whose licence or origin is unknown.

## Commands

```bash
nettail                          # once installed
python -m nettail                # from a checkout
nettail --web                    # and mirror it to a browser on 127.0.0.1

python tests/run.py              # every suite
python tests/run.py tally keys   # only suites whose name contains either
python tests/run.py -v           # print every check, not only failures
python tests/test_tally.py       # one suite directly

python tests/tools/send_flows.py --port 2057     # traffic to look at
python tests/tools/send_flows.py --port 2057 --exporter ipfix

ruff check .                     # CI gates on this
python -m build                  # wheel and sdist
```

## The test suite is not pytest

Each suite is a plain script that runs top to bottom, prints a line per check
and exits non-zero if any failed. `tests/run.py` gives each its own process,
which is load-bearing: several of them replace `socket.socket`,
`shutil.get_terminal_size` or the keyboard for their duration.

`tests/harness.py` holds `check`, `finish`, a colour stripper and a stream
that claims to be a terminal. It also puts the repository root on `PYTHONPATH`
so that suites which start `python -m nettail` subprocesses can import the
package. Two consequences worth knowing:

- `from harness import ...` must come before `import nettail` in a suite.
  Importing harness is what puts the root on `sys.path`.
- A test that needs a file on disk uses `tempfile`, not a committed fixture.

There are no test dependencies and there is not meant to be one.

## Traffic for the manual checks

Several things here are pinned only by a person looking at them, and each of
the sections below says so where it comes up: the QR code, a country flag, the
details dialog, the search page, the frame queue, and the sticky header and
status bar sharing one scroll region. All of them need flows arriving while
somebody watches. `tests/tools/send_flows.py` is what sends them, and it is a
tool rather than a suite, so `run.py` never picks it up: that glob is
`test_*.py` and nothing else.

**Which exporter it is asked for decides what can be seen, and getting that
wrong looks like a bug in this program.** NetFlow v5 has a fixed record with
no field for a hardware address and carries no templates, so under `--exporter
v5` the `p` key and `--templates` have nothing to show and correctly show
nothing: the line under a flow is not drawn at all rather than drawn empty,
which is what makes turning `p` on free on an exporter that cannot answer. On
a screen that is indistinguishable from a key that has stopped working, and it
was reported as exactly that during the 0.15.0 acceptance run. `--exporter
ipfix` sends the ingress MAC pair, elements 56 and 80, and resends its
template, so it is the one to use for `p`, `t` and `v`. The key's own reply
says the same thing in six words, and that parenthesis is there for this
reason: "on the exporters that send them (v5 never does)".

## Things with a single source of truth

Breaking one of these does not fail loudly on its own, so each is pinned by a
test:

- **`KEYS` in `keys.py`** is every keyboard key and what it does. The dispatch
  (`Controls.actions`) and the `?` listing both come from it, and
  `test_key_help` holds them to each other in both directions: a key that
  works and is listed nowhere fails, and so does one listed and wired to
  nothing. `HELP_KEY` is `?` itself, named once and used by the table, the
  dispatch, the startup reminder line and `WEB_UNLISTED`, which keeps its
  button off a browser while leaving the key pressable. `QR_KEY` is `q` in the
  same way, and the thing it has to agree with is `WEB_EXCLUDED`, since it is
  kept back from the browser altogether.

  A key that turns part of the display on also wants a flag beside it, and
  `test_key_help` holds that too: every key is either an act, which is
  something to do rather than something to set, or a setting whose dest a
  command line option moves as well. A key is for changing your mind and a
  flag is for saying so at the start, and the flag is what lets a settings
  file hold it at all, since a file says what the command line says and
  nothing more. `--names` and `--macs` exist because the n and p keys were
  the two that had no flag; the check is what stops the next one arriving the
  same way. A new key is either added to that suite's list of acts or given
  its flag, and until somebody says which, it fails.
- **`EPHEMERAL_FLOOR` in `services.py`** is netflume's, imported from
  `netflume.values`. It was a copy while netflume had the number inline and
  exported nothing, and `test_services` found where netflume actually stopped
  naming ports and held the copy to it; netflume 0.2.0 published the constant
  and both went. What is checked now is only that it is still the same object,
  since an import quietly becoming a local again would read the same.
- **`TCP_FLAG_NAMES` and `FIELD_LABELS` in `detail.py`** are the same kind of
  deal with the same upstream. The first is keyed by the letters
  `TCP_FLAG_BITS` writes, the second by the names in `netflume.IE`, and
  `test_detail` holds each to its table in both directions. An element added
  upstream would otherwise reach a reader as a bare key in a dialog whose
  whole claim is that it spells everything out, and nothing would fail.
- **`COLUMNS` in `display.py`** is every column, its width, its alignment and
  the gap in front of it. `HEADER_LINE` is built from it, so is
  `ENDPOINT_INDENT`, and so is the table head the browser draws, which arrives
  over the wire rather than being written down again in either page: in the
  `hello` event for the live page and in every search answer past the door for
  the search page, both built by `web_columns`, so that the two cannot drift a
  column apart. `test_web_keys` and `test_web_server` both hold what it builds
  to the list the greeting carried before it moved there, byte for byte. The
  widths travel with it and are what each page's `colgroup` is built from, a
  character count being a width on the page because the font is monospace.
  `FLAGS` is the one column `COLUMNS` gives no width, since a terminal has
  nothing to pad it against, and `FLAGS_WIDTH` fills that in for the table by
  asking netflume how long the string it produces is rather than counting it
  off a screen. The same goes for the buttons, which come from `KEYS` by the
  same route. **The page hardcodes nothing the terminal already names**, and
  that is the rule to hold: a second list of columns or keys living in the
  HTML is a second thing to go stale, and nothing in the page would fail
  loudly when it did. `test_web_server` greps the search page for a column
  name in quotes.
- **`row_cells` in `display.py`** builds one flow's cells once, plain and
  painted, and both views use them. A browser must never work a cell out for
  itself. It could not do it correctly in any case, since a service name is
  whatever this machine's services database calls that port, and reimplementing
  the protocol names, the size ramp or the arrow in JavaScript would be two
  implementations to keep in step.

  **`extra_lines` beside it is the same bargain for what goes under a row**,
  and it exists because that bargain was not being kept. The `p` key writes the
  hardware addresses and the `v` key writes the fields the row has no column
  for, and both were built inside `render`, which is the terminal's path and
  only ever the terminal's. A browser was handed the cells and nothing else, so
  either key moved the console and left the page exactly as it was, whichever
  view it was pressed from. Anything new that goes under a flow belongs here
  rather than in `render`, and the terminal's indent travels with it: the font
  is monospace at both ends, and a style threaded through so the two views
  could disagree about it is what this whole arrangement avoids.

  **A row read back out of the store is drawn by the same function, with two
  things handed to it rather than worked out.** `when` is the `_timestamp` the
  live row printed. `flow_timestamp` asked again later rejects a v5 or v9
  reconstruction that lands more than a day from now and falls back to the
  export time, so a row replayed or scrolled back to a day after it arrived
  used to show when its datagram left the exporter. And a search hands it
  `StoredNames` where a resolver goes, which answers the `src_host` and
  `dst_host` the record kept and asks the resolver nothing. `stored_header` in
  `cli.py` is the one place a stored record's header is rebuilt, for the
  replay, the scroll back and the search alike.
- **`ansi` in `web-shared.js`** is the one converter from the escape codes
  the collector paints with to spans on a page, and both pages draw with it.
  It shares that file with the font loader and the credit link, and the base
  style and the classes it maps onto are in `web-shared.css`. `load_page`
  splices both into each page at a marker, so each is still served as one
  file with one style and one script. `test_web_server` holds it from both
  ends: the served page has `function ansi(` exactly once, the shared script
  has it, and no page on disk does; no function is declared twice in what is
  served; and no selector but `*` and `:root` heads two rules in the served
  style. See "Searching stored flows" for the splice.
- **`Controls.toggles` in `keys.py`** is which keys are showing as on, and the
  browser draws every active key from it. The page held its own list before,
  of four, so `b`, `n`, `p`, `g` and `h` never lit however they were pressed
  and nothing failed: a key missing from a table written in JavaScript is
  invisible rather than wrong. `test_key_help` holds it against `KEYS` in both
  directions, and `test_web_server` greps the page for a key named inside
  `setToggles`, bluntly, the way it greps for `innerHTML`. Two entries are not
  the plain yes or no the rest are and both are answered in Python: `h` cycles
  three ways and counts as on whenever names are being looked up at all, and
  pause is an act with no flag behind it but is plainly on or off while a run
  is going.
- **The version** appears in `pyproject.toml`, `nettail/__init__.py` and
  `CHANGELOG.md`. `release.yml` refuses to publish unless the tag agrees with
  the first two, and the release notes it posts are the changelog's section
  for that tag, so a tag the changelog says nothing about fails the release
  rather than putting up an empty page. `cli.py` imports `__version__` from
  the package, which works because `__init__.py` assigns it above its
  submodule imports; keep that order. Tag the merge commit on `main` once the
  pull request has landed, and not the branch it came from: a squash merge
  replaces a branch's commits with one of its own, so a tag left behind on the
  branch names a commit that never reaches `main`, and `git describe` there
  then answers with the release before it.

## Service names

`services.py` asks netflume, which reads the system services database, and
consults the shipped `supplemental-services` file only for a port the system
had no name for. That precedence never reverses: a machine that already names
a port keeps its own answer.

The data file has to stay listed in `[tool.setuptools.package-data]`. Left
out, the wheel ships without it and every supplemental name silently becomes a
bare port number. Six other files are listed there for the same kind of
reason: `web.html`, `search.html`, `web-shared.css`, `web-shared.js`,
`flags.woff2` and `flags-licence`. CI installs the wheel and asserts all seven
are in it, and loads both pages from it. Four of them fail loudly rather than
quietly: both pages are read and assembled from the two shared files when the
web interface is built, so a wheel missing any of the four stops every run
with `--web` at startup, naming the file, with a store or without one.

## Countries

`country.py` reads a MaxMind format database and answers "what country is this
address in". It is off unless `--country` asks for it and silent unless there
is a file to read, and no country data ships with this program, which is the
whole shape of the feature: what a flag says is whatever the reader's file
says. Since 0.11.0 it will fetch one, and only ever after somebody at a
terminal has said yes.

Reading the format rather than depending on `maxminddb` is the same trade
`qr.py` makes, and rests on the same three facts: this installs three pure
Python packages and nothing else, the suite has no dependencies, and the image
pins every byte by hash. The whole format is decoded rather than the part a
country database uses, because people will point this at a City database they
already have and being told to fetch a second file would be absurd.

Six things about it are easy to break and quiet when broken.

- **The flag is painted at the source and spelled out at the boundary.** A
  terminal that cannot draw one is behind `country.CodeStream`, which turns
  each regional indicator back into its letter, exactly as `PlainStream` takes
  colour out for a reader who is not having it. The reason it has to be a
  boundary and not a setting is `write_summary`: the report is rendered once
  and read by a terminal and a browser together, and `tee`'s `per_reader` is
  not available to it for the reasons written on `tee`. A style threaded
  through `row_cells`, the summary and the bar would also be a fourth thing
  for the two views to disagree about.
- **The browser is sent a flag, and is now also sent something to draw it
  with.** Nothing on the feed's route passes a terminal, so nothing spells a
  flag out there. What a browser then draws was for a while not this program's
  to decide: no monospace font has a glyph for a regional indicator pair, and
  Windows has no emoji font that draws a flag at all, so Chrome and Edge there
  drew the two letters in boxes. `flags.woff2` is the answer and is the one
  exception to either page being served as a single file; the reasoning sits
  on `FONT_FILE` in `web.py`. Three things about it are easy to undo: a page
  asks for it through `BASE`, because a relative url in CSS resolves against
  whichever of the page's two addresses the reader arrived by; it asks only
  when it is told `countries`, in a status frame on the live page and in a
  search's answer on the search page, because `FontFace.load()` fetches when
  it is called and a face built at startup sent 78 KB to every browser
  watching a run that would never draw a flag; and the emoji families still
  named after the monospace ones are the fallback for a build with the font
  left out. The `unicodeRange` on the face is what keeps it off every other
  character once it is there. `flags-licence` has to stay in the wheel beside
  it, since the artwork is CC BY 4.0 and the credit travels with the material.
  `test_country` holds the licence's checksum to the font that is actually
  there, and `test_web_server` fetches the route.
- **Both forms are two characters wide**, on screen and to `len`, and every
  column in the program measures its contents with `len`. That is what lets
  `endpoint`, `with_names` and the status bar go on padding as they always
  did. A marker is three characters, the space included, in either form. A
  change that made one form wider than the other would leave every column
  that holds an address a character out, and only in one of the two views.
- **`_record` packs 28 bit records with the high nibble to the left.** Get
  that backwards and the tree still walks perfectly and answers with somebody
  else's country. `test_country` builds the same database at all three widths
  and asks it the same questions, which is the only thing that catches it,
  since 24 and 32 have no nibble to get wrong. It is the one width no real
  file has confirmed here: the free country databases are 24 bit, so what the
  packing rests on is the specification and the suite's own three way
  agreement.
- **An IPv4 address in an IPv6 database is at ::/96**, which is ninety six
  zero bits before the address itself. `_bits` arranges that by reading the
  same number as 128 bits wide rather than 32, which puts the zeros there
  already. A reader that skipped them answers from whatever sits at the top of
  the v6 tree, for every address.
- **Whether a database is loaded and whether the display is marking are two
  questions.** `--json` carries `src_country` and `dst_country` whenever one
  is loaded, the way it carries `src_host` whatever the n key is doing; the g
  key moves the second and not the first. Both live on the module rather than
  on `args`, where the other display switches live, because `display`, `cli`
  and `statusbar` all ask and share no arguments. It is what `services` does
  and the reasoning is written where the state is.

### Fetching one

A run that searches and finds nothing offers to fetch a database, and
`--update-country-db` asks for one outright. Eight things about that are worth
knowing before touching it.

- **A HEAD settles whether there is an offer to make, and it goes after both
  guards rather than before them.** `probe` asks db-ip.com for the headers of
  both months and hands back the URL that answered, the size it named and what
  went wrong. It exists so that nobody is put a question whose yes could not
  have been carried out: a reader with no route out would otherwise say yes,
  wait, and be told it failed, when the useful answer was always the two
  download pages, which is what `find_online` gives them. Two things about its
  position are load-bearing. It is the only request this program makes before
  anybody has agreed to anything, so it is announced on the line above itself,
  the way `config` prints which file it read: the line is the mitigation, not
  decoration. And it sits below the terminal check, so a run under systemd or
  cron or docker makes no request at all rather than merely asking no question;
  `test_country` pins that with a probe that counts its calls. `PROBE_TIMEOUT`
  is shorter than `DOWNLOAD_TIMEOUT` on purpose, because the machine this
  matters on is the one that drops packets rather than refusing them, and
  thirty seconds of that in front of a collector that runs perfectly well
  anyway looks like a program that has hung.

- **The licence decides which publisher can be offered, and there is only
  one.** DB-IP's lite build is a plain URL under Creative Commons Attribution
  4.0, and their terms of service put the free files outside their own terms
  and under that licence expressly. MaxMind's GeoLite2 wants an account and a
  licence key before a byte moves, and obliges a holder to delete a database
  within thirty days of a newer one. Neither is a thing a yes at a prompt can
  stand in for, so GeoLite2 is named in the declined message and nowhere else.
  A change that added a second publisher here is a licence question before it
  is a code question.
- **That licence asks for a credit, and this program pays it rather than
  leaving it to the reader.** `credit()` answers the words and the address for
  a DB-IP file, `describe()` puts them on the startup line, and `web_status`
  sends the pair so the page can make the link DB-IP's own wording asks a web
  page for. A search's answer carries the same pair, since the search page
  draws flags too, and `country_credit` in `cli.py` builds it for both so the
  two cannot come to say different things. It is decided from `database_type`
  and not from whether this program did the fetching: a DB-IP file somebody
  installed by hand is under the same terms. Neither page hardcodes the words
  or the address, for the reason neither hardcodes a column, and
  `test_country` greps the live page for both.
- **`missing()` is not `not loaded()`.** Only a search that found nothing is
  worth offering a fetch for. A `--country-db` naming a file that is not there
  is a typo, and a file that was found and would not read is a file to name
  rather than a reason to fetch another: the broken one is still first in the
  search order, so a copy fetched into some other directory would be found
  second by every later run and never read.
- **Both stdin and stderr have to be a terminal before anything is asked.**
  This program runs from systemd, from cron and inside a container far more
  often than it runs from a keyboard, and a question written where nobody is
  reading and answered by whatever a pipe held is a program that downloads a
  file because it was run from cron. The question goes to stderr and not
  through `input`, whose prompt goes to stdout, which is where the flow rows
  go. Nothing is asked either when `destination()` answers None, since a yes
  could only have been followed by a refusal.
- **The Unix search list ends with a per-user path, and that is what makes a
  yes mean anything.** Every path above it belongs to root. It is last rather
  than first so that a machine syncing a database into `/usr/share/GeoIP` goes
  on reading the copy something else keeps current. `destination()` is what
  both the fetch and the "put one at" hint name, so the two cannot disagree,
  and it creates nothing on its way past: a hint that made `/etc/nettail`
  would be doing something nobody asked for.
- **What is fetched is opened before it is moved into place.** The bytes came
  off the network, and a half written or plainly wrong file left under a name
  the search looks in would be found by every later run and refused by every
  one of them, which is worse than the state it started in. That check is also
  why `Database.__init__` closes its mapping when it raises: on Windows a
  mapped file cannot be deleted or replaced, so without it the very caller
  that opens a file to decide whether to throw it away cannot then throw it
  away.
- **A refresh writes only where the next run will read, and `update_target` is
  the whole of that rule.** `--update-country-db` is the offer's other half:
  the same file from the same publisher, fetched because somebody typed a flag
  rather than because a prompt caught them. Every guard on `offer_country_db`
  is about not mistaking an empty pipe for a yes, so none of them applies here
  and none is kept: no question and no terminal check, and the probe is not
  there as a guard, since it exists to avoid putting a question whose yes
  could not be carried out and there is no question. It is asked something
  else instead, and only about a DB-IP file built before this month: whether a
  newer build is up yet. A DB-IP file that is already the newest is left where
  it is and the errand succeeds, which is what lets the compose file's
  `country-db` service run it at every start without downloading anything.
  `country.newest` is that rule. It calls a file built this month the newest
  without a request, because DB-IP names each build for the month it was made
  in, which one real file was checked against; were that ever not so, the cost
  is a fetch that was not needed rather than a file left old, since a build
  from an earlier month always goes to the probe. What is left to get wrong is
  where it writes.
  A named `--country-db` is the file, whatever the search would have said.
  Otherwise the search order decides, and a database above `destination()`
  refuses the fetch and is named, because a copy written below it would be
  found second and opened never, which is the same trap `missing()` avoids one
  door along. The two are compared by their index in `search_paths()` rather
  than as paths, which needs no rule about case, separators or symbolic links:
  whatever `destination()` answers came out of that list in the first place.
  The errand answers with an exit status rather than a note, which is why
  `__main__.py` raises `SystemExit(main())`, and it is in `config.UNSETTABLE`
  beside `--save-config`, because an errand a settings file could hold would
  reach out to db-ip.com and exit on every run for ever after. The line naming
  a file about to be replaced is built from `kind()` and `built()` rather than
  from `describe()`, and that is not an accident: `describe()` ends an old
  file's line by naming the flag that would fetch a newer one, and printing
  that to somebody who has just typed the flag answers a question they have
  already acted on.

`download` and `probe` both take their opener, so the suite exercises the
fetch, the probe, both months, every failure and the offer around them without
touching the network. There is no check that the real URL is still there and
there should not be one: a suite that fails when db-ip.com is down is a suite
that fails for reasons that are none of this program's business. What the fake
opener stands in for was checked by hand against the real server, and is worth
rechecking if any of it is changed: a month that is there answers a HEAD with
200 and a `Content-Length`, and a month that is not answers a plain 404 rather
than a 403 or a redirect, which is what makes the fall back to the previous
month work.

The size in the offer comes from that `Content-Length` rather than from a
figure in the source. That is deliberate and worth keeping: the file grows
every month, and a number written into the prose would be wrong within a year
and wrong in the two places the prose lives. The size in the README's sample
run is a snapshot of one run and reads as one, which is what a transcript is
for; it is not a second claim about the file. Where the server names no length
the whole clause goes, destination included, because "about twice that" with
no size before it is a sentence about nothing, and that is what `test_country`
pins rather than merely the absence of a figure.

Nothing in the suite draws on a terminal or opens a browser, so the manual
check is the real acceptance step, as it is for the QR code. Run with
`--country` at a real terminal and confirm the columns still line up with a
flag in them, and open `--web` beside a `--country-style code` terminal to see
the two views differ in the one way they are meant to. The offer has a manual
step of its own, and it is the only place a real fetch happens: move whatever
database this machine has out of the way, run `--country`, say yes, and check
that what comes down reads and that the credit is on the startup line and in
the browser's status bar.

`terminal_flags` is a guess and may only choose prose, in the sense
`in_container` may: there is no query for "can you draw a flag", so what it
knows is where one is certainly not drawn. It takes the environment and the
platform as arguments so that every branch can be asked about from a runner
that is none of them.

## Settings from a file

`config.py` reads `nettail.conf` and writes one. The feature's whole claim is
that anything settable on the command line is settable in a file, and it holds
because **there is no list of what can be set**: `settable(parser)` reads the
parser, so `build_parser` goes on being the one place an option exists.
`test_config` types every option and writes every option and asserts the two
runs come out with the same arguments, and a new option with no sample value
in that suite fails rather than turning out to be quietly unsettable.

Six things about it are easy to break.

- **The file is read before the arguments are parsed, and that is what makes
  the command line win.** Its settings are installed with `set_defaults`, and
  an argument overrides a default. Merged after the parse it could only have
  gone the other way round: by then argparse cannot tell a value that was
  typed from a default that happens to equal it, so a file would silently
  beat the command line. This is also why the two config options are read by
  a small parser of their own first; which file to read may itself be an
  argument.
- **`--save-config` compares against a baseline taken before any of that.**
  Once a file's settings are the parser's defaults, a value that came from the
  file is indistinguishable from one nobody ever chose, and a run that loaded
  a config and saved it again would write every one of them back out as a
  comment. `main` takes `config.defaults(ap)` before `set_defaults` and hands
  it to `write`. There is a check for it in both directions, because the
  failure is a file that looks fine and has lost half of itself.
- **Which file was read is printed at startup, every time.** The search starts
  in the working directory, which is what makes a per-directory config
  possible and is also a file somebody else may have put there. The line is
  the whole mitigation and is not decoration; a run that quietly took its
  options from a stranger's file would be worse than not having the feature.
  It is printed after the colour is settled rather than where the file is
  read, because nothing may print before that.
- **A repeatable option adds rather than replaces.** `--hosts` typed beside a
  file that lists two gives three, because that is what repeatable means
  everywhere else in this program. It is the one place "the command line
  wins" reads differently and it is written down in three places for that
  reason.
- **Two options that are alternatives are the one place the ordering does not
  settle it.** Everywhere else the file and the command line are arguing about
  one option, so installing the file as a default and letting an argument
  override it is the whole mechanism. A mutually exclusive group is two
  options that mean opposite things, and argparse refuses the second only when
  it was typed, so a file's `size-scale-max` and a typed
  `--size-scale-dynamic` both survive the parse and nothing downstream can
  tell a choice was ever meant. That is the file beating the command line at
  the one thing the ordering exists to prevent, and worse than the ordinary
  case, because the file's value does not lose an argument, it survives into a
  run that asked for its opposite. `config.overruled` puts the file's side
  back, quietly, which is what every other option does when the command line
  overrides it. It decides nothing about a pair that came from one place: two
  typed argparse has refused already, and two out of one file is what
  `conflicts` reports. `EXCLUSIVE_PAIRS` is there because
  `--size-scale-window` rules out `--size-scale-max` and not
  `--size-scale-dynamic`, which it implies, and an argparse group excludes in
  every direction at once, so that pair cannot be expressed as one.
- **A token goes back only where it already was.** `NEVER_WRITTEN` keeps
  `--web-token` out of a saved file, and `keep` is the exception `main` allows
  when the file about to be written is the file the settings came from. That
  is not a softening of the rule: a bare `--save-config` writes
  `~/.nettail/nettail.conf`, which is the second place the search looks, so
  the file being written is usually the file just read, and dropping the token
  there mints a fresh one at the next restart and breaks every bookmarked URL.
  The rule the code enforces is that a file which never had a secret never
  gets one.

Four smaller things, each of which was a real defect before it was a rule.
`read` opens with `utf-8-sig` and catches `UnicodeDecodeError`, because a
mark left by Notepad became part of the first key and a file saved as UTF-16
by PowerShell was a traceback out of `main` before the socket was bound.
`parse` registers every long flag an action has, not the first, or `color` and
`web-color` would be names the command line takes and a file does not.
`conflicts` exists because argparse enforces a mutually exclusive group
against what was typed, so two of its options arriving as defaults walk
straight through it. `settings` asks whether a file was named and not whether
the name has anything in it, because `main` asks it that way too when it
decides a named file that will not read is an error: asked as truthiness,
`--config ""` went back to searching, and a script written as `--config
"$CONF"` with the variable unset would have taken its settings from whatever
the working directory held, which is the one file the printed line exists to
warn about.

`settable` reaches for `parser._actions`, which is argparse's own and has no
public spelling. There is no API for "what options does this parser have", and
the alternative to the attribute is writing the options out again, which is
the thing the module exists not to do.

`--web-token` is read from a file and never written to one. A settings file is
the file people edit, copy between machines and paste into an issue, and the
token is the one thing here this program already goes to trouble to keep out
of `ps`. `NEVER_WRITTEN` is where that lives.

## The flow store is on by default

`--flow-store` was something to ask for through 0.18.0 and is on unless a run
turns it off after that, writing to `store.default_path()`. Work that only
makes a run without a store better is out of scope from here. What a storeless
run keeps is what stops it breaking: `DisabledStore`, the zero `restore_max`
and `history_rows` the greeting sends without one, the page's guards on those
zeros, and the `search` the greeting sends as false, which hides the link to a
search page that answers 404 without a store to search.

Four things about it are easy to break.

- **Off is a word, not None.** `config.render` writes a value of None as the
  default, commented out, and the default is on, so a `--flow-store off` saved
  with `--save-config` would come back on. `store.OFF` is the word and
  `store.enabled` the one comparison, as `jsonout.to_stdout` is for `--json`.
  In a file, `off`, `false` and `no` are configparser's false words and
  `BOOLEAN_DEFAULTS` maps them to it; typed, only `off` is, and the other
  switch words are refused rather than opened as a file of that name.
  `test_config` holds both spellings and the saved file.
- **A store that will not open stops the run, default path or not.** That was
  chosen over warning and carrying on, because a run without its history
  leaves the page unable to scroll back or replay, with one line in the
  scrollback saying why. The error names both ways out, since whoever reads it
  may never have asked for a store.
- **That makes every deployment's home directory load-bearing.** The service
  user and the image's user are both made with `--no-create-home`, and the
  unit sets `ProtectHome`, so the default under `~/.local/share` cannot be
  written in either. The unit has `StateDirectory=nettail` and
  `Environment=XDG_DATA_HOME=/var/lib`; the image makes `/var/lib/nettail` for
  its user and sets the same variable; the compose file mounts a named volume
  there, which takes the directory's owner the first time it is used. The
  variable rather than a path on the command line, because `docker run image
  --json` replaces `CMD` and would drop a path written there, where the
  environment survives. `test_installer` holds the unit's two lines to each
  other through `default_path`, and CI greps the probe container's startup
  line for the path. A unit written before this has neither line, so after an
  upgrade it stops at startup until the installer is run again or the unit
  says `--flow-store off`, and the release notes have to say so.
- **The harness points `XDG_DATA_HOME` at its temporary home** with the other
  variables, so every run in one suite process that names no store shares one
  file there. A run that counts rows gives itself a file with `tempfile`, as
  the replay and scroll-back runs in `test_web_keys` do.

## The web interface

`feed.py` is the bus and knows nothing about HTTP; `web.py` is the server and
touches no collector state. Between them sits one rule that everything else is
arranged around: **a request thread may read a feed queue and put a key, a
question or a replay request on a queue, and that is the whole of its
authority.** Everything that changes what the collector is doing, everything
that reads what it has counted, and every read of the flow store but a
search's happens on the receive thread, which drains the queues between
datagrams. A search reads the store on its own request thread, and that is the
one amendment to the rule, set out in the next paragraph. A key goes to the
same `Controls.handle` the terminal uses, a question about a flow goes to
`detail.report`, which is written for being called there, and a replay is read
out of the flow store through the collector's connection, which refuses every
other thread. That last one was a request thread's job for a release, and it
failed on every return from the background: the refusal came after the
greeting, so the browser saw a stream that ended and retried it until it gave
up. See "Asking about a flow" below. One addition is a tab's own subscription:
subscribing, leaving and setting that subscription's filter all happen on the
request thread, under the feed's lock, because they change what one browser is
sent rather than what the collector is doing. See "Filtering new flows".
Another is a refused `Origin`: `note_origin` puts the refusal on a bounded
queue of its own, or counts it under a lock when that is full, without
blocking, and the receive loop prints it through `cli.OriginReports`. That is
a report rather than a request, and it is limited by time as well as by the
queue, because the token it needs is also held by a watcher given a
`--web-readonly` URL.

The amendment: **a request thread may also read the flow store, through a
read-only connection it opens for one search and closes after it.** A walk
that may take seconds would otherwise hold the receive loop for as long. It
is safe where the replay above was not because of three things together. The
connection is the search's own rather than the collector's, so SQLite's
refusal of other threads never comes into it. The store is in WAL mode, so a
reader and the writer never block each other. And `search.connect` opens it
from a URI saying `mode=ro`, so a search can neither write to the store nor
create a file where it looked. A reader under WAL sees only committed rows,
which is why a search runs up to `--flow-commit-every` seconds behind the
flows. What a row looks like is still decided on the receive thread, from the
display settings and the size scale that only it may read, so the records a
search found go there on a queue to be drawn and the rows come back. See
"Searching stored flows".

Nine things about it are easy to break and quiet when broken.

- **Nothing on an HTTP thread may print.** `sticky.py` and `statusbar.py` are
  managing a scroll region, and a line written from another thread lands inside
  it and corrupts both. This is why `log_message` is silenced outright rather
  than quietened: the problem is the writing, not the volume. `handle_error` on
  the server is silenced for the same reason and is the more important of the
  two, because it covers what escapes a handler rather than what a handler
  chooses to say. A traceback is several pages, and one arrived from an
  unauthenticated request until a review found it. Fix the raise; keep the
  guard for the next one.
- **A connection must be able to stall only for so long.** `MAX_CLIENTS`
  bounds the stream and nothing else, and `ThreadingHTTPServer` starts a
  thread per connection with no limit of its own, so `REQUEST_TIMEOUT` on
  the handler is what stops a client that promises a body and sends none
  from parking threads. The stream lifts it again once it starts writing,
  because a watcher on a quiet network legitimately says nothing for
  minutes and being cut off for it would be worse than no timeout at all.
- **Nothing that a request can influence may reach `hmac.compare_digest` as a
  `str` without an `isascii()` check first.** That includes `--web-token`,
  which is why `web_token_arg` refuses one that is non-ascii or holds a
  slash: both make the interface answer nothing at all, silently.
  `compare_digest` refuses a non-ascii `str` by raising, not by returning
  False, and `http.server` decodes the request line as latin-1, so any byte at
  all arrives. That is the raise the guard above was added for.
- **The `Host` check compares names under a loopback bind, and under a
  routable bind only when `--web-host` or `--web-url` gave some.**
  `hosts_restricted` is where that is decided, once per bind in `bind()` from
  the address that was bound, and never per connection: a wildcard bind
  answers the same way on every interface. Jupyter, Syncthing and Ollama each
  arrived at the same rule, which is why it was chosen over the
  allow-list-everywhere shape Vite and Transmission use. In the open case
  `origin_allowed` is handed the request's own `Host` and accepts only an
  origin naming it, after an `isascii()` check on that header, which is text
  off the wire and would otherwise reach `compare_digest`. The names are held
  lowercased, ascii, without brackets or a port, which `web_host_arg` enforces
  for the reason `web_token_arg` does: a name stored with a port matches
  nothing for ever, and a non-ascii one raises on every key press. `*` is
  refused too: a routable bind already answers to any name, and the flag is an
  allow-list, not a pattern. The names are kept in the order given rather than
  in a set, because the first one is what the printed URL uses when
  `--web-url` gave no address of its own.

  `--web-url` is the one way past `split_host`'s rule about a missing port,
  and it is a separate check, `public_host`, rather than a loosening of that
  rule. Behind a proxy the browser leaves the port out because it is the
  proxy's default and the proxy passes the name on bare, so the name it gave
  is taken with no port or with its own, and no other name is taken without
  this server's port. The origin it gave is held in the form a browser writes
  one, by `web_url_arg`, and is the only https origin `origin_allowed` will
  take, in either case. Its name also joins `hosts`, last, which is what
  restricts a routable bind once a proxy is named. Nothing reads an
  `X-Forwarded-` header and nothing should: anybody who reaches the port
  directly can send one.
- **A subscription and the `finally` that gives it back belong in the same
  `try`.** `wfile` is unbuffered, so writing the response headers can raise if
  the browser has already gone, and a subscription taken before that `try`
  leaks a client the feed keeps publishing to and nothing drains.
- **Publishing must cost nothing when nobody is watching.** Every publish site
  asks `bus.active` first, and a record or a snapshot is built only then. The
  display path builds neither today, so a publish that assembled one
  speculatively would be real work per flow on a busy link.
- **Three keys do not cross.** `WEB_EXCLUDED` in `keys.py` keeps them back.
  `esc` because ending the process for everybody, this terminal included, is
  not something that should arrive as a side effect of mirroring a keyboard.
  `q` because there would be nothing for it to do: it draws the URL of the
  page as a QR code, for a terminal, on the terminal, and a browser showing
  that page has the address in its own bar. Allowing it would give a browser
  a key that appears to work and visibly does nothing. `k` because a
  browser's table has a head of its own that is always there, so pinning the
  terminal's would move something no browser can see; see "The terminal is
  shared state".
- **One key goes the other way, and it is the page's own.** The down arrow
  works the Follow box, and `web.html` answers it without telling anybody.
  That is not the page hardcoding something the terminal names: following the
  tail is a fact about one tab, the collector holds no state for it and has no
  name for it, and two windows on one run scroll independently. So it is in
  neither `KEYS` nor the greeting, gets no button, and is in neither listing,
  and nothing about the parity `test_key_help` holds is touched by it. The
  terminal has no equivalent to offer: a console cannot hold its view still
  without holding the flows back, which is what `space` already does, and
  `Keyboard.poll` swallows the arrow sequences on both platforms so that a
  cursor key is never read as the escape that closes the program. Three things
  about where it sits in the keydown handler are easy to undo and quiet when
  undone, and `test_web_server` greps for all three: it is answered above the
  readonly guard, because nothing about it reaches the collector and the
  reader of a display-only session is the one most likely to want it; above
  the guard that leaves a keystroke to a focused input, because clicking the
  box leaves the focus on it and the arrow pressed straight afterwards is the
  natural way to change your mind; and with `preventDefault`, because the
  browser's own answer to the arrow is to scroll, the scroll handler reads the
  position back into the box, and at the tail that puts the tick straight back
  on. That is a guard rather than an observed scroll: `body` is
  `overflow: hidden` and the flows scroll inside `main`, so whether the arrow
  scrolls anything at all depends on what the browser has decided to focus.
  It works the box with `click()` rather than by assigning `checked`,
  which fires no `change` event, so the one handler that decides what turning
  Follow on does stays the one handler. It is answered below one guard rather
  than above it: nothing is forwarded at all while a flow dialog is open,
  because the dialog is what the reader is looking at and the arrow scrolls
  what is in it. `test_web_server` greps for that order too, since flipping it
  would toggle Follow behind a dialog and nothing would complain.
- **The banner is rendered twice, and only for that.** The line pointing at
  the `q` key is the one thing the two readers are not shown alike, for the
  reason the `?` listing is: offering a browser a key the control route then
  refuses advertises something that is not there. `write_banner` takes a flag
  and `cli.main` calls it a second time only when the flag would change the
  answer. `test_web_keys` pins it in both directions, because the failure that
  costs anything is the quiet one where both copies come out the same.

The `--json` interactions are worth knowing because each of them is
unreachable from a terminal, so none of them existed as a question before this
did. Anything that draws on stdout has to ask whether there is a terminal to
draw on: the `x` key writes its clear escapes only when there is one, and so
does the `b` key, which otherwise puts a scroll region and two rows of status
bar into the middle of somebody's data and then repaints them twice a second.
Pause is the other way round, holding the browser view while stdout keeps
flowing, because that is the part of the interface documented as parseable.
`test_web_keys` pins all three.

**The question all three are asking is `jsonout.to_stdout`, and it is not the
same question as whether `--json` was given.** Since 0.15.0 the flag takes a
destination: named a file it appends the records there and leaves the display,
the keys, the bar and the browser exactly as a run with no flag at all. A path
is a true value, so a guard left as `args.json` would go on suppressing a
console nobody asked it to suppress, and nothing would raise. That is why the
predicate is a function in `jsonout.py`, low enough for `keys.py` to import,
rather than a comparison written out at each site that asks it. The
sink is not pausable either, and for the reason stdout never was.
`test_json_dest` holds the table and the file together, since either one alone
still looks right.

The `b` key is the one of those where the setting and the drawing had to come
apart, and answering them as one was a defect rather than a simplification. It
means the status bar, and there are two of those: the rows on the terminal and
the footer in the browser. `hide_status` is what both read, so the key moves it
whatever is watching, and a run with no terminal used to leave it exactly where
it started, which is why the key did nothing anywhere and a reader pressing it
in a browser watched their own footer stay put. What the guards still decide is
whether the bar on stdout draws, never what the setting says.

**That was true of the key and not yet true of the guard**, from 0.13.0 until
0.16.0, because the guard asked whether there was a bar object rather than
whether it had anywhere to draw. Every run has one, built before anything knows what
stdout is, so a redirected run went down the drawing path and met the only
refusal left on it, the check for room. The reader was told there was no room
in a window this size, which was never the trouble, and the setting stayed
where it was while they were told it. `StatusBar.drawable` is the terminal
question on its own and is what the key asks now, which leaves `usable`
meaning what it always did and leaves the words about room for a window that
really is too short. `StickyHeader.drawable` is the same split for the same
reason, and the two are spelled alike on purpose: one window, one keyboard,
and a reader who presses `b` and `k` in the same minute should not be told two
different stories about the same terminal.

The browser's footer keeps the country credit when it hides the figures,
because the flags are still up in the rows above and CC BY 4.0 asks for the
attribution to be wherever the material is: a reader who wanted fewer figures
did not waive DB-IP's credit.

Whether a key may be pressed and whether it deserves a button are two
questions, so `keys.py` keeps two tables. `WEB_EXCLUDED` is what a browser may
not press at all, and holds `esc`, `q` and `k`. `WEB_UNLISTED` is what it may
press but gets no button for, and holds `?`: the drawer is already the list
that key would print, so a button reading "this list" beside the list would be
absurd, but somebody who knows the program will still reach for the key.
`web_keys` is the first set and `web_buttons` the second, derived from it, so a
key can never gain a button it is not allowed to press. The page asks
`hello.pressable`, not its own buttons, when deciding whether to answer a
keystroke.

The `?` listing is the one place the two views are shown different text rather
than the same characters: the browser's copy leaves out `esc`, `q` and `k`,
none of which it can press. `controls.listing` writes to stderr directly rather
than through `controls.out`, which is a tee and would publish the listing a
line at a time dressed as replies to keys nobody pressed.

### Asking about a flow

Clicking a row in the browser opens a dialog holding everything known about
that flow, the datagram it arrived in, statistics for each of its two ends, and
statistics for the pair. `traffic.py` accumulates the last two, `detail.py`
writes the report, and `web.py` takes the question. The terminal has no
equivalent and that is accepted: there is nowhere on a console to put it.

The reasoning that is not in the code:

- **The report is built on the receive thread, and there was never a choice
  about that.** The tally is mutated there, so no HTTP handler may read it.
  The dialog therefore works the way the `?` key already works: the page POSTs
  an ask to a `detail` route, the handler validates it and puts it on a
  bounded queue, and the receive loop drains that queue beside the key queue,
  builds the report from state it owns and publishes a `detail` event. What
  the POST answers is `{"queued":true}` and never the report.
- **Every browser receives every answer, and the ask's own id is what sorts
  them out.** Publishing to the one client that asked is the alternative, and
  it would mean the feed learning which client an ask came from, which is a
  thread boundary `feed.py` deliberately does not cross. At `MAX_CLIENTS = 4`
  the cost of the broadcast is three pages parsing a frame and dropping it.
- **The route is allowed under `--web-readonly`, so the readonly refusal moved
  under the `key` branch.** Read-only is about not changing what the collector
  is doing, and asking what a flow was changes nothing. The origin check stays
  shared, because the reasoning behind it has nothing to do with what the
  request goes on to ask for.
- **Direction in `traffic.py` is relative to the endpoint**, where everywhere
  else in this program it is relative to the network edge. *In* means the
  endpoint was the destination and *out* that it was the source, so a public
  server's panel says it sent what it served while the summary's external
  table calls the same bytes inbound. That is two questions about one set of
  bytes rather than a disagreement, and it is the one semantic trap in the
  feature. It is written on the module, in the report, and in the README.
- **The ring and its bound.** `cli.main` keeps flows by serial in a
  `detail.Ring`, filled in `publish_flow`, so a run with nobody watching keeps
  none of it. The bound is `DETAIL_RING` per watcher, which matches the page's
  own `MAX_ROWS`: keeping more would be keeping records for rows nothing can
  click, and keeping fewer would leave rows on the page this could no longer
  describe. Per watcher is the part that matters, and a filter is why. Each
  watcher has a window of the last `DETAIL_RING` flows it was actually sent,
  a flow nobody was sent is not kept at all, and a record stays while any
  window holds it, so the flows a narrow filter hid cannot push out its rows,
  not even with an unfiltered tab open beside it. One more window, of the last
  `DETAIL_RING` flows sent to anybody, covers a tab back from the background:
  that is a new subscription with an empty window, and its rows were sent to
  the one before, whose window went when it did. That reaches exactly as far
  as the single ring used to, and no further, which is why a filtered tab that
  has been away can find its older rows gone. The worst case is five windows'
  worth of records at `MAX_CLIENTS` of four, each a record and a reference to
  a header. Windows of watchers that have left are let go on the receive
  thread when the next flow is kept, from the ids `Feed.flow` hands back
  beside the takers, in the same pass under the lock, rather than by the
  request thread that saw the tab close, because the ring is the receive
  thread's. `test_detail` walks the windows with a bound of three and
  `test_web_keys` checks a hidden flow cannot be asked about. A serial the
  ring has dropped is the ordinary case rather than an error, and
  `detail.report` answers it with the endpoint and pair panels, built from the
  addresses the ask carried. That is what the ends are on the ask for.
- **The serial is never reset, not even by the c key.** A page holding rows
  from before a clear must not have them answered by flows from after it.
- **A serial is checked against the ask's ends before it is believed, and
  that is not belt and braces.** Serials start again at 1 on a restart that
  did not `--resume`, and `--web-token` exists so that a bookmark survives
  one, so a reconnecting tab arrives with a page full of the previous run's
  serials on its rows. A resumed run carries the serial on, and past a crash
  moves it further on still, but the check is what makes either safe rather
  than merely likely. Answering one of those out of the new run's ring shows
  a reader an entirely different flow under a title naming the one they
  clicked, which is worse than saying nothing. `report` calls it held only when
  `flow_endpoints(rec)` matches the ends the ask carried, and `test_detail`
  pins both directions.
- **Text off the wire may not reach a report unchecked.** `_detail` in
  `web.py` refuses anything that is not a whole number in range, a bool wearing
  one (`isinstance(True, int)` is True), a body carrying a field it does not
  know, or an end that is not an address. Each end is parsed and written back
  out through `ipaddress`, which gives the spelling netflume decodes into, so
  that what a browser sends back matches a key in the tally rather than merely
  looking like one.
- **Every value in the report is formatted in Python.** The page names no
  field, no flag and no protocol, for the reason it hardcodes no column and no
  key: a service name is whatever this machine's services database calls that
  port, and a second opinion written in JavaScript would be a second thing to
  keep in step with `values.py`. A section is a title and a list of (label,
  value) pairs, a table is a head and rows of finished strings, and the page
  has exactly two renderers. The dialog's own title and the sentence about a
  flow the ring has dropped come over the wire for the same reason.
- **And painted in Python, in the vocabulary the rest of the program
  already uses.** The colour rides to the browser as escape codes inside those
  finished strings, and `web.html` turns them back into spans with the `ansi`
  converter a flow row and the captured prose already go through, so the
  renderers put their text on the page with `appendChild(ansi(...))` rather
  than into `textContent`. A per-field class chosen in JavaScript would be the
  page deciding what a field is, which is the one thing this whole feature is
  arranged to stop; `test_web_server` greps for both calls, since escape codes
  assigned as text would appear on the page as characters and nothing at
  either end would fail. The rule the colours themselves follow is set out in
  the comment above `_paint` in `detail.py`: a figure is cyan and whatever
  restates or measures it is grey, an identity takes the colour its kind is
  given elsewhere, a direction takes the colour `display.way` chose for the
  arrow, and prose and raw record fields are left alone, because grey arrives
  in the page as the ink the label column is drawn in. `address_colour` moved
  from `cli.py` to `display.py` for that: the summary and the dialog both
  paint an address, and two mappings for one question would be two things to
  drift apart. A browser refusing colour has it taken out at the boundary by
  `cli.detail_for_web`, which is `for_web` for a structure rather than for a
  block of prose, and it stands on `colour.strip_payload`. Nothing threads a
  colour setting down into the report, for the reason nothing threads one into
  the summary.
- **The flags are spelled in the decoder's bit order**, so "ACK, SYN" rather
  than the "SYN, ACK" a handshake is usually described as. That is the order
  the letters run in the FLAGS column of the row the dialog was opened from,
  and a reader comparing the two should not have to reorder one in their head.

Two things about the page are easy to get wrong.

- **The keydown handler bails while the dialog is open.** Otherwise `x`, typed
  into a dialog opened from a row, clears the table underneath it. Escape is
  safe without any of that: it is in `WEB_EXCLUDED` and never forwarded, and
  it is what closes a dialog natively.
- **One `close` listener clears the timer and the outstanding ask.** Escape,
  the backdrop, the Close button and `park` all end up there, so there is one
  place the state is put back. The timer is stopped before a new one is
  started, so two open-and-close cycles cannot leave two timers asking, and
  the ask id is stepped on so a reply already in flight is not rendered into a
  dialog the reader has closed. `park` closes the dialog rather than clearing
  anything itself, since the answer comes back on the stream it has just given
  up.

Nothing in the suite runs the page, so the dialog's own behaviour is a manual
check, as the QR code and the flags are. Click a row, watch the figures move on
their own, press Refresh, close it three ways, and type `x` inside it.

### Filtering new flows

The box beside the Keys button takes one term, and after it is applied a tab
is sent only the flows the term is exactly one of the addresses, ports,
service names or hostnames of, with case folded. The term belongs to one
tab's subscription: two tabs filter independently, the terminal is untouched,
it is in neither `KEYS` nor the greeting's key table, has no flag, and works
under `--web-readonly`, since it changes what one browser is sent and nothing
the collector is doing.

**The collector does the matching, and the details dialog is why.** It was
written in the page first, which is where a filter over a table naturally
goes, and it broke the ring: every flow published took a place in
`DETAIL_RING` whether a tab showed it or not, so a narrow filter on a busy link
let four thousand hidden flows push out the records of rows still near the
bottom of the page. The collector cannot keep records by what a tab shows
unless it knows what a tab shows, so the filter moved to where the flows are
sent from. See "The ring and its bound" above for what the ring does with that.

Seven things about it are easy to break.

- **What a flow can be matched on is `filter_terms` in `display.py`.** It asks
  the questions `endpoint` asks, the same way: both ends from
  `flow_endpoints`, nothing at all for an end with no address, which the row
  draws as a dash, a port only where the row prints one, `service_name` for
  each port and `resolver.lookup` for each address. `publish_flow` works them
  out only while `Feed.filtering` says some tab has a filter, and they never go
  in the payload: the page is sent what it asked for and has nothing to look
  through. `test_web_server` greps the page for `payload.terms` and for any
  mention of a filter inside `addFlow` to keep it that way.
- **Case is folded once, in Python, with `casefold`**, on the term in
  `Client.set_term` and on a flow's terms in `Feed.flow`. One fold on each side
  in the same language is the only way the two agree about what a capital is,
  and a hostname from mDNS can be in any script.
- **A request thread sets the filter itself, under the feed's lock.** That is
  the one thing a request thread does beyond putting a key or a question on a
  queue, and it is allowed for the reason subscribing is: it changes what one
  browser is sent, not what the collector is doing. The lock is also what makes
  it exact. The `filter` event goes on that client's queue in the same breath
  the filter changes, and every publish takes the same lock, so the event sits
  exactly between the last flow sent under the old filter and the first under
  the new. The page writes its note when that event arrives rather than when
  it posts, which is what puts the note on the right line.
- **A flow published without terms is let through.** `terms` is None when the
  publisher asked `filtering` a moment before a filter was set. A row too many
  under a filter just applied is a smaller wrong than a row lost from a view
  that asked for everything, and `test_web_feed` pins which way round it is.
- **A tab back from the background asks for its filter in the stream's query.**
  Giving the stream up makes a new subscription, and setting the filter on it
  with a second request would let everything published in between through.
  The page puts the term the reader wants in the query, from
  `reconnectTerm`, and not the last one the collector accepted. That was
  tried first and each round of review found another moment a stream could
  drop in: before a request was answered, after the answer and before its
  `filter` event, or with the answer lost. Every one of them reconnected under
  a filter the reader had already left, with flows under it coming through
  until the greeting sent the wanted term again. The wanted term is safe in
  the query because length is the only thing the collector refuses a term
  for, and a stream refused over one gives up rather than retrying, so a term
  past the greeting's `filter_max`, or any term before a greeting has said
  what that is, falls back on the accepted one and is refused by its request
  instead, where the refusal is only a note. A stream that drops on its own
  is the same case arriving by another door: the browser retries with the
  address the stream was opened with, which holds whatever term was wanted
  back then, and the row the replay starts after as it was back then too. So
  the error handler closes every stream that drops and reconnects itself,
  after `RETRY_WAIT` and then longer, from the term wanted and the newest row
  held now. Left to the browser, the retry arrives under the old term, and
  every flow before the page sends the new one comes through; and under
  `--resume` a restart is a dropped stream too, where the old row would replay
  thousands of rows the page already has, or for a tab that never
  reconnected, none of the ones it missed.
- **A term applies on Enter or blur, and an empty box applies at once.** The
  match is exact, so applying as each character is typed would throw away
  every flow that arrived while `443` went through `4` and `44`. Clearing can
  throw nothing away, so it does not wait. Enter has a `keydown` listener of
  its own beside `change`, because a search box may answer Enter with a
  `search` event and nothing else; Chromium fires `change` too, which is why
  losing the listener would pass a check made only in Edge or Chrome. The
  same listener stops the down arrow going any further. The document's
  handler answers that arrow above its guard for a focused input, so that
  it works on the Follow box, and without the stop an arrow typed into the
  filter box toggled Follow as well. It stops propagation and does not
  prevent the default, since moving the caret is still the arrow's job there.
- **A refused term comes back out of the box.** The page puts what it wants
  back to the term the collector accepted, and puts the box back too while
  the box still reads the refused term, so the box never shows a filter that
  is not the one in force. A box the reader has typed into since is left
  alone, because that is a term on its way rather than one that was refused.
  A request whose answer never arrived is not a refusal and takes none of
  that path: the collector sets the filter and queues the `filter` event
  before it writes the answer, so a lost answer may belong to a term already
  in force. Nothing is put back; the term is asked for once more after
  `RETRY_WAIT`, which changes nothing if it did land, and a `filter` event
  naming the term still wanted is what marks it accepted.

Nothing in the suite runs the page, so the filter is a manual check too. Send
traffic, filter on a port and on a service name, watch rows stop arriving and
the rows above stay, click a row shown under the filter once a few thousand
hidden flows have gone by, switch away from the tab for longer than the grace
and back, and clear it.

### Scrolling back in time

With a store, which is the default, a reader who scrolls to the top of the
table is sent the flows that came before the oldest row the page holds, out of
the store, and the page puts them on above. It is the second question the
store answers, beside the replay a tab back from the background gets, and it
goes by the same route for the same reason: the store's connection is the
receive thread's. The third, a search, goes by another; see "Searching stored
flows". The page POSTs the row to look before to a `history` route, the
handler validates it and puts a `("before", client, ingest_id, term, ask)`
entry on the same `lookups` queue a replay's `("after", ...)` entry goes on,
and the receive loop walks the store backwards and publishes a `history` event
to that one client. Under `--web-readonly` it is allowed, as the filter is: it
changes what one browser is sent and nothing the collector is doing.

Seven things about it are easy to break.

- **The answer obeys the filter the tab is showing, and the collector does
  the matching.** The term travels on the queue entry, read off the client
  under the feed's lock when the ask is taken, and `history_flows` matches
  it with the same `filter_terms` the live path uses. A filtered walk has to
  read a row to know whether it counts, so it is bounded twice: `HISTORY_ROWS`
  matches or `HISTORY_SCAN` rows read, whichever comes first. Rows above the
  filter's line on the page are unfiltered live rows, and rows a scroll back
  fetches above those are filtered; that is what was asked for and the
  README says so.
- **The answer carries a cursor, and is sent even when it carries no rows.**
  `before` in the payload is the oldest row the walk reached, not the oldest
  it matched, and the page's next ask starts there. Without it a filtered
  walk that found nothing in four thousand rows would be asked for the same
  four thousand rows for ever. `more` says whether there is anything older
  at all, and the page writes the "start of the stored flows" line and stops
  asking when it is false. `asked` echoes the id the page gave the ask, which
  is how an answer from before a clear or a filter change is recognised and
  dropped, the way `askId` does it for the dialog. It was the cursor once,
  and that could not do it: the ask made after a filter change usually names
  the same row as the one it replaced, so the old term's answer passed for
  the new one's and the real answer was then dropped. A row that will not
  read is passed over, unlike a store that will not read, below: the cursor
  goes past it, and the terminal is told once a run by `passed_over`, which
  names the row and the line that raised and which a replay uses too. A
  read that stopped at such a row would stop at it on every scroll and
  every reconnect, and one that let it raise stopped the collector, which
  is what a tab back from the background used to do. Three things make a
  row reach that guard at all: the store hands `record_json` back as bytes,
  since read as text one byte that is not UTF-8 failed the whole query
  inside SQLite; `stored_record` refuses `NaN` and `Infinity`, which decode
  and draw and then break the page's `JSON.parse` for the whole event; and
  the guard covers the decode, the filter and the draw alike.
- **The cursor is forgotten whenever `keep` takes rows from the top, and
  whenever the filter changes.** A cursor is only right while the page's
  oldest row is the one the walk was continued from, and only under the term
  the walk read rows for: a filtered walk passes over rows that do not match
  its term, and a later term might have matched them. Rows trimmed from the
  top make the page's oldest newer, so `keep`'s oldest-first branch puts
  `historyCursor` back to null and `historyDone` back to false, and the next
  ask starts from what is actually there. `filterTook` does the same on a
  change of term, drops the ask in flight, whose answer was made under the
  old one, and takes the start line off the page, since the new term's older
  rows would otherwise go on above it; `clearTable` does both. A store that
  could not be read answers with `failed` rather than an empty answer,
  because an empty answer with `more` false is the start of the history and
  the page would write the line saying so on an I/O error; the cursor stays
  and the next scroll asks again.
- **While the reader is up in the history, the newest rows go, not the
  oldest.** The bound is the same `MAX_ROWS`; what changes is which end
  `keep` takes from. With Follow off the oldest rows are the ones being read,
  so a prepend of five hundred rows to a full page would otherwise be trimmed
  away in the same call that added it. The newest go from the queue first,
  which nothing has painted, and from the bottom of the page only when the
  page alone is over the bound, which only a prepend can bring about while the
  reader is at the top of it; a reader a few hundred rows up from the tail
  never sees a painted row vanish. They are counted in `droppedNewest` rather
  than `trimmed`, because they are not lost the way the oldest are. Only flows
  and their extra lines go from that end: prose is kept, since a key's reply
  or a filter's note is replayed by nothing, and the newest flow above it goes
  instead, which keeps the flows one unbroken run. And they
  go down to the bound exactly, not to `TRIM_TO`: a trim of a thousand at a
  time keeps the rows that arrive between one trim and the next and drops the
  ones in between, which is a history full of holes, and a replay that starts
  after the newest kept row cannot fill a hole in the middle. That was found
  by driving the page in a headless browser, not by reading it. Stopping at
  the bound means every newer row goes once it is reached, so what is kept is
  one unbroken run ending where the replay begins.
- **Coming back to the tail fetches what was dropped, through the replay a
  returning tab gets.** `resync` paints what is pending, so the newest row the
  page holds is on it, sets `lastIngestId` to that row, and reconnects: the
  greeting is followed by a `restore` of everything after it, up to
  `RESTORE_MAX`, and the live stream carries on from there. It is the one
  reconnect the page makes on purpose while the stream is fine, and
  `resyncing` keeps the greeting from writing "reconnected to the collector",
  which would read as the collector having gone. Both ways of turning Follow
  on come through `followed`, because the scroll handler sets the box
  without firing `change`. `park` has the same debt to settle: `noteIngest`
  raised `lastIngestId` for every row sent whether or not it was kept, so a
  tab parked while up in the history sets it back to the newest row on the
  page before it closes the stream, or the replay on the way back starts past
  the hole. `test_web_server` greps both.
- **Prepending puts the scroll position back itself, and the browser must not
  also do it.** `overflow-anchor: none` on `main` is what keeps Chrome from
  adjusting for content inserted above the viewport on its own account; with
  both, the view moves twice. One mechanism, in every browser.
- **The trigger has to work where scrolling fires no event.** A table shorter
  than the window has nowhere to scroll to, so the scroll handler never runs.
  A wheel turned up at the top asks and clears Follow, and turning Follow off
  by the box asks too, which is the way that works on a phone. The scroll
  handler asks within `HISTORY_NEAR` screens of the top, and the answer's
  handler asks again while the reader is still there, which is what walks a
  filtered search on through rows that do not match.

The rows a scroll back fetches are numbered on from the live serial and are
not put in the details ring, so a click on one is answered from the addresses
it carries, as a click on a replayed row is. Nothing in the suite runs the
page, so the feature is a manual check: send traffic until the page is full,
scroll to the top, watch older rows arrive and the view hold still, keep
going until the start line appears, apply a filter and scroll up again, then
scroll back to the tail and watch the rows that arrived meanwhile be sent
again.

### Searching stored flows

A second page looks through the flow store by source address, destination
address, port and timeframe. It answers at `search` beside the live page's own
address, and the live page links to it only when the greeting says `search`,
which it does only where there is a store. `search.py` walks the store,
`web.py` validates the request and runs the walk, and the receive loop in
`cli.py` draws the rows. The page holds no stream, so it is not one of the
`MAX_CLIENTS`, and its answer comes back in the response to the POST that
asked rather than as `{"queued":true}`, since it has nothing to hear an event
on. It is allowed under `--web-readonly`, as the filter and the scroll back
are: reading what was stored changes nothing the collector is doing.

**The collector does the work and the page does none of it.** That is the rule
the dialog and the filter follow, and it bites harder here, because a search
is where a page would most naturally reach for time arithmetic and sentences
of its own. The page sends the boxes as they were typed. The collector reads
the timeframe in its own time zone, writes back the From it resolved and a To
only where one was typed, says which zone beside them, spells out each day
line, and writes the summary under the table and the name of the button beside
it. `test_web_server` greps the page for a column name, for `Date` arithmetic
and for the collector's sentences, and checks that it reads every part of an
answer. The one sentence the page has of its own is for a collector it could
not reach, which by then has sent no words to show.

Fifteen things about it are easy to break and quiet when broken.

- **SQL walks one index and Python does every other test.** `walk_sql` names
  at most one address, so SQLite walks one index in the order the page shows,
  bounded by the timeframe, and the second address and the port are tested in
  `_matches` as the rows pass. The port is left out of the SQL because no
  index answers "either port column", and an `OR` across two columns makes
  SQLite give up the ordered walk for a temporary b-tree sort of everything
  the timeframe holds, which cannot be stopped until it finishes. A walk in
  Python looks at the clock every `CHECK_EVERY` rows and stops at
  `SEARCH_BUDGET`, with a cursor to carry on from.
- **The cursor is the last row passed, matched or not, and it always
  advances.** A search stopped by its budget in a run of misses carries on
  after them rather than reading them again, and a cursor naming rows that
  have since been pruned still works, because it is compared as a value,
  `(received, ingest_id)`, and never looked up. `test_search` prunes under
  one.
- **A continue is clamped to the cursor in Python as well as by the row value
  in SQL.** The row value alone is correct, but SQLite then starts the scan at
  the timeframe's edge and skips forward to the cursor inside the engine,
  where the budget cannot stop it: 31.7 ms against 0.002 ms on 600,000 rows,
  measured. `EXPLAIN QUERY PLAN` prints the same line either way, so no test
  of the plan can see it, and `test_search` checks the bound `walk_sql` binds
  instead.
- **The cursor carries the timeframe its first page resolved.** `lo` and `hi`
  go into it, a continue posts no `from`, `to` or `last`, and one that does is
  refused. Resolved again, a "last hour" would slide on with the clock between
  pages, and the reader paging back through it would be paging through a
  window that moved.
- **Every number in a cursor is bounded before anything uses it.** The cursor
  is the collector's own and the page hands it back unread, but it is still
  text off the wire. `_cursor` holds its times to `CURSOR_TIME_MAX`, its
  ingest id and count to what SQLite stores and its day to its shape, and
  tests each before anything converts or binds it. Unbounded, each one raised
  further on, a time in `datetime` on Windows and an id at the SQLite bind,
  and an exception on a request thread is swallowed: the browser sees a
  dropped connection and no sentence. `CURSOR_TIME_MAX` is a day past the
  year 3000 rather than at it because a To is local time, and the last minute
  a box takes is after 1 January 3000 UTC anywhere west of UTC.
- **A box names a whole minute.** A From is the start of the minute it names
  and a To is through the end of its minute, `math.nextafter(t + 60.0, 0.0)`,
  so the same minute in both boxes is that minute. A typed To is written back
  into its box as a minute, and while a To was read as the first second of
  its minute, searching again from the boxes stopped at the top of that
  minute and missed every flow that had arrived in the rest of it. A browser
  run found it, not a test. `box_text` floors to the second for the same
  round trip, since `fromtimestamp` rounds to the microsecond and would carry
  the last instant of a minute into the next one.
- **Only a typed To is written back, and only on a new search.**
  `search_request` answers `to` as null for a preset, for an empty To and for
  every continue, though the bound the walk runs to is unchanged: no To is
  still now. The page opens on a preset, and while every answer wrote back
  the To it resolved, the box was filled from the first second and every
  later search from the boxes stopped at the minute the page opened, leaving
  out every flow since and saying nothing. An empty To already means now, so
  leaving it empty is the truth. The same write turned a From in the future
  with no To into a To of now, and the next search was refused with "From is
  after To". The page writes the boxes back from the answer to a new search
  only, since a continue's answer overwrote a time being typed, and
  `test_web_server` checks that both writes sit inside the one `if (fresh)`
  block. A review found it and a browser run confirmed it.
- **A typed year outside 1971 to 2999 is refused by the parsed year, before
  the platform's clock is asked.** Windows cannot convert a local time before
  1970 and its clock ends in the year 3000, where Linux converts both, so
  without `FIRST_YEAR` and `LAST_YEAR` the same input was refused on one
  platform and taken on the other. A span longer than the clock has run is
  cut in `search_request` to one that starts before any flow could have
  arrived, for the same reason.
- **What a reader types is parsed in Python, and port 0 is a port.** Every
  test of the port is `is not None`, and `_whole` refuses `true`, which
  `isinstance(True, int)` would let through. The page sends a port as a number
  only when it is five digits or fewer and as the text otherwise, so that the
  collector is what refuses it: `NaN` would go over the wire as null, which is
  no port, and so would `Infinity`, which a few hundred digits become, and a
  typing mistake would search every port. `_address` strips an address,
  insists on a string, since `ip_address` reads 5 as `0.0.0.5`, and writes it
  back out through `ipaddress` in the spelling netflume decodes into, so
  `2001:DB8::0001` finds `2001:db8::1`.
- **The store indexes the address a row draws.** `FlowStore.write` puts
  `flow_endpoints` in `src_addr` and `dst_addr` rather than the raw fields,
  because an exporter that sends only post-NAT addresses has nothing under the
  raw names, and the row, the filter and the tally all ask `flow_endpoints`.
  It applies going forward and with no schema change, which `SCHEMA_VERSION`
  rules out: rows such an exporter sent before it stay unfindable by address,
  and the README says so.
- **Rows are drawn on the receive thread, from what the record kept.**
  `search_answer` draws each record with `row_cells` under the keys as they
  are now, with its time from `_timestamp` and its names from `StoredNames`,
  never from the resolver: what an address answers to today is not what it
  answered to then, and asking would start a lookup for every address on a
  page of history. The names are only as good as what `flow_record` kept. It
  looks them up, and the countries `--json` carries beside them, by the
  `flow_endpoints` pair the row and the index use, so a flow with only
  post-NAT addresses keeps the names its live row showed. Before the release
  with the search page it looked them up by the raw `src_addr` and `dst_addr`,
  so such a flow stored then has no name, and its searched row shows addresses
  where its live row showed names. `test_flow_display` holds `flow_record` and
  `StoredNames` to the same pair. A searched row takes no serial and goes in
  no ring, since it was counted when it arrived and cannot be clicked, and
  `test_web_keys` checks the live serials count on across a search. The day
  lines follow the day the TIME cell prints, worked out once and handed to
  `row_cells` as `when`, so a record with no `_timestamp` still sits under the
  day its cell shows. The flags are the exception, coming from the database
  loaded now, and `country_credit` puts that database's credit on every
  answer, since the licence asks for it wherever the flags are shown.
- **The drain sits beside the lookup drain, above the socket read, and asks
  nothing but the queue.** Nobody watching is the ordinary state during a
  search, since the search page holds no stream, and a pause holds live rows
  and has none here to hold. A test of `bus.active` or of pause would leave
  every search to wait out `SEARCH_WAIT`. A first draft had the drain below
  the socket's timeout `continue`, and a search was drawn only once a
  datagram arrived; `test_web_keys` searches with nobody watching and nothing
  arriving.
- **A draw that fails is answered and is not fatal.** `answer_search` catches
  whatever `search_answer` raises, puts `SEARCH_UNREADABLE` on the job, which
  the request thread answers as a 500, and only then prints the failure, as a
  repr, the first time in a run and never again. A stored record is whatever
  an exporter sent and the store kept, and the receive loop must not die for a
  search. Printed once because the route is open to anybody with the token,
  `--web-readonly` watchers included, and every search that reaches the record
  fails again: printed each time, a reader pressing the button would be
  writing lines on the terminal, which is why `port_told` says its notice
  once. The limit is worth saying plainly: one stored record that cannot be
  drawn fails every page that reaches it, and since the failure carries no
  cursor the way past it is a search that leaves it out, by a narrower
  timeframe or by an address or a port the record does not have.
- **One search at a time, and every answer past the door written in one
  place.** `search_slot` is taken without waiting and outside the `try`, so a
  search refused for being second never releases the first's slot, and it is
  given back in a `finally` that covers writing the answer, since a browser
  that has gone makes the write raise. `SEARCH_QUEUE_MAX` is two: one for the
  job being drawn and one for a job whose request thread gave up waiting,
  which the loop skips by `abandoned`. A store that cannot be read is a 500
  with a sentence and never an empty result, which would tell the reader there
  was nothing to find. `_search_answer` writes every answer past the door,
  refusals included, and puts the columns and the zone on each, because the
  search page has no greeting: a page that opened into a refusal would
  otherwise have no table head and no words beside its timeframe. The door is
  the exception, and is `_refuse`'s plain text with neither: the 404 a wrong
  token or Host gets, the Origin's 403, the 400 for a body whose length is
  missing, unreadable or too large, and the 404 of a run with the store off.
  The page shows each of those in the words it came in.
- **What both pages share is spliced in, not copied.** `web-shared.css` and
  `web-shared.js` go into both pages at `SHARED_STYLE_MARK` and
  `SHARED_SCRIPT_MARK` when `load_page` reads them, before `content_policy`
  hashes the inline blocks, so each page is still one file and its policy
  names the text a browser is handed. `splice` refuses a page unless each
  marker is in it exactly once, and names the page, since there are two to be
  wrong: a missing marker is a page with no converter and a doubled one a
  page with two, and the browser says nothing about either. It replaces with
  a function, so the backslashes all through the converter's pattern are
  never read as a template. Each page has a policy of its own, since one
  naming both pages' hashes would let either run the other's script. And the
  search page's `BASE` is not the live page's: it answers at `.../search`
  while the font and the route it posts to sit beside the live page, so it
  takes `search` off the end of its own address. `test_web_server` checks
  that each marker sits in the block it belongs in, and after `BASE`.

The page appends each answer to its table in one fragment, so the table is
laid out once per answer rather than once per row. That is the saving "One
frame, one append" makes for the live page, and the search page needs no
queue for it, since its rows arrive in one piece or not at all.

Nothing in the suite runs the page, so it is a manual check too, against a
store large enough that a search can run out of time. Open the search page
with no live tab open and search, which is the case the drain's position is
for. Wait for the minute the page opened in to pass, send traffic, and search
from the boxes for a flow that has just arrived, once with the To left empty
and once with it on the current minute. Put a From in the future with the To
empty and search twice; the second is not refused. Page with the button to the
start of a large store, newest first and then oldest first, and watch the
count carry on and the day lines fall where the TIME column changes day. Run
with `--country` and check the flags and the credit at the foot of the page.
Type an address that is not one and read the refusal under the table.

## Resuming a session

`--resume` keeps the session in the flow store and picks it up at the next
start, so that a collector restarted under a container or a unit carries on
and a browser left open reconnects to the same view. `session.py` does the
saving and the loading; `Tally.state`, `Traffic.state` and `Ring.state` each
say what their own object holds, so the shape sits next to the fields. It is
off by default, because a terminal run stopped and started again usually means
to start afresh, and the image, the compose file and the installer turn it on.
The token is not part of it: a URL survives a restart only through
`NETTAIL_WEB_TOKEN` or `--web-token`, which was a decision about keeping the
token out of every file this program writes, and a run that resumes with a
token it made up says so at startup.

Fifteen things about it are easy to break and quiet when broken.

- **The session table is an addition, not a schema version.** `_check_schema`
  refuses any version it was not built for, so a bump would stop the previous
  release starting on a volume this one had touched, and rolling an image back
  is what somebody does when a new one misbehaves. `test_resume` builds a
  store the way the release before this one did and opens it.
- **Saved in the flows' transaction, before the flush.** The two go to disk in
  one commit, so a crash loses both from one moment. The save on the way out
  happens before `flow_store.close`, which is what commits it.
- **Loading is all or nothing.** `_build` turns the whole text into objects,
  the key settings included, and anything malformed raises there; `_apply`
  only assigns. A raise partway through applying would leave a run with half
  of each session. A file from another build or a damaged one is a line and a
  new session, never a refusal to start, since this runs where a service is
  restarting itself.
- **Objects handed out before the restore are filled in place.** The keys and
  the status bar hold `decoder.stats`, the tally, the resolver's stats and the
  sequence watch before any session is read, so `Tally.take` and the
  `clear`-then-`update` calls change those objects rather than replacing them.
  A replacement they did not hold would count flows nobody reported.
- **Every figure the tally holds has to be saved.** `Tally.COUNTERS` and
  `Tally.SCALARS` name them, and `test_resume` holds them against what `reset`
  sets, in both directions. A Counter goes as pairs rather than an object
  because `second_bits` is keyed by a number and `most_common` breaks ties by
  insertion order; peers go sorted so the same table always saves the same
  text.
- **Templates go back through `TemplateStore.put`, not the store's own.**
  `WatchedTemplates` records every put for the t key, and the store raises a
  `TemplateLearned` for each new one, so a restore through the subclass would
  report every template as just arrived. The base class's put and a
  `take_events` straight after are what make the restore silent, and a resend
  afterwards is still a resend, which `test_resume` checks with a real IPFIX
  datagram. The settings go back first, because the t key's setting may
  install the watched store, and installing one replaces what the decoder held.
- **The elapsed time is kept, not the start time.** A start time carried across
  counts the downtime as time spent watching, and every average over the
  session is diluted by it.
- **A setting goes back only where this run started the way the saved one
  did.** Each is saved as the value the run started with and the value it
  ended with. So a key pressed in a browser survives a restart, and an edit to
  the compose file that changes the same setting wins. `started_with` is noted
  when the `Session` is built, which is before the restore and before any key,
  so it is always what the command line and the settings file said.
- **A save is spaced by what it costs, and skipped when it would change
  nothing.** It runs on the receive loop, and with the endpoint and pair tables
  at their cap it was measured at about two seconds and 35 MB, so
  `SAVE_SPACING` makes the next one wait at least a hundred times as long.
  `--resume-every` is the floor, not the interval. The save commits, flows
  waiting beside it included, so the cost it measures includes putting it on
  disk. `fingerprint` stands in for comparing the text, and a save while
  running that would write what the last one wrote is skipped; the one on the
  way out never is, since what it adds is that the stop was clean.
- **Templates and sampling rates go back only from a young session.** They
  are an exporter's claims about itself, and one rebooted or upgraded while
  the collector was down may reuse a template ID for another layout, which
  would cut records up wrongly and silently until the next resend.
  `TEMPLATE_AGE` is half an hour, Cisco's default v9 template timeout. The
  counts of templates learned go back regardless, being figures about the
  session.
- **A restore is followed at once by a save.** From the moment a session is
  picked up the run numbers flows the saved serial does not know, so if it is
  killed before its own first save the next run must find a crash's leftovers,
  numbered past this run's skip. Without the save, two kills in a row hand out
  the same range twice. `test_resume` kills three runs in a row to hold it.
- **A session another run has written past is not picked up.** A save
  records when the next one was due, now for a save on the way out, and a
  restore refuses a session when the store holds flows that arrived more
  than `STALE_AFTER` after that. Clearing on a run without the flag covers
  this build; this covers a build that never clears, which is what rolling
  the image back to the release before this one runs.
- **A clock behind the saved one is not a young session.** `fresh` needs an
  age of zero or more as well as under `TEMPLATE_AGE`, because a machine with
  no battery backed clock boots behind and would otherwise trust day old
  templates as just saved.
- **Leaving the flag out lets the session go.** A run with a store that was
  not asked to resume clears the session row, so a session cannot come back
  weeks stale the next time the flag is given. `--resume` with the store off
  is a line and a run without a session rather than a refusal, because the
  two can come from different places, and the command line overriding a
  settings file is not something to refuse.
- **The resolver's counts are read while lanname's threads add to them.**
  `_settled` copies them and tries again when a key arrives mid-copy.

Three things around it changed because of it. The exit summary goes to stderr
only under `--resume`, since a browser left open would otherwise have a summary
put in the middle of its table at every restart, between flows that read as
one session either side of it. The greeting carries a `run` id and `resumed`,
so the page can tell a restart from a dropped connection and write one line
saying flows sent while the collector was down never arrived. And the page no
longer gives up after five failures. A collector being restarted is
unreachable for as long as the restart takes, which a stop and a later start
can make hours, so a stream that drops is retried for ever, by the page and
never by the browser, whose retry would reuse a stale filter and a stale row
to replay after. One refused outright is followed by a GET of the `ping`
route, because a browser hides the status of a refusal: nothing or a 503 is a
collector on its way down or not up yet and is waited out, a 204 is the
watcher cap and is given up on, and a 404 is said once and then asked about
every thirty seconds, since it is either a token from before the restart or a
reverse proxy answering for a container that is down, and the page cannot
tell which. An answer that arrives after the tab has reconnected another way
is ignored. A retry the page schedules itself does not fire in a hidden tab,
for the reason a hidden tab parks.

What is not kept is deliberate and written on `session.py`: the stream
positions of the sequence watch, so downtime is not reported as loss on the
network; the name cache and the l key's host list, which are lanname's; pause,
which is an act; and the per-second rates.

Nothing in the suite runs the page, so the browser half is a manual check:
open a tab on a collector started with `--resume` and a token, send traffic,
press a few keys, then `docker restart` it and, separately, stop it for a
minute and start it again. The rows should stay, the footer's figures carry
on, the keys stay lit, a click on an older row answer as before, and one line
mark the restart.

## There is a QR encoder in here

`qr.py` encodes the `--web` URL as a QR code and draws it out of half block
characters, which the `q` key prints. It is the one thing in this repository
that could obviously have been a dependency and deliberately is not, so the
reasoning is worth keeping.

What it would have cost is not what a dependency costs elsewhere. This program
installs three pure Python packages and nothing else, the suite has no
dependencies and is not meant to grow one, and the image pins every byte by
hash. The obvious library also carries `importlib-metadata`, and `zipp` behind
it, on the 3.9 CI gated on when this was decided, which would have made three
statements about what this installs false at once. The floor has moved since
and that particular dependency may no longer follow, but nothing about the
other two reasons moved with it.

What it costs instead is about 250 lines against a standard fixed in 2015,
which is write-once code. It is small enough to be worth it only because the
payload is one URL of this program's own making, which lets the general case
go: **error correction level L and versions 1 to 5 only**, and those five are
one Reed-Solomon block each, so there is no interleaving; no version
information block, which starts at 7; one alignment pattern at `4V+10`, which
is where 2 to 5 put their only one; and an eight bit character count, which is
what byte mode uses below version 10. That leaves 106 bytes of URL, and the
longest this program builds is nowhere near it. Anything longer gets its URL
printed alone, which was the point of the block anyway.

Four things about it are easy to break and quiet when broken.

- **Three mistakes kill the symbol and three do not, and knowing which is
  which is the whole of testing this.** Reversing the format information bits,
  putting either copy on the wrong axis, or leaving the dark module unset
  produces a symbol no reader will take, and every one of those happened while
  this was being written. Starting the pad codewords with `0x11` rather than
  `0xEC`, or choosing a different one of the eight masks, produces a symbol
  that scans perfectly and is simply not the one intended: a reader takes the
  length from the character count indicator and never looks at the padding,
  and the format information says which mask was used. So a change that looks
  harmless because it still scans may still be wrong, and `test_qr` is what
  says so.
- **The masks are scored before the format information goes on, and with the
  dark module still light.** The standard asks for the first and `_skeleton`
  arranges the second by reserving that module without setting it;
  `_apply_format` turns it on, which is the only place a symbol is finished.
  Score with either in place and a different mask wins about one time in
  twenty. Both symbols scan, so nothing fails except the vectors.
- **The renderer uses no escape codes, and that is why it survives.**
  `PlainStream` takes SGR out for a reader without colour, so a symbol drawn
  with reverse video would come out as blank lines in a redirected run while
  looking right on a terminal. Half blocks are characters and pass through
  untouched. Dark modules are drawn as the window's background, which is right
  on a dark terminal and inverted on a light one, and there is no way to ask
  which it is.
- **A symbol that will not fit is not drawn at all**, and three separate
  things go into deciding that. `fits` counts the URL at the rows it really
  wraps into rather than at one, because a name from `--web-host` or an
  address from `--web-url` makes a URL wider than the symbol above it easy
  and the block then scrolls its own top away. `cli.main` measures the scroll
  region rather than the window, because a sticky header and a status bar
  have taken rows off either end. And the
  window measured is the one the block is going to: `qr.window` asks about the
  stream it is handed, where `shutil.get_terminal_size` asks about stdout
  whatever it is handed, so `nettail --web > flows.txt` would otherwise
  measure the file and refuse to draw on the terminal beside it. A wrapped
  code and a code whose top has gone are both unreadable rather than merely
  worse, and the URL underneath costs the reader nothing.

The vectors in `test_qr.py` were taken from segno, once, with a correction
applied to it: its `write_padding_bits` extends the stream by a whole codeword
when the data already ends on a codeword boundary, which in byte mode is
always. The difference is harmless for the reason above, but anybody
regenerating those vectors has to apply the same correction or every symbol in
the file moves by one pad codeword and its check bytes with it.

There is no scanner in the suite and there cannot be one, so the manual check
is the real acceptance step: press `q` and scan what comes up, once on a dark
terminal and once on a light one.


## One frame, one append

Nothing the stream carries reaches the table as it arrives. A row is built when
its event comes in, held in a `DocumentFragment`, and put on the page once per
animation frame, with a single `toTail` at the end of it.

What that removes is layout, not building. `toTail` reads `scrollHeight`, which
makes the browser lay the table out there and then, so the queue turns one such
measurement per event into one per frame. A reconnect hands over a backlog of up
to `CLIENT_BACKLOG` events inside a single task, and letting go of pause does
the same. A task that stops to measure the page thousands of times is, from the
outside, a tab that has frozen. A long session seizing up looked at first like
the memory the history takes, and the code says it is this.

What each measurement costs is the colgroup's business rather than the queue's,
and the two were written a release apart. Under `table-layout: auto` a column is
as wide as the widest cell in it, so laying the table out is a pass over every
row there is, and the cost of showing one flow grows with the history behind it.
`table-layout: fixed` with widths from `COLUMNS` settles every column before a
row is read and takes that growth out. Neither replaces the other: the fixed
layout makes a measurement cheap, the queue makes there be one measurement a
frame, and the queue is also what keeps rows in the order they arrived in, which
nothing about layout would.

Four things about the arrangement are easy to break.

- **Everything that changes the table goes through the queue.** Flows, prose,
  the notes the page writes itself and the clear, so that the order they
  arrived in is the order they appear in. A queue for some of them and a direct
  append for the rest behaves perfectly well on a quiet link and reorders the
  moment two land in one frame. `test_web_server` greps the page for
  `rows.appendChild(` outside `paint`, blunt in the way the `innerHTML` check
  is blunt and for the same reason: an append put back somewhere else fails
  nothing until the link is busy. The one exception is the other end of the
  table: rows a scroll back in time fetches go on above everything, in
  `prependHistory`, and reorder none of the appends the queue keeps in
  order. That is grepped for too, as the only `rows.insertBefore(`. See
  "Scrolling back in time".
- **A clear takes the queue with it.** Rows already waiting were on their way
  to a table the reader has just emptied, so `clearTable` drops the fragment
  and starts another. A clear followed by flows inside one frame has to leave
  the flows and nothing else.
- **The gap row goes on inside `paint` rather than through the queue.** It is
  about a trim that has just happened, and a queued note waits for a frame that
  only arrives if something else does, which on a link that has just gone quiet
  can be minutes.
- **The page and the queue behind it are one history and are bounded as one.**
  Animation frames do not run in a tab that is hidden or merely starved, and
  such a tab goes on taking events until `park` closes the stream, so rows
  waiting to be shown cost what rows on the page cost and are trimmed too.
  `keep` counts the two together and takes the oldest first wherever the oldest
  is, which is the page before the queue. Bounding them separately looks
  reasonable and is not: it drops the newest thousand rows while older ones sit
  on the page untouched, and leaves the gap in the middle of the history rather
  than at the top of it, where the note that follows says it is. `untold`
  carries the fact to that note whichever of the two the rows went from, and
  the count restarts in `clearTable` rather than in `wipe`, a frame later, so
  that a trim between the two is still reported rather than forgotten with
  everything the clear threw away. Which end goes depends on what the reader
  is doing: with Follow off the oldest rows are the ones being read, and the
  newest go instead. "Scrolling back in time" says why that is safe.

There is no browser in the suite, so none of this can be pinned by a test that
runs it. The manual check is to pause with `space`, let a few thousand flows be
held, let go, and watch the tab stay responsive.

## A hidden tab gives up its stream

`web.html` closes its `EventSource` when the tab goes to the background and
opens a new one when it comes back. This is the fix for a real crash and not a
nicety, so it should not be quietly dropped.

A hidden tab is throttled and, after a few minutes, may be frozen. No script of
ours runs then, but the browser keeps reading the socket and buffering the
response body, and on a busy link that grows until the tab is killed for
memory. Everything the page could do about it from the inside is too late: by
the time a handler runs, the memory has been spent. Not having the connection
open is the only thing that works, and it works whether the tab was throttled
or frozen outright.

Three separate things ask for it, and none of them covers the others. Keep all
three. The visibility flag with its fifteen second grace is the ordinary case,
and it misses a window that is starved without ever being marked hidden, which
is what minimising one reliably does. The `freeze` event is the load-bearing
one, because the buffer is what puts the tab under memory pressure in the first
place: the browser freezes the tab for it, a frozen tab runs no timers, and the
grace timer that would have closed the connection therefore never fires. The
clock watcher covers the rest, parking when a one second interval comes back
ten seconds late, on the grounds that a page being run that seldom is not
draining anything whatever the flags say. It cannot cover the freeze itself,
since it is a timer too.

Four things about that arrangement are easy to get wrong.

- **`park` cancels the grace timer, and has to.** With one caller it did not
  matter. With three, a pending timeout left to run fires after the tab is back
  and the stream is live again, and parks a tab somebody is looking at.
- **`stream === null` is not the same question as parked.** A refused
  connection, and one waiting out a collector that is restarting, both leave
  it null, and the clock watcher must not reopen either of those. That is what `parked` is for,
  and why it is cleared in `connect` rather than at each call site.
- **Every cause has to note the Follow box, and one return has to restore it.**
  The visibility path notes it on the way out, before the grace. The other two
  have no way out to note it on, so `park` takes it when nothing has, and
  `takeBack` puts it back. Restoring only in the visibility handler leaves the
  starved-window case, which is the one all this was written for, coming back
  to a page that has quietly stopped following.
- **A dead `EventSource` must not stay assigned.** Both refusals that stop
  trying, the full cap and a token from before a restart, tell the reader what
  to do instead, so `stopTrying` closes the stream, nulls it and sets
  `gaveUp`. Left assigned, a refused connection reads as a live one, and the
  clock watcher parks it, takes the refusal off the indicator and reconnects
  into the same full cap to be refused again. See "Resuming a session" for
  the refusal that is waited out instead.

The count shown on return comes from `flows_shown` in the status payload,
counted in the receive loop where `should_show` passes. It has to be counted
there rather than in `feed.py`, because the feed stops publishing when nobody
is subscribed, which is exactly the stretch the count is about. It is flows
shown and not `snap["flows"]`, which counts every flow decoded: under
`--external-only` those differ by a lot, and the number is meant to say what
was missed rather than what happened.

The same fact about publishing decides where the page reads it. `feed.hello`
splices in the last status published, and nothing was published during the
gap, so a greeting hands a returning tab the figure it noted on its way out:
subtracting the two is zero every time, and the report says nothing at all.
The page therefore waits for a `status` frame, which follows within a repaint
interval. `test_web_keys` pins the greeting as the stale one, deliberately, so
that reading it there fails rather than going quiet.

## Text off the wire is text

Hostnames come from reverse DNS, mDNS and NetBIOS, every one of which is a
string a machine on this network chose. They reach the page inside flow cells
and inside captured prose, and the search page inside the cells of stored
rows. Both pages therefore build every character through `textContent`, and
the ANSI converter they share from `web-shared.js` creates spans and fills
them rather than assembling markup. `test_web_server` greps each page as it
is served for `innerHTML =` and its relatives, which is a blunt check that has
the merit of failing the moment somebody reaches for the easy thing.

## The terminal is shared state

`sticky.py` pins the column header to the top row and `statusbar.py` holds the
bottom two, and both want DECSTBM margins. DECSTBM is one pair of margins, not
two settings, so exactly one of them writes the region and the other asks.
`scroll_region()` is the only place that arithmetic lives. Changing either
feature means reading both, and their suites.

**Which of the two is the writer can change on a keypress now, and that is the
whole of the k key.** Before it, the header claimed the margins at startup and
kept them until the run ended or a window shrank too far to hold both. The key
moves it in either direction mid-run, so the handover had to become something
either side can perform rather than something the resize path did once.

- **Standing down is `unpin`, not `stop`.** `stop` resets the margins outright
  and parks the cursor below them, which is what the summary and the shell
  prompt after it want and is wrong while flows are still arriving. `unpin`
  takes `handing_over`: with the bar up it writes no region at all and the bar
  takes it with `claim`, because one pair of margins has one writer and this
  is the moment which one it is changes. With no bar it resets the region
  itself, exactly as `StatusBar.stop` does when the header is not there to
  take over. Reset the margins while the bar is up and the flows scroll over
  the bar, which the bar repaints twice a second, so it reads as flicker
  rather than as a bug.
- **Pinning again is `resume`, not `start`.** `start` clears the screen, which
  is right at startup and throws away an hour of flows on a keypress. `resume`
  scrolls one row for the header and clears nothing, which is the bargain
  `StatusBar.resume` already struck for its two rows. What the foot has
  reserved is passed in rather than worked out, so `STATUS_ROWS` stays a
  number `statusbar.py` alone knows: that is what `StatusBar.reserved` is for.
- **It is the one setting a browser may not press.** A browser's table has a
  head of its own that is always there, so pressing this would move something
  no browser can see, which is the QR key's problem with a button attached.
  It is in `WEB_EXCLUDED`, and `Controls.web_toggles` exists because of it:
  `toggles` answers what the run is doing, which is the same answer whoever
  asks, and what is published has to be only what a browser can press, since
  the page looks each one up against a button it was given. `test_web_keys`
  holds that direction and `test_key_help` holds the other.
- **The drawing and the setting come apart, as they do for `b`.** Redirected
  or with the records on stdout there is no window to hold a region in, and
  the setting still moves, because a reader has said what they want and a
  settings file can hold it. That was got wrong first time round and found by
  driving the key through the real receive loop rather than by a test: the key
  took the pinning path anyway and answered "no room for the column header in
  a window this size", when the size was never the problem.

Nothing in the suite draws on a terminal, so what a terminal does with the
handover is a manual check, as the QR code and the flags are. Press `k` a few
times on a run with the bar up and again with `--hide-status`, and watch that
the flows keep the rows they should and that nothing is drawn over.

## Constraints that bite

- **Python 3.11 is the floor**, and 3.9 was it until 0.16.0, when netflume's
  own floor moved to 3.11 and the pin here had to follow or stay on a decoder
  that was no longer being released. What still bites is PEP 701, which is
  3.12 rather than 3.11: no newline inside an f-string expression. `X | None`
  and builtin generics are allowed by every interpreter this now runs on, and
  the package is still written in the older spelling throughout, with ruff's
  pyupgrade rules still off. Match the file around you rather than mixing the
  two: rewriting the annotations is a change worth making on its own. CI runs
  3.11 through 3.15, on ubuntu and windows both, and it is easy to break this
  on a newer interpreter without noticing.
- **ruff line length is 88.** CI fails on 89.
- **Every `zip()` says `strict=`.** B905 is in the `B` rules and asks for
  it from 3.10 up, so the 3.11 floor turned it on across the package. It is
  a question worth answering rather than a formality: the sequences here are
  almost all built from one source and a silent truncation is the
  `COLUMNS`-against-`row_cells` kind of drift that fails nothing, so those
  take `strict=True`. `strict=False` is for the few that are deliberately
  ragged, a sliding pair over a list and its own tail, or a comparison in a
  failure branch whose job is to report a difference rather than raise on
  one. Pick per site; do not copy whichever the line above happens to use.
- **Flow rows go to stdout; everything else goes to stderr**: the banner, the
  `?` listing, the host list, the summary, and every warning. That is what
  keeps `--json` and shell redirection usable. There is now a third
  destination, the feed, and it takes a copy of both rather than replacing
  either. `cli.tee` is how prose reaches it, and it works by pointing the
  existing `out=` parameter at a buffer, which is why none of those functions
  had to change.
- **Colour is decided per reader, and painted once.** There are two consumers
  and they need not agree: `--colour` is the terminal's switch and `NO_COLOR`
  is scoped to it, `--web-colour` is the browser's and defaults to on, because
  a browser is colour-capable whatever stdout is. `colour_choice` in `cli.py`
  answers both. When they agree the codes are blanked at the source with
  `C.disable()`, exactly as before; when they differ the codes are painted and
  taken out at the boundary by `PlainStream`, wrapped around stdout and stderr
  in `main()`. That wrapping must come after the `reconfigure` loop, which
  wants the real streams, and after the `isatty` that decides the question.
  **The stripper takes SGR and nothing else.** `sticky.py` and `statusbar.py`
  write scroll margins, cursor moves and erases to the same stream, and a
  general ANSI strip would leave the display drawing over itself while looking
  right in a file. There is a second boundary of the same shape now, the one
  that spells a country flag out as two letters, so `FilterStream` is the
  plumbing under both and `colour_on` asks the stream rather than testing it
  with `isinstance`: two wrappers can sit around one terminal in either order,
  and the outermost is not the one with the answer. `tee` renders twice when
  the two disagree, which is the one concession: the host list marks a
  superseded name with a star when there is no colour to dim it with, so a
  reader without colour is shown different words and not the same words
  undressed. `colour_on(stream)` is what that site asks, never `C.enabled()`.
  One switch for both is what this replaced, and the case it got wrong was the
  one the image exists for: a detached container has no terminal, so the
  browser view came out white.
- **Every `Resolver(...)` passes an explicit `mode`.** lanname 0.2.0 changed a
  bare `Resolver()` from looking nothing up to querying reverse DNS, with
  nothing raised and nothing warned. Explicit modes are why that release was a
  non-event here. Keep it true.
- **`--resolve-timeout` is one budget for both probes, not one each.** lanname
  0.4.0 gave the mDNS and NetBIOS pair a single deadline, mDNS taking at most
  half and NetBIOS the rest. The help text and the README table both said
  "per-probe", which was true under the 0.2.0 pin and stopped being true the
  moment it moved, so the bump to 0.5.0 had to carry both. They are two copies
  of one fact and they move together, and so does the default if it ever
  changes.
- **`WatchedTemplates` rests on `put` returning True, and that is the only
  thing it rests on.** The store's return value is where the fact lives, and
  `--templates` stands a subclass in the decoder's way to hear about it rather
  than parsing the datagram again. `test_templates` pins the store's side of
  the deal separately from the block it feeds, so an upstream change shows up
  as the store failing rather than as a run that quietly says nothing.

  **It has its own flag because the two things rode on one for a release and
  should not have.** `--verbose` printed the templates as well as the field
  lines until 0.13.1, and the volumes are nothing alike: a template is a burst
  at startup and a line every few minutes, where the field lines are one under
  every flow for as long as the run lasts. The reader the feature was written
  for, the one looking at a field that arrived as a bare `ie150`, had to
  drown the flows to see the block explaining them. Implication would have
  been the cheaper split and is the wrong one: with `--verbose` turning
  templates on as well, the `t` key pressed on a `--verbose` run moves its own
  setting and changes nothing on screen. That is a key which appears to work
  and visibly does not, which is the reason `q` is kept off the browser.

  **The better home now exists and this has not moved onto it yet.** netflume
  0.3.0 raises a `TemplateLearned` for a template that is new or changed, with
  the layout it replaced, and 0.4.0 added the kind it replaced beside it. That
  is the event this note used to wish for. What holds the move up is the half
  the event deliberately does not cover: it fires for new and changed only, on
  the same reasoning that a `SamplingChange` fires only on a change, and this
  program prints a line for a resend as well, because how often a template
  comes round is visible nowhere else. So moving means the event for new and
  changed and something thinner kept for the resends, which is a rewrite of
  this block rather than a swap, and it has not been done.

  One thing did move on its own, though, and it is why the floor was 0.4.0
  rather than 0.1.0, and why it can never go back under it whatever else
  raises it. Data and options templates are allocated from one pool of IDs,
  so an exporter may reuse an ID for the other kind without touching a field
  specification. netflume before 0.4.0 compared layouts alone, took the new
  kind and returned False, so this block called a redefinition a resend and
  said "unchanged" while every record for that ID had moved from `flows` to
  `options`. Nothing here could have known: the fact never reached it.

  Every `put` is recorded and not only the ones that return True, because a
  template resent unchanged is worth a line too: how often one comes round is
  visible nowhere else in this program. The two are one list carrying a flag
  rather than two lists, so that a set holding one of each is reported in the
  order the exporter wrote it, and `report_templates` is the one place that
  decides which of the two lengths a template gets. Both are prose, so both go
  to stderr and both are teed to the browser, under a prose kind of their own:
  `template` is not `notice`, because a notice is something gone wrong.
- **Dependency direction runs one way**, from `cli` down towards `colour` and
  `values`. There are no import cycles and there should not be.

## The installer

`scripts/install.sh` covers both deployments, systemd and Docker, and asks
which. Six things in it are deliberate:

- **The web token lives in `/etc/nettail/nettail.env` and is never
  regenerated.** Re-running the installer to pick up a new version must not
  invalidate a URL somebody has bookmarked. It reaches the program through the
  environment and never through the command line, so that it stays out of
  `ps`: systemd puts it there with `EnvironmentFile`, compose with `env_file`,
  and `cli.main` reads `WEB_TOKEN_ENV` when `--web-token` was not given.

  That is now true and was not before 0.6.0. Both generated files used to
  fetch the value back onto the command line as `${NETTAIL_WEB_TOKEN}`, which
  went wrong differently in each. Under systemd it expands into the argv, so
  the token appeared in `ps` for every user on the machine, which is the one
  thing keeping it in a 0640 file was meant to prevent. Under compose it does
  not expand at all: `${...}` there is interpolated on the host, from the
  host's environment or a file named `.env` beside the compose file, and never
  from `env_file`, which is a different mechanism that runs later and inside
  the container. Nothing exported the variable, so it became the empty string
  and the container was started with `--web-token ""`, which nettail refuses.
  **The Docker install could not start at all**, from 0.2.1 until it was
  found. Nothing had ever run it.
- **`--web-bind` is left at its loopback default in both paths.** Putting the
  view on the network is a decision to make by editing the unit or the compose
  file, not one an installer makes quietly on somebody's behalf.
- **`useradd --user-group`, explicitly.** The unit says `Group=nettail`, and
  whether a bare `useradd` creates a matching group depends on `USERGROUPS_ENAB`
  and so on the distribution.
- **The paths it installs into come from the environment**, defaulting to
  exactly what they always were. That is what lets `test_installer` run the
  whole script into a temporary directory and read back what it wrote, rather
  than testing an intermediate. An install that sets none of them is byte for
  byte the install it always was.
- **The unit gives the flow store a state directory.** The service user has no
  home, and a store that cannot be opened stops the run. See "The flow store
  is on by default" above.
- **Both paths pass `--resume`.** A service is restarted for upgrades and
  reboots, and the session is kept in the store the line above gives it. The
  token it needs to be worth anything to a browser left open is already in the
  env file, which is the first bullet. `test_installer` holds both command
  lines to it. See "Resuming a session" above.

It is safe to run twice, and that is worth keeping: an existing user, virtual
environment and token are all reused rather than replaced.

### What tests it, and what does not

`test_installer` runs the real script with fakes for `useradd`, `systemctl`,
`docker`, `chown`, `id` and `python3`, each logging its argv, and then reads
the unit and the compose file back. The check that matters is that the command
line each of them carries is one `build_parser` accepts, because the two bugs
above were both a command line the program refused.

That is why the parser is a function rather than something `main` builds
inline. Asking `nettail --help` instead does not work: argparse reports an
unrecognised argument only after parsing finishes and `--help` exits before
that, so `nettail --nonsense --help` succeeds while an invalid choice does not.

Faking rather than really installing is the sharper check as well as the
cheaper one. Asserting `--user-group` in useradd's argv tests the decision two
bullets up; running the real `useradd` would test whichever `USERGROUPS_ENAB`
the machine happened to have, which is the variable that flag exists to
escape. Starting the service, a real `useradd` and a container run are all out
of scope for the same reason: they test the runner's distribution rather than
this file.

The permission checks, the file mode and the ownership, are the only ones in
the whole suite that gate on `os.name`. They mean nothing under Git Bash on
Windows. Everything else runs wherever bash does, and the suite says so rather
than skipping quietly.

## The container image

The image is built for `--web`. The console display wants a real terminal and a
detached container has none, so the browser view is the only mode that works
properly there. That is why `CMD` is `--web --web-bind 0.0.0.0` and not a bare
collector, and `--resume` is on it because a container is restarted for
reasons that have nothing to do with the network it watches. CI restarts the
default command's container and greps for the line that says it resumed.

Four things about it are easy to get wrong later:

- **`--web-bind 0.0.0.0` is not a lowered guard.** Loopback inside a container
  belongs to the container's namespace, so the program's own default would
  answer nothing through a published port. The guarantee moves to the publish,
  where `-p 127.0.0.1:2056:2056` is exactly as private as the default was.
- **`in_container()` in `web.py` may only choose prose.** It guesses, from
  markers no runtime promises, and a guess is acceptable precisely because a
  wrong answer changes a sentence rather than an address. If it ever decides
  what gets bound, that trade stops holding.
- **Host networking is not a nicety.** Behind the bridge, the address a
  datagram came from is rewritten to the gateway, so every exporter shows up as
  `172.17.0.1` and the EXPORTER column stops distinguishing anything. That is
  measured, not feared. `docker-compose.yml` uses `network_mode: host` for it,
  and the README says why.
- **`/var/lib/nettail` and `XDG_DATA_HOME` are what let it start.** The user
  has no home, the flow store is on by default, and a store that cannot be
  opened stops the run. See "The flow store is on by default" above.

Everything the image installs is pinned by version and by hash in
`requirements.lock`, with `requirements-build.lock` doing the same for the one
package needed to build the wheel. `scripts/lock_hashes.py` refreshes both from
the index's own digests; `--check` fails if either has drifted.

CI builds the image for amd64 and starts it, for the reason the rest of the
suite exists: a thing exercised only at tag time rots silently, and the first
anybody hears of it is a failed release. It also asserts that a container start
prints the container line and not the host warning.

The two registries are separate jobs. GHCR authenticates with the workflow's
own token, so it cannot fail for want of a secret; Docker Hub needs a stored
one, and in a job of its own a rotated token or an outage there costs Docker
Hub and nothing else. The GitHub release waits for GHCR, so a release page
cannot announce an image that was never pushed.

The publishing itself lives in `mjaksn/workflows` and is called from here, pinned
by commit like any other third-party step. It was the same hundred and forty lines
in three repositories before that, and they had begun to drift. Two calls rather
than one, and that is load-bearing: a called workflow succeeds only when every job
in it succeeds, so a single call covering both registries would put Docker Hub back
in front of the release page. The Dockerfile stays here, with the thing it packages.

Because the shared file is now one point of failure for three releases, and a
release is the hardest thing here to rehearse, CI calls the GHCR half with
`push: false` on one platform. That is what the `rehearsal` job is, and it is why
the publishing path is exercised on a pull request rather than first at tag time.

## Prose

Comments and docstrings here carry the reasoning, not a restatement of the
code, and they are written as prose. Match the surrounding voice, and note
that it is deliberately free of em dashes and of double hyphens used as
punctuation. When a rewritten line changes a paragraph's shape, rewrap the
paragraph to the width the file already uses.
