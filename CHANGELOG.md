# Changelog

Notable changes to nettail. Versions follow [semantic
versioning](https://semver.org/spec/v2.0.0.html): while the major version is 0
the interface may still change, and any such change is called out here under
**Changed** rather than assumed to be obvious from the version number.

What is versioned is the command: its options, its keys, and the shape of what
it prints. The `nettail` package is importable and its modules are documented,
but it is a program rather than a library, and the names inside it may move
without that being a breaking change. `--json` output is the part meant to be
parsed, and it is treated as public.

## [0.23.1] - 2026-12-19

### Fixed

- **A stored flow that would not read stopped the collector** when a browser
  was replayed or scrolled back to it, which a tab coming back from the
  background is enough to do. A row that will not decode, holds bytes that
  are not UTF-8, carries `NaN` or `Infinity`, or will not draw is now passed
  over, the rows around it are still sent, and the terminal names the first
  such row once a run.
- **The line the `v` key writes under a stored row printed the collector's
  bookkeeping**: the exporter, the times, the version, the store's ingest id,
  the names and the countries. A replayed, scrolled back or searched row now
  shows the same fields as the live row did.

## [0.23.0] - 2026-12-18

### Added

- **A search page for the stored flows.** With a flow store, a **Search**
  link in the browser view's top bar opens a second page that searches the
  stored flows by source address, destination address, port and timeframe.
  Source and destination each match their own side of a flow, and a port
  matches either end. The timeframe is read in the collector's time zone and
  matched on arrival, and a minute typed into To includes the whole of that
  minute. Answers come 500 rows at a time, newest or oldest first, with a
  line for each day, and a search that runs for five seconds stops, says how
  far it got and can be carried on. Rows show the names stored with the flow
  rather than today's. The page works under `--web-readonly`, does not count
  toward the four browsers, and with `--flow-store off` there is no link and
  the page says the collector keeps no flow history.

### Fixed

- **A NetFlow v5 or v9 row more than a day old showed its export time** when
  it was replayed to a returning tab or scrolled back to. A stored row now
  shows the time stored with it.
- **A flow an exporter sent with only post-NAT addresses was stored without
  an address to find it by, and without its names or countries.** The store
  now indexes the addresses the row draws, and `--json` carries `src_host`,
  `dst_host`, `src_country` and `dst_country` for such a flow as it does for
  any other. Flows stored before this release keep the old shape.

## [0.22.0] - 2026-11-16

### Added

- **`--resume` carries a session across a restart.** The statistics behind
  the status bar, the traffic summary and the details dialog, the templates
  and sampling rates exporters have sent, what the keys have set, the flow
  numbering and the last four thousand flows a browser can click on are saved
  into the flow store and picked up at the next start. A browser left open
  reconnects to the same view: its rows stay, the figures carry on, the keys
  stay lit, and a row from before the restart still opens its details. The run
  time counts only the time spent watching. The session is saved on a clean
  stop and every `--resume-every` seconds while running, 60 by default, and a
  save that took long puts the next one further off, since it pauses the
  collector for as long as it takes. Templates and sampling rates are put back
  only after less than half an hour down, because an exporter rebooted in the
  meantime may reuse a template ID for another layout, and only when the
  clock is not behind the one the session was saved by. A session that cannot
  be read is met with a line and a new session rather than a refusal to start,
  and so is one the store shows another run has stored flows past.
  Off unless asked for. A run with a store that is not asked to resume lets a
  saved session go, so leaving the flag out means starting afresh for good,
  and with `--flow-store off` the flag says it has nowhere to keep a session
  and the run goes on without one.
- **The image, the compose file and the installer resume by default.** The
  image's command is now `--web --web-bind 0.0.0.0 --resume`, and both the unit
  and the compose file the installer writes pass `--resume`.
- **A `ping` route** answers whether the collector would take a stream, so a
  page whose stream was refused can tell a collector restarting from one that
  no longer knows its token.

### Changed

- **The browser view waits for a collector that is down, however long it
  takes.** It gave up after five failed reconnects, on the grounds that a
  restart changed the token, and a tab left open then had to be reloaded. It
  now retries for as long as nothing answers, says "waiting for the collector"
  meanwhile, and stops only when the collector answers and refuses with the
  watcher cap full, as before. An address the collector no longer knows, which
  is what another token looks like, is said once in so many words and then
  tried every thirty seconds, since a reverse proxy answering for a container
  that is down looks the same. A restart is told apart from a dropped
  connection and marked with one line in the table, since flows sent while the
  collector was down never arrived anywhere.
- **The page retries a dropped stream itself, from where it is now.** The
  browser's own retry reused the address the stream was opened with, which
  carried the filter and the row the replay starts after as they were then.
  The page corrected the filter and not the row, so a stream that dropped
  could be replayed rows the page already had, or none of the ones it missed.
- **Under `--resume` the exit summary goes to the terminal only.** A browser
  that is going to see the session carry on would otherwise have a summary put
  in the middle of its table at every restart. The `s` key still gives it one.
- **A run that resumes with a token it made up says so at startup**, since a
  browser's URL does not survive the restart unless the token does.
- **The shipped compose file reads `nettail.env` beside it**, not required, so
  `NETTAIL_WEB_TOKEN` can be set without editing the file. It needs Compose
  2.24 or later for the `required: false` it uses, and an older Compose
  refuses the whole file; the comment above the block says what to change.

### Upgrading

A compose file's `command:` replaces the image's, so one written before this
release does not resume until `- --resume` is added to it, and a browser's URL
survives a restart only once `NETTAIL_WEB_TOKEN` is set, in `nettail.env` or
however the file passes it. A systemd unit picks `--resume` up when
`scripts/install.sh` is run again, and already has its token in
`/etc/nettail/nettail.env`. An older release can still open a flow store this
one has written to, so rolling the image back is safe, and a session saved
before the rollback is not picked up again after rolling forward once the
older release has stored flows past it.

## [0.21.0] - 2026-11-12

### Added

- **`--web-url` puts the browser view behind a reverse proxy.** Give it the
  address a browser opens through a proxy that terminates TLS, such as Nginx
  Proxy Manager, and the view answers to that name with no port or with the
  URL's own, takes requests from exactly that origin, https included, and
  prints that address with the token on the end. Nothing is needed on the
  proxy beyond an ordinary proxy host. Before this the page either never
  loaded through one, because the proxy's `Host` named no port, or loaded and
  took no keys, because its `Origin` said https. The name narrows a routable
  bind to the view's own address and the names given, as `--web-host` does,
  and no `X-Forwarded-` header is read. The address is stored the way a
  browser writes an origin, and one a browser would open as some other
  address is refused at startup with the reason: a path, a trailing dot, a
  numeric host in any spelling but four plain decimal parts, brackets round
  anything but an IPv6 address, or a character a browser drops from a host.
- **A request refused for its `Origin` is explained on stderr.** The browser
  is still told only `bad origin`. The first refusal of a run names the
  route, the origin that was sent and the origins that would have been taken,
  and where the view answers to any name, the `Host` the origin had to agree
  with, which is how a proxy rewriting the two to different names shows up.
  Later refusals get a line each, up to five every ten seconds, and the rest
  are counted, because the token a refusal needs is also held by a
  `--web-readonly` watcher.

### Changed

- **A specific `--web-bind` address in a container gets a warning of its
  own.** Under host networking such an address is one of the host's, with
  nothing published in front of it, so the line now says that every container
  on the host can reach the view there with only the token to stop it, rather
  than that a publish settles what is exposed. A wildcard bind keeps the quiet
  line it had.
- **The note about a request for the wrong port names `--web-url`** as the
  answer behind a reverse proxy, beside `--web-port` for a tunnel or a
  publish. With `--web-url` already given it says the flag may not match the
  address the browser opened.

### Fixed

- **A view bound to an IPv6 address took no key presses from a page opened
  by that address once it compared names.** The origin it accepted for its
  own address was written without brackets, which no browser sends. It
  compared names under a `--web-host` before and does under a `--web-url`
  now, which is how this was found.

### Documentation

- **The README has a section on running behind a reverse proxy**, with what
  Nginx Proxy Manager needs and what a bind to a Docker network's gateway
  exposes, and a troubleshooting entry for key presses answered `bad origin`.
  The compose file carries a commented `--web-url` example. Prose elsewhere
  that had fallen behind the code was brought up to date: the browser view's
  routes, which the security notes counted as six when scrolling back in time
  had made seven, the `k` key, and the history route.

## [0.20.1] - 2026-09-27

### Documentation

- **The sample compose file shows how to choose the ports.** `--port` and
  `--web-port` are in its command list, commented out at their defaults of
  2055 and 2056. Under host networking those two entries are all it takes,
  since the collector binds the host's own interfaces and nothing is
  published; under bridge networking the `ports:` section has to follow them,
  with the flow port as the container side of the UDP publish and the web
  port the same number on both sides for the Host check. The compose file the
  installer writes already passed both.

## [0.20.0] - 2026-09-26

### Changed

- **`--update-country-db` leaves a DB-IP database alone when it is already
  the newest build.** It says so, naming the file and its build date, and
  exits with success rather than downloading the same file again. A file
  built in the current month is the newest without anything being asked. One
  built in an earlier month may still be the newest for the first few days of
  a month, before DB-IP puts the new build up, so there the run makes the
  same HEAD request the offer at startup makes before deciding, and a newer
  build found that way is fetched straight from the address it answered at.
  A database from any other publisher is still replaced, however new it is,
  after being named.

### Added

- **The compose file can fetch a country database at every start.** A
  `country-db` service, commented out, runs `--update-country-db` into the
  history volume and exits, and a `depends_on` on it, also commented out,
  holds the collector back until it has finished. Uncomment both together
  with `--country`. A fetch that fails still lets the collector start, with
  the database it already had or with none, and that service's logs say why.
  It is off unless uncommented because it can reach db-ip.com every time it
  runs, and nettail fetches nothing from there unless somebody asked.

### Documentation

- **Fetching a country database under Docker is written down.** Since 0.19.0
  the image points `XDG_DATA_HOME` at `/var/lib`, so
  `docker compose run --rm nettail --update-country-db` puts one on the
  history volume where the collector finds it without being told. The README
  and the compose file used to say the only way was to fetch a file by hand
  and mount it, which still works and is still described.

## [0.19.0] - 2026-09-26

### Changed

- **The flow store is on by default.** A run keeps its history of shown flows
  at the per-user default path unless it says otherwise, so the browser can
  scroll back and replay a returning tab without anybody having asked for it.
  `--flow-store off`, or `flow-store = off` in a config file, keeps no history
  at all. In a file `false` and the other switch words mean the same, and on
  the command line they are refused rather than opened as a file of that name.
  A store that cannot be opened still stops the run, whether its path was
  typed or is the default, and the message now names both ways out.

- **The image and the installer keep the history in `/var/lib/nettail`.**
  Neither service user has a home, so both set `XDG_DATA_HOME=/var/lib`. The
  image makes the directory, and both compose files, the shipped one and the
  one the installer writes, mount a named volume there so that an update does
  not throw the history away. The systemd unit gets the directory from
  `StateDirectory`.

- **netflume may be anything from 0.5.2 up to 0.7**, up from `<0.6`, and the
  image ships 0.6.0. None of its breaking changes reach this program, which
  binds its own IPv4 socket rather than using netflume's `Collector` and
  already calls `flow_duration` with one argument.

### Added

- **A port of zero picks a free one, and the run says which.** `--port 0` and
  `--web-port 0` both have the system choose, and the startup line and the
  printed URL name the port that was bound. The startup line used to repeat
  the number asked for, so a collector on port zero said it was listening on
  `:0`.

### Fixed

- **`--json` records carry `_ingest_id` while the flow store is on**, as 0.18.0
  said they did. The record was written before the store had numbered the row,
  so the field was missing from every line.

### Upgrading a systemd install

Re-running `scripts/install.sh` rewrites the unit with the two lines the store
needs, and that is the way to upgrade. A unit left from an earlier installer
with only the package upgraded underneath it has neither: its user has no home
and `ProtectSystem=strict` leaves nowhere else writable, so the default store
cannot be opened, the run stops at startup, and `Restart=always` starts it
again every five seconds. Re-run the installer, add
`Environment=XDG_DATA_HOME=/var/lib` and `StateDirectory=nettail` to the unit
yourself, or put `--flow-store off` on its `ExecStart` line.

## [0.18.0] - 2026-09-24

### Added

- **`--flow-store` keeps a durable history of shown flows in a local SQLite
  file.** Given on its own, or as `true` in a config file, it writes to a
  per-user default path (under `%LOCALAPPDATA%` or `%APPDATA%` on Windows,
  `~/Library/Application Support/nettail` on macOS, `$XDG_DATA_HOME/nettail`
  or `~/.local/share/nettail` elsewhere); given a path, it writes there
  instead. `--flow-retention-days` bounds how long a row is kept, 14 by
  default; `--flow-prune-every` sets how often rows past that bound are
  dropped, every 12 hours by default; `--flow-commit-every` sets how often
  buffered writes reach the file rather than sitting in the process holding
  it, every second by default. The file is created readable only by the
  current user, opened in WAL mode so a reader elsewhere is never blocked by
  the writer, and named on the startup line together with the retention and
  the two cadences it was given.

- **A browser tab returning from the background is replayed the flows it
  missed, when `--flow-store` is on.** Reconnecting now asks for everything
  after the newest row the tab already holds, and the collector answers with
  whatever the store still has plus whatever it has accepted since, on a new
  `restore` event, capped at four thousand flows. The note that used to say a
  gap of flows "arrived while this tab was in the background... they were not
  kept for the page" is no longer shown once there is a store to answer from,
  since the rows it used to report as gone are sent instead.

- **Scrolling to the top of the browser's table fetches older flows from the
  store, when `--flow-store` is on.** They are put on above the oldest row the
  page holds, five hundred at a time and with the view held still, until a
  line marks the start of what is stored. A filter in force applies to what is
  fetched, matched by the collector exactly as it matches new flows. A wheel
  turned up at the top asks as well, for a table shorter than the window, and
  so does unticking Follow. While the reader is up in the history the page
  drops the newest rows rather than the ones being read, and on the way back
  to the tail the collector replays what arrived meanwhile, under the same cap
  of four thousand. It works under `--web-readonly`, as the filter does. A row
  fetched this way opens the details dialog with the statistics for its two
  ends and for the pair, since the collector keeps a flow's full record only
  for the last few thousand it sent live.

### Changed

- **The record `--json` writes gains `_ingest_id` while `--flow-store` is
  on.** It is the row's number in the durable history, present only when a
  store is running and appended after everything else the record already
  carried, so a reader keyed on the fields that were there before sees no
  difference.

## [0.17.0] - 2026-09-13

### Added

- **A filter box in the browser, beside the Keys button.** Type a term and
  press Enter, and a flow arriving after that is shown only when the term is
  exactly one of its addresses, one of its ports, the service name either port
  has, or the hostname either address answered to. Case does not matter; the
  rest of the term does, so `44` does not match port 443.

  It is forward only. Rows already on the page stay as they are, and applying
  or clearing a filter writes a line into the table, so the point where the
  view started being narrowed is there to see. Emptying the box shows every
  new flow again at once.

  It belongs to the tab. Two tabs on one run filter independently, the
  terminal is unaffected, it works under `--web-readonly`, and it survives the
  tab going to the background and back, and the connection dropping and
  coming back, including a term changed while it was down. The collector does
  the matching, so a filtered tab is never sent the flows it would have thrown
  away; `--json` output is unchanged.

### Changed

- **The collector keeps the last four thousand flows each browser was sent
  for the details dialog, rather than the last four thousand it published.**
  Under a narrow filter the old bound let the flows the filter hid push out
  the records of rows still near the bottom of the page, and clicking one said
  the flow had gone. A flow no browser was sent is no longer kept at all. A
  tab back from the background is a new watcher, and its older rows are kept
  for as long as they are among the last four thousand flows sent to anybody,
  which is as far as the old bound ever reached.

## [0.16.0] - 2026-09-10

### Added

- **The `k` key pins the column header to the top row, or lets it scroll
  away.** `--sticky-header` could only be decided before the run started, so
  changing your mind meant restarting the collector. It is the same setting
  the flag holds, moved the way the `b` key moves the status bar.

  Letting the header go leaves the flows exactly where they are, and pinning
  it again scrolls a single row rather than clearing the screen, so an hour of
  history is not the price of pressing a key. The two features share one pair
  of scroll margins and only one of them may write it, so standing down hands
  the margins to the status bar when there is one and resets them when there
  is not.

  A window too short to hold a header says so and changes nothing, as the `b`
  key does. A run with the records on stdout, or with output redirected, moves
  the setting and draws nothing, for the reason the `b` key does that too: the
  reader has said what they want even where there is nothing to show them.

  It is the one key a browser cannot press. A browser's table has a head of
  its own that is always there, so the key would move something no browser can
  see, which is why the QR key is kept back as well.

### Changed

- **Python 3.11 is the floor**, up from 3.9, and the test matrix becomes 3.11
  through 3.14 on both Ubuntu and Windows with nothing excluded, the one cell
  that used to be missing having been 3.9 on Windows. Nobody on 3.9 or 3.10
  loses what they already have: `requires-python` is what makes pip on those
  versions resolve to 0.15.0, the last release that supports them, rather
  than fail.

  The decision was not this program's alone to make. netflume 0.5.0 moved its
  own floor to 3.11, and the pin here carried a `<0.5` ceiling that said as
  much out loud: it was holding the decoder back to keep this program on an
  interpreter it had no other reason to be on. Either the ceiling moved or the
  decoder stopped being one releases could be taken from. 3.9 reached end of
  life in October 2025 and 3.10 reaches it in October 2026.

  It is a change of what runs this and not of how it is written. Every
  annotation is still spelled the way 3.9 wanted, ruff's pyupgrade rules are
  still off, and no option, key, column, record field or line of output moved.

- **netflume is now pinned to `>=0.5.2,<0.6`**, up from `>=0.4.0,<0.5`, and
  two things inside that series reach this program directly.

  `flow_duration` takes one argument as of 0.5.2, the second having been
  accepted and ignored, so the three call sites here drop it. What they get
  back is unchanged.

  And 0.5.1 named six more information elements: the observation domain's ID
  and its name, the exporter's start time, the flows it has observed, the TCP
  options and the ethertype. All six are sent by `ipt_NETFLOW`, which is what
  a UDM Pro exports through, so they were reaching the details dialog under
  keys of the decoder's own making, `ie149` and friends. IE 300 was the one
  that was actually unreadable: it is a string, and an unrecognised field over
  eight bytes falls back to hex, so an exporter naming itself arrived as a
  blob of digits. The dialog spells all six out now, which is what
  `test_detail` holds it to in both directions.

### Fixed

- **The `b` key moves the status bar setting on a run with the output
  redirected**, which is what 0.13.0 said it would do and what the browser's
  footer has been waiting for since. The key was answered by the check for
  room instead, so a reader watching in a browser was told there was no room
  for the status bar in a window this size, when the window was never the
  trouble: the run had no terminal at all. The setting stayed where it was
  while they were told it, and their footer stayed with it.

  Every run builds a bar whether or not there is a terminal under it, so
  asking whether there was one to draw on was the question that went missing.
  It is asked now, and the words about room are left for a window that really
  is too short to hold a bar.

## [0.15.0] - 2026-09-09

### Added

- **`--json` takes a destination.** `--json flows.jsonl` appends one object
  per flow to that file and leaves everything else exactly as it was: the
  table is drawn, the keys are live, the status bar is up and the browser
  view behaves as it does on a run with no flag at all. The flag on its own
  still means stdout and still means all of what that implied, and `--json -`
  says so out loud.

  What it replaces is a shell redirect, which could only ever have the
  records or the display and not both, since they went to one stream. A
  collector under systemd can now keep a machine readable stream on disk
  while a person watches the same flows in a browser, which took two runs
  before.

  The file is appended to rather than truncated, because the arrangement this
  is written for is a service that gets restarted and a restart that threw
  away the morning's records would be a poor price for starting empty. It is
  line buffered, so `tail -f` shows a flow when the flow arrives. The space
  key does not hold it back, for the reason it never held stdout back: a sink
  something else is parsing is not a thing that can be paused.

### Changed

- **A settings file can no longer say `json = true`.** The option takes a
  value now, so the words a file spells a switch with would have been read as
  a request for a file of that name. That is the quietest way there is to
  lose somebody's records, so those words are refused instead, in a complaint
  naming the file, the key and the two spellings that work: `-` for stdout,
  or a path. A file that already says `json = true` is a line to change
  rather than a file to rewrite.

## [0.14.0] - 2026-09-09

### Changed

- **`--resolve-timeout` is now one budget for the mDNS and NetBIOS probes
  together rather than one each.** lanname 0.4.0 gave the pair a single
  deadline: mDNS takes at most half of it and NetBIOS whatever is left, which
  is the other half when mDNS spends its own and more when the multicast send
  fails outright. At the unchanged default of `1.0` an address that answers
  nothing costs a worker a second rather than two, and a device that was going
  to answer answers in tens of milliseconds either way. The default is left
  where it is, as lanname left its own; a run that wants a full second
  reaching each probe should ask for `--resolve-timeout 2.0`. The help text
  and the README both said "per-probe", which was true under the old pin and
  is not now, so both were corrected with it.

- **lanname is now pinned to `>=0.5.0,<0.6`**, up from `>=0.2.0,<0.3`. Three
  releases are crossed and most of what they carry needed nothing here.

  Both link-local probes now take only the reply to the query they sent. An
  mDNS lookup ignored the source of a datagram and the transaction id in it,
  so any host that guessed the ephemeral port could name somebody else's
  device, and a NetBIOS lookup read one datagram from anywhere and cached the
  miss when a stray ended it.

  Names off the link are bounded and checked before they reach a row. A reply
  that looped its compression pointers could assemble a 65,000 character name
  out of four kilobytes, and every column here measures its contents with
  `len`, so that name was a display this program could not draw.

  `--resolve all` on a host with no route to `224.0.0.251` quietly behaved as
  `--resolve dns` does. A failed multicast send raised out of the mDNS lookup
  and carried past NetBIOS, which was never reached. The worker caught it and
  went on, and reverse DNS and `--hosts` named what they always had, so what
  was lost was both probes rather than the names.

  The `h` key cycling round to `off` now stops the work already queued.
  Up to 4,096 addresses waiting in the queue used to go on getting a reverse
  DNS query after the mode said not to.

  Fewer addresses count as private to lanname, which decides what it will
  look up. The documentation and benchmarking ranges (192.0.2.0/24,
  198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32, 198.18.0.0/15) are public
  to it now, while the internal and external split shown here comes from
  netflume and still calls them private. An address in one of those ranges
  is counted internal in the summary as before and is no longer looked up
  without `--resolve-public`.

  lanname 0.5.0 itself is the quiet one: it logs what a resolver does at
  DEBUG, and since nothing here configures logging and the package installs a
  `NullHandler`, those records go nowhere unless somebody attaches a handler
  of their own.

## [0.13.1] - 2026-09-04

### Added

- **`--templates` and a `t` key, which is where spelling a template out now
  lives.** It prints exactly what `--verbose` printed in 0.13.0: each template
  in full the first time an exporter sends it, a line for each resend, and the
  full block again when the fields change under an ID already in use. The `t`
  key moves the same setting mid-run, and a settings file can hold it as
  `templates = true`.

### Changed

- **`--verbose` no longer spells out templates.** It is the field lines under
  each flow and the report of a datagram that could not be decoded, and
  nothing else. The two rode on one flag for one release and should not have:
  a template is a burst at startup and a line every few minutes, where the
  field lines are one under every flow for as long as the run lasts, so the
  reader the feature was written for, the one looking at a field that arrived
  as a bare `ie150`, had to drown the flows to see the block explaining them.
  A run that wants both asks for both. Nothing about the block itself has
  changed, and the browser still receives it under its own prose kind.

### Fixed

- **A run that turned template reporting off grew a list without any bound,
  and handed the whole of it over at once when reporting came back.** The key
  that turns it off leaves the store in the decoder's way on purpose, so that
  a template arriving while nobody is reading is still worth a line later, but
  nothing emptied the store while it was off. An exporter refreshing thirty
  templates every minute left a row a minute each, for as long as the key
  stayed off, and then spelled every one of them out. The store is now emptied
  on every datagram whatever the key is doing, and what it keeps back is the
  shape rather than the drumbeat: a template that arrived new or changed while
  reporting was off is spelled out once when it returns, and the resends
  nobody was watching are dropped. Present in 0.13.0 behind the `v` key.

## [0.13.0] - 2026-09-03

### Added

- **`--verbose` now spells out each template the first time it arrives.** A v9
  or IPFIX exporter says what its records look like before it sends any, and
  every field this collector reads afterwards is read through that. Until now
  the shape was invisible: a field that came out under a bare `ie150`, or a
  count that looked wrong, left nothing to look at but the flows themselves.
  Each template is printed once, as the exporter, the observation domain, the
  template ID, how many fields it holds and how many bytes a record takes,
  with the fields under it as `name:kind/bytes`. An options template says that
  it is one, and a variable length field reads `var`, which is also why the
  record size on such a template is given as a floor rather than a figure.

  The fields are spelled out once and not once per datagram: exporters
  resend the same template every few minutes and a reader wants the shape
  rather than the drumbeat. Each resend does get a line of its own saying
  which template came round again and that it was unchanged, because how
  often one arrives is worth seeing and is visible nowhere else. A template
  that arrives changed under an ID already in use is spelled out in full
  again, since every record behind it is now read differently. v5 carries no
  templates and says nothing.

  The browser view is sent the same block, under a prose kind of its own so
  that it does not read as something gone wrong.

- **Clicking a flow in the browser opens a dialog holding everything known
  about it.** The browser showed one row per flow and nothing more, and a row
  is a line of a table: it has to fit, so most of what the collector decoded
  never appeared anywhere. The dialog has room, and it holds four things.

  The flow itself, spelled out: both ends with their hostname, service name,
  which side of the boundary they are on and their country where one is
  known; which way it crossed, in words rather than as an arrow; its start
  and end as absolute local times; its size and packet count exactly as well
  as in the short form the table uses; its TCP flags as words rather than as
  `.A....S.`; why the exporter stopped counting it; and then every remaining
  field of the record under a label, elements this build has no name for
  included. It is a superset of what `--verbose` prints under a flow.

  The datagram it arrived in, which nothing else in this program showed: the
  exporter, the version, the observation domain, the export sequence number,
  the exporter's own clock against this machine's, the datagram's size and
  how many flows were in it, the sampling rate in force, and how many exports
  the sequence number says were missed before it.

  Statistics for each of the two addresses, none of which were kept before:
  when the collector first and last saw it, its flows, bytes and packets each
  split into what it received and what it sent, how many addresses it has
  talked to, what share of everything seen it accounts for, and three tables,
  by protocol, by service, and its busiest peers. **In and out there are read
  from the address**, so a public server's panel says it sent what it served,
  where the traffic summary's external table asks a different question about
  the same bytes and calls them inbound.

  And statistics for the pair, which is the conversation between the two ends
  whichever of them opened it, with protocol and service tables of its own.

  The figures move on their own every five seconds and a Refresh button asks
  for them at once. `--web-detail-refresh SECONDS` sets the interval, and `0`
  holds them still until Refresh is pressed. It works under `--web-readonly`,
  since asking what a flow was changes nothing. The terminal gets no
  equivalent: there is nowhere on a console to put one.

  Every value in the dialog is worked out, written out and coloured by the
  collector, on the thread that owns the figures, and the page lays out what
  it is handed without naming a field, a flag or a protocol of its own. That
  is the same rule the table head and the buttons already follow. The colour
  is the one the flow rows and the traffic summary use, so the dialog reads
  as part of the same program: an address takes the colour of the side of the
  boundary it is on, a hostname is green, a protocol is the colour of the
  PROTO column, a service is split at its slash as the summary splits one,
  and a figure is picked out against the units and short forms beside it.
  `--web-colour off` leaves it plain, along with everything else.

- **The down arrow toggles Follow in the browser view**, from anywhere on the
  page, which saves reaching for the box every time something worth reading
  goes past. It is the one key the page answers by itself: following the tail
  is a fact about one tab rather than about the run, so nothing about the
  press reaches the collector and two windows watching one run scroll
  independently. It goes on working under `--web-readonly`, since there is
  nothing there for a display-only collector to refuse, and it does nothing
  while a flow dialog is open, which is the reader's focus and owns their
  keystrokes. Where a browser would have answered the arrow by scrolling the
  flows a line, it no longer does; every other way of moving the view is
  untouched. The terminal has no equivalent, so the key is in neither the
  drawer nor the `?` listing, both of which are the collector's key table:
  a console cannot hold its view still without holding the flows back, and
  holding the flows back is what `space` already does.

- **A `v` key toggles `--verbose` while a run is going**, which was the one
  display switch with a flag and no key beside it. Turning it on installs the
  template store the flag installs at startup, so a run that began quiet still
  spells out each template from that point rather than staying silent about
  them until it is restarted.

### Changed

- **`--json` gains six metadata keys**, all of them about the export message
  a flow arrived in rather than about the flow. `_domain` is the observation
  domain, which on v5 is the engine ID; `_sequence` is the export sequence
  number; `_export_time` is the exporter's own clock when it sent the
  datagram; `_uptime` is milliseconds since the exporter booted, which is the
  clock `first_switched` and `last_switched` are measured against; `_received`
  is when this collector received the datagram; and `_sampling_rate` is the
  1-in-N rate in force, `1` when unsampled. None of it survived the receive
  loop before, so questions about whether anything was lost on the way, or how
  far behind an exporter's clock is, had no answer in the parseable half of
  the output. Each is written only where the header carried the fact, which is
  why `_uptime` is absent from IPFIX rather than being null, and is absent in
  the same way `src_host` is.

- The busiest-pairs lists in the traffic summary now read from the per-pair
  table behind the dialog rather than from a pair of counters of their own.
  What they print is unchanged.

- **netflume is now pinned to `>=0.4.0,<0.5`**, up from `>=0.1.0,<0.2`, and
  the ceiling is deliberate: 0.4.0 is the last release that supports Python
  3.9, which this program still supports and still gates CI on. Two things
  come with it.

  A template that changes kind under an ID already in use is reported as the
  redefinition it is. Data and options templates are allocated from one pool
  of IDs, so an exporter may reuse an ID for the other kind without touching a
  field specification, and netflume before 0.4.0 compared layouts alone and
  called that a resend. `--verbose` printed the short "unchanged" line for it
  while every record behind that ID had moved from the flows to the options,
  and nothing here could have known: the fact never left the decoder.

  `EPHEMERAL_FLOOR` is imported rather than copied. netflume had the number
  inline and exported nothing to point at, so `services.py` wrote it out and
  the suite reverse engineered netflume's own floor to hold the two together;
  netflume publishes it now, so the copy and that machinery are both gone.

  The dependency ranges are also written out a second time, in the step CI
  installs them with, and they had already drifted apart once. A check holds
  the two to each other now, and holds the lock file's exact pin inside the
  range as well.

- **The browser lays its table out from the widths the terminal already
  names.** The table was sized by what it held, under which a column is as
  wide as the widest cell in it, so the browser could not place a new row
  without measuring every row already on the page, and the cost of showing one
  flow grew with the history behind it. A long session slowing to a stop
  looked like the memory the history takes and was this. `COLUMNS` in
  `display.py` already names a width for all but one column, and the greeting
  carries that table to the page, so the page now builds a `colgroup` from it
  and fixes the layout: a column is settled before any row is read, and an
  append costs the same at ten rows as at ten thousand. The endpoint columns
  are left to share what remains, so a hostname nobody expected still has the
  width of a wide window and wraps rather than pushing the table past it.
  Nothing about what a row says changes.

### Fixed

- **Four keys did nothing, or nothing visible, in the browser view.** They had
  one cause between them and it is worth naming: what a key does was being
  decided in the view rather than by the collector, so each of them worked on
  a terminal and stopped at the edge of the page.

  The buttons in the browser's key drawer showed whether a setting was on by
  consulting a list of four written into `web.html`, so `b`, `n`, `p`, `g` and
  `h` never lit up however they were pressed, from a keyboard or from the
  drawer. Nothing failed when that list went stale, because a key missing from
  it was invisible rather than wrong. `Controls.toggles` answers it now, the
  page names no key at all, and the parity is held by a test in both
  directions.

  The `p` key put hardware addresses under a flow on the console and nothing
  in the browser, and the same was true of every field `--verbose` prints
  under a row. Both lines were built inside the terminal's own render path,
  which a browser never calls, so it was handed the cells of the row and
  nothing else. They are built once now, beside the cells, and both views are
  given them.

  The `b` key hid the terminal's status bar and left the browser's footer
  where it was, and on a run with no terminal at all it did nothing anywhere,
  because the setting only ever moved as a side effect of the bar being
  redrawn. The setting and the drawing are separate now: the key means the
  status bar in both views, and the guards that keep the bar off a redirected
  or `--json` stdout still decide only whether it draws. The footer keeps the
  country credit when it hides the figures, since the flags are still in the
  rows above and the licence asks for the attribution to travel with them.

## [0.12.0] - 2026-09-03

### Added

- **`--update-country-db` fetches a country database because you asked for
  one**, rather than because a prompt caught you at a terminal with none. It is
  the other half of the offer added in 0.11.0, and it reaches the two cases
  that offer cannot: a database that is already there and has gone old, and a
  machine with nobody sitting at it. Nothing is collected. It fetches, says
  what it did, and exits with a status a script can read.

  No question is put and no terminal is looked for. Every guard on the offer is
  about not mistaking an empty pipe for a yes, and typing the flag is the yes;
  a run from cron that types it meant it. There is no probe either, since that
  exists so nobody is put a question whose yes could not be carried out, and
  there is no question. For the same reason it is the one country option a
  settings file cannot hold: an errand written into a file would reach out to
  db-ip.com and exit on every run for ever after.

  Where it writes is the part that matters. With `--country-db` it refreshes
  that file. Without it the file goes where the next run will actually read it,
  and a database sitting higher in the search order stops the fetch and is
  named, rather than being quietly shadowed by a copy nothing would ever open.
  That is the machine whose `geoipupdate` keeps `/usr/share/GeoIP` current,
  where fetching underneath would have left a new file, an old answer and
  nothing on screen to say which was being shown. A database being replaced is
  named first, publisher and build date alike, so that swapping a GeoLite2 file
  you put there by hand for a DB-IP one is something you are told about. What
  lands is opened and read as a database before any of it reports success.

### Changed

- **A database more than a year old now says what to do about it.** The startup
  line already said the file was old enough that some of what it says has since
  moved; it now names `--update-country-db` as well, which turns a complaint
  into a way out.
- **`python -m nettail` passes the exit status on.** The installed command
  always did, since that is what setuptools wraps it in, so the two ways of
  running now report the same thing. A collector run is unaffected: it answers
  with nothing, which is still a zero.

## [0.11.0] - 2026-09-03

### Added

- **`--country` marks every public address with the country a database says it
  is in**, as a flag emoji, wherever an address is shown: the flow rows, the
  summary's tables and the top talker on the status bar. It rides after the
  port and the service name and in front of the brackets, which go on meaning a
  resolved hostname and nothing else, and under the `n` key it goes with the
  name that replaced the address. An address on this network is never marked,
  whatever a database says about the range it is in: the question is about the
  far end of a flow, and a private address has no far end to be in.

  No country data ships with this program, so no address leaves the machine to
  be asked about. What a flag says is whatever the file you point at says: a
  MaxMind format `.mmdb`, which is what both of the free country databases are
  distributed as and what `geoipupdate` already keeps current in
  `/usr/share/GeoIP` on a good many machines. `--country-db` names
  one; without it the usual places for the platform are searched, the GeoIP
  directories on Unix and `%LOCALAPPDATA%\nettail` on Windows, which has no
  convention of its own, with a per-user place after all of them on Unix.
  Finding none, the collector says where it looked and runs on unmarked. A
  City database answers the same question and is read the same way.

  Finding none at a terminal, it first asks whether to fetch one, `[y/N]` and
  defaulting to no. Only DB-IP's file can be offered, because it is the only
  one that can be fetched at all: their lite build is a plain URL under the
  Creative Commons Attribution 4.0 licence, while GeoLite2 wants an account and
  a licence key before a byte moves. The offer names the licence, the address,
  the size and the destination before asking, nothing is fetched without a yes,
  and nothing is asked at all where nobody could answer, which is every run
  under systemd, cron, a pipe or a container. What is fetched is unpacked,
  opened as a database and only then moved into place, so a fetch that fails
  leaves nothing a later run would find and refuse.

  A HEAD goes out first, and is announced on the line above itself, because it
  is the one request this makes before anybody has agreed to anything. It
  settles whether there is a file to offer and how big it is, so the size
  quoted is the server's own answer rather than a number written down here.
  A machine that cannot reach db-ip.com is not asked a question whose yes could
  not have worked: it is told why and given both publishers' download pages,
  and the collector runs on unmarked. The probe comes after the terminal check
  rather than before it, so a run as a service makes no request either.

  That licence asks for a credit and this program pays it: a run reading a
  DB-IP database names them on its startup line, and the browser view, which is
  the reader their wording asks for a link, puts one in its status bar. Decided
  from what the file says it is rather than from how it arrived, so a file
  fetched by hand is credited the same way.

  Reading the format is two hundred lines rather than a dependency, for the
  reasons the QR encoder is not one: this installs three pure Python packages
  and nothing else, the suite has no dependencies, and the image pins every
  byte by hash.
- **`--country-style` decides what this terminal is shown**, since a flag emoji
  is the country's two letters written as regional indicators and a terminal
  draws a flag only if its font has one. `auto`, the default, spells the two
  letters out wherever a flag is known not to be drawn: Windows, macOS
  Terminal, the Linux console, a terminal with no TERM to speak of, a stream
  that is not a terminal at all, and an encoding that cannot carry the
  characters. `flag` and `code` settle it without guessing. The browser is
  sent the flag whatever this says, which is arranged the way colour is:
  painted once where the row is built, and spelled back out at the terminal
  that cannot draw it. Whether a browser then draws a flag or the two boxed
  letters is its own fonts' business, Windows having no flag glyph on it at
  all, so the page names the fonts that can before the one that cannot.
- **The browser view ships the flags it draws.** A flag is two regional
  indicator letters, no monospace font has a glyph for the pair, and Windows
  has no emoji font that draws one at all, so Chrome and Edge there showed the
  country's two letters in boxes. `flags.woff2`, 78 KB of colour vector flags
  and nothing else, is served from the token's own URL and used for those
  letters alone, so a browser that already had flags goes on using its own font
  for everything else. It is fetched only by a page that has flags to draw:
  every status frame says whether the collector is marking countries, and the
  page asks on the strength of that and nothing else, so a run without
  `--country` never sends it and pressing `g` mid-run fetches it within a
  repaint interval. It is the one thing the page fetches besides itself and
  the one exception to its being a single file, and a build without it falls
  back to the machine's own emoji fonts exactly as before. The font is Twemoji
  artwork under CC BY 4.0, taken unchanged from TalkJS's
  country-flag-emoji-polyfill, and `flags-licence` ships beside it saying so.
- **The `g` key** turns the marking off and on while the collector runs, and
  says so rather than appearing to work when there is no database to mark
  with.
- **`--json` carries `src_country` and `dst_country`**, as the two letter code
  and never the flag, present whenever a database is loaded and has an answer
  for that end. Absent otherwise, which is every run that did not ask for one,
  the way `src_host` is absent when no name is known.

## 0.10.0 - 2026-09-02

Never released on its own. 0.11.0 landed before a tag was cut and
carries everything below, so there is no `v0.10.0` for this heading to
link at, and it is written plainly for that reason.

### Added

- **Anything the command line takes, a settings file takes too.** `nettail.conf`
  holds the same options under the same names without their leading dashes,
  and there is no second list of what can be set: the file is read against the
  same parser the command line is, so an option that exists is settable and one
  that does not is reported as an unknown key. A `[nettail]` section header is
  allowed and not needed, a key may be spelled with dashes or underscores, a
  switch takes true or false, and an option that may be repeated takes one
  value a line.

  **The command line wins.** What the file says becomes the default and
  anything typed overrides it, which is also why the file is read before the
  arguments are parsed rather than merged after them: by then argparse cannot
  tell a value that was typed from a default that happens to equal it, and the
  merge could only have gone the other way. The one exception is a repeatable
  option, where typing `--hosts` adds to what the file listed rather than
  replacing it, because that is what repeatable means everywhere else here.

  Two options that are alternatives are the one place that ordering does not
  settle by itself, since argparse refuses a mutually exclusive group's second
  option only when it was typed and the file's arrives as a default. A file's
  `size-scale-max` beside a typed `--size-scale-dynamic` would otherwise
  survive into a run that asked for its opposite, so the file's side is set
  aside for that run and the command line wins there as everywhere else.

  A key it does not know and a value it cannot use are reported and stepped
  over, so that line costs its own line and the rest of the file is used. A
  line the format itself cannot read is different, since an INI file is read
  whole or not at all: a line with no equals in it, or a key written twice,
  loses the file rather than the line, and the collector says so and starts on
  its defaults. Two things do stop it, both being a file that has not said what
  it meant: one named with `--config` that cannot be read, and one setting two
  options that are alternatives, which the command line refuses together and so
  does a file. `--config` with an empty name counts as the first of those and
  not as no `--config` at all, so a script written as `--config "$CONF"` with
  the variable unset stops rather than quietly taking its settings from
  whatever the working directory holds.

  An option answers to every name it has, so `colour` and `color` are one
  setting as they are one flag, and writing both is reported rather than
  quietly resolved. The file is UTF-8, a byte order mark in front of it is
  ignored, and a file saved as UTF-16, which is what PowerShell writes unless
  told otherwise, is reported as such rather than read as nonsense.
- **The first `nettail.conf` of these that exists is read**, and only that one:
  the working directory, `~/.nettail`, the home directory, then the usual place
  for a user's configuration on that platform, then the machine's. On Windows
  that is `%APPDATA%`, `%LOCALAPPDATA%` and `%PROGRAMDATA%`; on macOS
  `~/Library/Application Support` and `/usr/local/etc`; elsewhere
  `$XDG_CONFIG_HOME` or `~/.config`, and `/etc/nettail`. Nothing is merged.

  The working directory comes first so that a directory can carry its own
  settings, which is the useful case and also the one to be careful with, since
  a file there is one somebody else may have put there. **Which file was read
  is printed at startup, every time.**
- **`--names` and `--macs`**, which start a run with what the `n` and `p` keys
  turn on. Every other key that turns part of the display on had a flag beside
  it and these two did not, so they were the two settings a command line could
  not ask for and, since a file says what the command line says and nothing
  more, the two a settings file could not hold either. They take the names the
  keys already use, so `names`, `named-hosts` and `named_hosts` are one key in
  a file, as `macs` and `show-macs` are.
- **`--config FILE`** reads that file and searches for none.
- **`--save-config [FILE]`** writes what this run would have used and exits
  without collecting anything, to the file named or to
  `~/.nettail/nettail.conf`. Every option is written, in the order the help
  lists them and under its own help text: what the run set is live, and the
  rest is commented out with its default beside it, so the file is a complete
  list of what can be set and a short list of what is set. `--web-token` is
  never written into a file that did not already have one, since it is a
  secret and a settings file is not; reading one from a file works. Saving over
  the file a token came from writes it back where it was, because a bare
  `--save-config` writes the file the search would read next time and dropping
  the token there would mint a fresh one at the next restart and break every
  bookmarked URL. The file is written rather than edited, so comments in the
  file being replaced do not survive it.

## [0.8.0] - 2026-09-02

### Added

- **The Protocols and Services tables split each total by direction**, in the
  same `in/out` column the address tables carry. In is what entered this
  network and out is what left it, as everywhere else in the report. A
  protocol has no side of the edge to be read from, so its two halves are
  what crossed it and nothing more: a flow that stayed inside is in neither,
  and a busy internal service reads `0B/0B` beside a total in the megabytes.
  That is the point of the column rather than a gap in it, since traffic that
  never left the building was until now indistinguishable from traffic that
  did.

## [0.7.0] - 2026-09-02

### Added

- **A "Top internal addresses by bytes" table** follows the external one in
  the traffic summary, ranking the busiest private addresses the same way and
  splitting each total by direction the same way. Multicast destinations and
  the reserved ranges are left out of it, so an mDNS group does not sit at
  the top of a table of machines. A subnet broadcast address stays in, since
  nothing in a flow record says what prefix length the network uses.

### Changed

- **The summary's address tables line up, and widen when they need to.** The
  two halves of the `in/out` column meet at one slash down the table, the
  arrows in the pair and longest-flow tables fall in one column, and every
  hostname opens three spaces past the widest named address in its column
  rather than one space past its own. An address column is now drawn as wide
  as its rows need, and no narrower than before, up to what the terminal has
  room for, so a name is shown whole wherever it fits and trimmed with `...`
  only where the row would otherwise wrap. Without a terminal to measure, a
  row may run to 120 columns before that happens.
- **"Top external addresses by bytes" splits each total by direction** in a
  new `in/out` column beside it, and gains the header row the other tables
  already had. In is what entered this network and out is what left it, read
  the way the external traffic section reads them: a public address shows
  what came from it and what went to it, and a private one what it received
  and what it sent.

## [0.6.0] - 2026-08-31

### Fixed

- **The Docker install could not start the collector at all**, and had not
  been able to since the installer was written in 0.2.1. The compose file it
  writes passed `--web-token ${NETTAIL_WEB_TOKEN}`, and a `${...}` there is
  interpolated by Compose, on the host, from the host's own environment or a
  file named `.env` beside the compose file. It never reads `env_file`, which
  is a different mechanism that runs later and inside the container. Nothing
  exported the variable, so it resolved to the empty string, the container was
  started with `--web-token ""`, and nettail refused it and stopped. Nothing
  had ever run the installer, which is why it survived four releases.
- **The systemd install put the web token in `ps`.** Its unit passed the token
  the same way, and systemd expands a `${...}` in `ExecStart` into the process
  arguments, so the token was readable by every user on the machine. Keeping
  it in a 0640 file was meant to prevent exactly that, and the README and
  `AGENTS.md` both said it did.

### Added

- **`NETTAIL_WEB_TOKEN` is read from the environment** when `--web-token` is
  not given. This is what the two fixes above rest on: systemd already puts
  the token there with `EnvironmentFile` and Compose with `env_file`, and
  nettail could not read it, which is why both generated files were fetching
  it back onto a command line. Neither passes it now.
- **`scripts/install.sh` has a test suite.** It runs the real script with
  fakes for `useradd`, `systemctl`, `docker`, `chown`, `id` and `python3`,
  then hands the command line out of the unit and the compose file to
  nettail's own argument parser. Both bugs above were a command line the
  program refused, and so was the `--resolve passive` default corrected in
  0.5.1, so that is the shape it pins.

### Changed

- **The installer takes its paths from the environment** when they are set,
  defaulting to exactly what they always were, so the whole script can be run
  into a temporary directory. An install that sets none of them is unchanged.

### If you wrote your own unit

The two fixes above are about the files `scripts/install.sh` generates, and
re-running the installer rewrites those. A unit you wrote yourself is not
touched by anything here, and if you copied the example the README used to
carry, it still has this in it:

```ini
ExecStart=/opt/netflow/venv/bin/nettail ... --web-token ${NETTAIL_TOKEN}
```

Nothing breaks. `--web-token` works exactly as it always has, so that unit
goes on running and the URL it serves is unchanged. But systemd expands a
`${...}` in `ExecStart` into the process arguments, so the token is readable
in `ps` by every user on the machine, which is the thing this release fixed
everywhere else.

To pick the fix up, take `--web-token` off the `ExecStart` line and let the
environment carry it:

```ini
EnvironmentFile=/etc/netflow/nettail.env    # NETTAIL_WEB_TOKEN=...
ExecStart=/opt/netflow/venv/bin/nettail --port 2055 --web
```

One detail to get right: the variable has to be named `NETTAIL_WEB_TOKEN`
exactly. The old README example called it `NETTAIL_TOKEN`, which was a name
the operator chose and referenced by hand; it was never read by anything.
This one is, and only under that name.

## [0.5.1] - 2026-08-30

### Fixed

- **A request whose `Host` names another port now says so on stderr**, once a
  run, naming the port asked for and the port being served. Publishing a
  container's web port onto a different number on the host is the ordinary way
  to reach this, and the 404 it produced was deliberately the same 404 a wrong
  token gets, so there was nothing to tell the two apart by. The refusal is
  unchanged and the browser is still told nothing; the reader at the terminal,
  or in `docker logs`, is told which two ports disagreed and that `--web-port`
  is what settles it.

- **The installer no longer offers a resolver mode that does not exist.**
  `--resolve` accepted `passive` and defaulted to it, but nettail's modes are
  `off`, `dns` and `all`; a default install wrote a service that would not
  start, failing with an argparse invalid choice. The accepted set now matches
  the program, and the default is `all`, as it is for the command itself. The
  fix itself went in before 0.5.0 and was left out of its notes, which is why
  it is recorded here.

### Documentation

- **The README says how to move the web port**, under Running in Docker. Both
  halves of the publish have to name the same number and the collector has to
  be told it, which one sentence mentioned in passing and nothing explained.

## [0.5.0] - 2026-08-30

### Added

- **The `q` key prints a QR code for the `--web` URL**, with the URL itself
  underneath it. The URL carries a token and is not the sort of thing anyone
  wants to copy off a screen by hand, so this is the short way onto the view
  from a phone. A line under the startup banner says the key is there; the
  code itself is not printed at startup, where it would scroll away with the
  banner and cost every run twenty-one rows for something wanted once.
  A window too narrow or too short for the symbol gets the URL by itself,
  because a code that has wrapped or scrolled is unreadable rather than merely
  worse. The key does not cross to the browser: what it encodes is the address
  of the page a browser is already looking at.

  The encoder is part of this program rather than a dependency, and handles
  versions 1 to 5 at error correction level L, which is a URL of up to 106
  bytes. Installing nettail still brings in three pure Python packages and
  nothing else, and the suite still has no dependencies.

## [0.4.1] - 2026-08-29

### Fixed

- **The browser view no longer seizes up when a burst arrives.** Every event
  went on the page as it landed, and each row appended made the browser lay the
  whole table out, so the cost of showing one flow grew with the history behind
  it. A reconnect, which hands over a backlog of up to four thousand events in
  one go, and letting go of pause, which does the same, were each thousands of
  full-table layouts inside a single task: from the outside, a tab that had
  frozen. What arrives is now applied once per animation frame, as one append
  and one scroll to the tail however much it is holding.

## [0.4.0] - 2026-08-28

### Fixed

- **The browser view is coloured in a detached container**, which is the
  arrangement the image exists for and the one where it was white. Colour was
  one switch for the whole program, thrown by asking whether stdout was a
  terminal; a detached container has no terminal by definition, so the codes
  were blanked at the source and the browser was handed the colourless
  version because of the state of a stream nobody was watching.
  `--colour always` was the workaround and appeared in none of the container
  documentation. No flag is needed now.

### Added

- **`--web-colour on|off`**, the browser's own colour switch, on by default.
  A browser is a colour-capable reader whatever stdout is, so a redirected
  run no longer takes the colour out of it, and `off` is there for a run that
  wants the view plain.

### Changed

- **`--colour` is the terminal's switch and no longer the program's.** It
  means for this terminal exactly what it always meant, `auto` included, and
  `--no-color` and `NO_COLOR` go on meaning `never` for it. What changes is
  reach: none of the three blanks the browser's colour any more, which is the
  point of the fix above. A run with no `--web` behaves exactly as it did.
- Colour is now painted once and taken out on the way to whichever reader
  refused it, rather than never painted. Only colour is taken out: the scroll
  margins, cursor moves and erases the sticky header and the status bar write
  to the same stream pass through untouched. Where the two readers disagree,
  the host list still marks a superseded name with a star for the one without
  colour and dims it for the one with, so neither is shown the other's
  rendering.

## [0.3.0] - 2026-08-28

### Added

- **`--web-host NAME`**, a name the browser view answers to. Under the
  loopback default it is added beside `localhost`; under another `--web-bind`
  it narrows the view to the names given and the address a connection arrived
  on. It may be repeated, and the first name given is what the printed URL
  carries. A name that could not work, because it is not ascii, carries a
  port that belongs to `--web-port`, or is a pattern, is refused when the
  flag is read rather than left to match nothing.
- Under a wildcard `--web-bind` with no name given, the banner says to put
  this machine's address or name in place of the `127.0.0.1` the printed URL
  shows.

### Changed

- **A routable `--web-bind` answers to any name.** The `Host` check used to
  accept the address a connection arrived on and nothing else, whatever the
  bind, so `http://z2m:2056/t/.../` was a 404 with nothing to say why. It
  still checks the port, and under the loopback default it still refuses
  every name but `localhost` and those given, because that is the case DNS
  rebinding is about: a routable bind is reachable by the LAN directly and
  the token is its guard. Jupyter, Syncthing and Ollama each settled on the
  same rule. The `Origin` check on the control route follows the request's
  own `Host` in that case, so a page opened by any name can press keys and a
  page on any other origin cannot.
- **The image's view is reachable through a bridge publish**, which follows
  from the above: the container binds `0.0.0.0`, a connection through
  `-p 127.0.0.1:2056:2056` arrives on the container's own bridge address, and
  that no longer has to match the `Host` header. Docker Desktop, which offers
  nothing but the bridge, can therefore show the view, with the exporter
  address still lost to the gateway. The README and the compose file said the
  view was unreachable there, and now say this instead.

### Documentation

- The README now says where the `Host` check leaves somebody opening the
  view from another machine: in the web interface section, in the Docker
  section beside the host networking example, and as a troubleshooting entry.

## [0.2.2] - 2026-08-28

Release plumbing only. Nothing in the command, its options or its output
changes, and an existing install has no reason to move for it. It is a
release because most of what changed only happens when a tag does, and
because a release is the only way to find out whether it works.

### Changed

- **The image is built and pushed by `mjaksn/workflows` now**, called from
  `release.yml` and pinned by commit. It was the same hundred and forty
  lines here as in two other repositories, kept in step by hand and already
  drifting. Two calls rather than one, so that a Docker Hub outage still
  cannot hold up the GHCR image or the release page behind it, which is the
  arrangement 0.2.1 introduced and this preserves. The Dockerfile stays
  here. Nothing about the published image changes: same base digest, same
  three platforms, same tags.
- **CI rehearses the publishing path on every pull request**, building for
  one platform and pushing nothing. A release workflow cannot be tried
  without releasing, and a shared file is one point of failure for three of
  them, so the `rehearsal` job is what keeps it honest between tags.

### Fixed

- **A tag that is not on `main` is refused rather than published.** A squash
  merge writes a commit of its own, so a tag put on the release branch
  beforehand names a commit that never reaches `main`, and `git describe`
  there then answers with the release before it. `v0.1.1` was tagged that
  way and has since been moved onto `main`; the release workflow now refuses
  the mistake instead of recording it.

## [0.2.1] - 2026-08-28

### Added

- **A container image**, published to `ghcr.io/mjaksn/nettail` and
  `docker.io/mjaksn/nettail` on every release, for `linux/amd64`,
  `linux/arm64` and `linux/arm/v7`. It is built for `--web`: the console
  display wants a real terminal, which a detached container does not have, and
  the browser view is the mode that works properly without one.
  `docker-compose.yml` is a worked example.
- **`scripts/install.sh`**, which sets nettail up as either a systemd service
  or a Docker container, asking which and asking for the flow port, the web
  port and the resolver mode. Every answer has a flag, and `--non-interactive`
  fails rather than hanging when nobody is there to answer. It generates a web
  token, keeps it in `/etc/nettail/nettail.env` mode 0640, and reuses it on a
  reinstall so that a bookmarked URL survives an upgrade. Until now the README
  asked you to write the systemd unit by hand.
- `requirements.lock` and `requirements-build.lock`, pinning what the image
  installs by version and by the hash of every file the index publishes, with
  `scripts/lock_hashes.py` to refresh them from the index's own digests.

### Changed

- **The routable web bind warning now says something different in a
  container.** On a host it is unchanged, and it should be: a bind to anything
  but loopback puts a map of the network on an address others can reach, over
  plain HTTP. In a container it was misleading. Loopback there belongs to the
  container's namespace, so the image passes `--web-bind 0.0.0.0` on every
  start and the warning fired every time, which teaches a reader to skip the
  line that matters. What a container cannot see is how the port was published,
  and that is where the exposure is really settled, so it now says that
  instead, pointing at `-p 127.0.0.1:2056:2056` and at `-p 2056:2056`.

  Nothing about what is bound changed. The detection decides which sentence is
  printed and nothing else.

## [0.2.0] - 2026-08-26

### Added

- An opt-in web interface. `--web` mirrors the display into a browser: the same
  flows in the same colours, the decoder notices, the summary and the host list
  as they are printed, a live status footer, and every keyboard control as both
  a button and a key. It is a second view of one collector rather than a second
  collector, so a key pressed anywhere moves the terminal too.

  The keys live in a drawer, shut by default so the flows have the window, and
  laid out as a grid of labelled buttons when it is open. The flow table sizes
  its columns to what is in them, and the two endpoint columns wrap rather than
  widen, so a long hostname cannot push the table past the window.

  A tab in the background gives up its connection and takes it back on return,
  saying how many flows went past while it was away. A backgrounded tab is
  throttled or frozen by the browser, which goes on buffering the connection
  with nothing running to drain it, and on a busy link that grows until the tab
  is killed for memory. Three things ask for the connection to go: the tab
  being marked hidden, after about fifteen seconds so that switching away and
  straight back costs nothing; the browser saying it is about to freeze the
  tab, which it does under the memory pressure the buffer itself creates; and
  the page's own clock running ten seconds late, which is what a minimised
  window looks like from the inside. A **Follow** box beside the connection
  indicator decides whether new flows pull the view down; scrolling up clears
  it and scrolling back to the bottom fills it again, and a tab that was
  following when it went to the background is put back at the bottom the moment
  it returns rather than waiting for the next flow to carry it there. The
  scrollbars are drawn in the page's own colours.

  It is off unless asked for and binds `127.0.0.1`. The URL printed at startup
  carries a random token, without which every request is a 404, and the `Host`
  header is checked on every request so that a page open in another tab cannot
  reach it by pointing a name at the loopback address. `--web-bind` will put it
  elsewhere and says in as many words what that exposes, cleartext included.
  `--web-token` pins the token so a bookmark survives a restart, and
  `--web-readonly` serves the display while accepting nothing back. A token
  that could not work, because it is empty, not ascii, or holds a character
  a URL path would split on, is refused when the flag is read rather than
  leaving the collector printing a URL that answers nothing.

  Standard library only. There is still no dependency beyond netflume and
  lanname, and no test dependency at all.

- `--colour always|auto|never`, with `--color` accepted as a spelling and
  `--no-color` kept as `--colour never`. `auto` is what the program has always
  done. `always` exists because colour was decided by whether stdout is a
  terminal, which hands the web interface the colourless version in exactly the
  arrangement it is most useful in: a service unit writing `--json` to a file
  while a browser watches.

### Changed

- Two keys are treated differently in the browser. `esc` closes the program,
  which would end it for everybody including the terminal, and that should not
  arrive as a side effect of mirroring a keyboard, so it does not cross at all.
  `?` prints the list of keys, and the browser already has that list as
  labelled buttons, so it gets no button of its own; the key still works, and
  prints the keys a browser can press. The terminal keeps both.

- Under `--json`, the `x` and `b` keys no longer draw on stdout. Neither could
  be reached before, because `--json` turns the keyboard off, but a browser can
  press both: `x` would have put two escape sequences into the middle of a
  stream something else was parsing, and `b` would have put a scroll region and
  two rows of status bar there and repainted them twice a second. Drawing on a
  screen is a thing that happens to a terminal, so it now happens only where
  there is one.

- Under `--json`, the space key pauses the browser view and leaves stdout
  alone. `--json` is the part of the interface meant to be parsed, and holds
  and drops do not belong in it.

- `HEADER_LINE` and the continuation indent are now built from a `COLUMNS`
  table rather than written out beside it, and one flow's cells are built once
  by `row_cells` and used by both views. What a row looks like is unchanged;
  what changed is that it is now described in one place, which is what lets a
  browser draw the same table without a second copy of the column list.

### Fixed

- The `x` key wrote its clear escapes to stdout whenever `--json` was off, a
  redirected stdout included, and the header it reprints afterwards went with
  them. Clearing a screen is something that happens to a terminal, so the key
  now asks whether there is one. The keyboard has only ever needed a tty on
  stdin, so a redirected run could always do this; `--web` widens it to a
  collector with no terminal at either end, which is the arrangement the
  browser view is most worth having.

## [0.1.2] - 2026-08-26

### Documentation

- The README now carries the same badge set as the sibling projects: CI,
  Release, PyPI version, and licence. Released so that the badges appear on the
  PyPI project page, which is rendered from the README inside the uploaded
  distribution and cannot be edited in place.

No code changed in this release.

## [0.1.1] - 2026-08-25

### Fixed

- The help came out in colour on Python 3.14 whatever the reader had asked
  for, `nettail --no-color --help` included, and a redirected `--help` carried
  escape codes into the file. 3.14 gave argparse a colour scheme of its own
  and settles it while the arguments are being parsed, which is before
  `--no-color` has been read, so the switch that turns colour off could never
  reach it. argparse is now asked to keep out of the question, leaving what
  this program prints in one place as it was on every earlier interpreter.

## [0.1.0] - 2026-08-25

First release, under this name and as a package rather than a script in a
repository.

Before this it was a single program with the wire decoding and the hostname
lookups inside it. Both have been lifted out and released on their own, as
[netflume](https://pypi.org/project/netflume/) and
[lanname](https://pypi.org/project/lanname/), so what is left here is the
console: the part that decides what a flow should look like on a terminal.

### Added

- `pip install nettail` and a `nettail` command, in place of cloning a
  repository and running a script out of it. `python -m nettail` runs the same
  thing from a checkout.
- A supplemental service name list, so that a port the system services
  database happens not to know is still named. mDNS on 5353 is the one that
  prompted it: named on most Linux and macOS installs, unnamed on Windows, and
  the same capture should not read differently on two machines.
  `--no-supplemental-services` turns it off.
- `--version`, which prints the number the package reports and nothing else.
- A `?` key that lists every keyboard control and what it does, so the
  reminder line under the startup banner can be a pointer rather than a
  two-hundred-character list that wrapped and then scrolled away.

[0.23.1]: https://github.com/mjaksn/nettail/releases/tag/v0.23.1
[0.23.0]: https://github.com/mjaksn/nettail/releases/tag/v0.23.0
[0.22.0]: https://github.com/mjaksn/nettail/releases/tag/v0.22.0
[0.21.0]: https://github.com/mjaksn/nettail/releases/tag/v0.21.0
[0.20.1]: https://github.com/mjaksn/nettail/releases/tag/v0.20.1
[0.20.0]: https://github.com/mjaksn/nettail/releases/tag/v0.20.0
[0.19.0]: https://github.com/mjaksn/nettail/releases/tag/v0.19.0
[0.18.0]: https://github.com/mjaksn/nettail/releases/tag/v0.18.0
[0.17.0]: https://github.com/mjaksn/nettail/releases/tag/v0.17.0
[0.16.0]: https://github.com/mjaksn/nettail/releases/tag/v0.16.0
[0.15.0]: https://github.com/mjaksn/nettail/releases/tag/v0.15.0
[0.14.0]: https://github.com/mjaksn/nettail/releases/tag/v0.14.0
[0.13.1]: https://github.com/mjaksn/nettail/releases/tag/v0.13.1
[0.13.0]: https://github.com/mjaksn/nettail/releases/tag/v0.13.0
[0.12.0]: https://github.com/mjaksn/nettail/releases/tag/v0.12.0
[0.11.0]: https://github.com/mjaksn/nettail/releases/tag/v0.11.0
[0.8.0]: https://github.com/mjaksn/nettail/releases/tag/v0.8.0
[0.7.0]: https://github.com/mjaksn/nettail/releases/tag/v0.7.0
[0.6.0]: https://github.com/mjaksn/nettail/releases/tag/v0.6.0
[0.5.1]: https://github.com/mjaksn/nettail/releases/tag/v0.5.1
[0.5.0]: https://github.com/mjaksn/nettail/releases/tag/v0.5.0
[0.4.1]: https://github.com/mjaksn/nettail/releases/tag/v0.4.1
[0.4.0]: https://github.com/mjaksn/nettail/releases/tag/v0.4.0
[0.3.0]: https://github.com/mjaksn/nettail/releases/tag/v0.3.0
[0.2.2]: https://github.com/mjaksn/nettail/releases/tag/v0.2.2
[0.2.1]: https://github.com/mjaksn/nettail/releases/tag/v0.2.1
[0.2.0]: https://github.com/mjaksn/nettail/releases/tag/v0.2.0
[0.1.2]: https://github.com/mjaksn/nettail/releases/tag/v0.1.2
[0.1.1]: https://github.com/mjaksn/nettail/releases/tag/v0.1.1
[0.1.0]: https://github.com/mjaksn/nettail/releases/tag/v0.1.0
