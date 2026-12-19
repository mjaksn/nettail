# nettail

[![CI](https://github.com/mjaksn/nettail/actions/workflows/ci.yml/badge.svg)](https://github.com/mjaksn/nettail/actions/workflows/ci.yml)
[![Release](https://github.com/mjaksn/nettail/actions/workflows/release.yml/badge.svg)](https://github.com/mjaksn/nettail/actions/workflows/release.yml)
[![PyPI](https://img.shields.io/pypi/v/nettail)](https://pypi.org/project/nettail/)
[![GHCR](https://img.shields.io/badge/ghcr.io-nettail-blue)](https://github.com/mjaksn/nettail/pkgs/container/nettail)
[![Docker Hub](https://img.shields.io/docker/v/mjaksn/nettail?label=docker%20hub&sort=semver)](https://hub.docker.com/r/mjaksn/nettail)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/mjaksn/nettail/blob/main/LICENSE)

A NetFlow and IPFIX collector that prints flow records to the console in a
readable table, annotating addresses with hostnames where it can find them.
`tail -f` for your network.

Built for pointing a UniFi Dream Machine Pro at a workstation and actually seeing what
the network is doing. Works with any exporter that speaks NetFlow v5, NetFlow v9, or
IPFIX (v10).

Two dependencies, both of them halves of this program that grew up and left:
[netflume](https://pypi.org/project/netflume/) reads the wire, and
[lanname](https://pypi.org/project/lanname/) turns an address into a hostname.
Neither has dependencies of its own, so `pip install nettail` brings in three
pure Python packages and nothing else.

```
TIME         EXPORTER        PROTO  SOURCE                                     DESTINATION                                 PKTS    BYTES     DUR  FLAGS
13:40:03.000 10.0.0.1        TCP    192.168.1.42:51234 (macbook-pro)         ↑ 140.82.114.4:443/https (github)               23     4.1K   4.90s  ...AP.SF
13:40:03.000 10.0.0.1        UDP    192.168.1.77:5353/mdns (hue)             ⇄ 224.0.0.251:5353/mdns                          2     180B   4.90s
13:39:56.103 10.0.0.1        TCP    10.0.1.5:44321 (nas)                     ↑ 104.244.42.1:443/https (twitter-edge)        412    57.5K  12.50s  ...AP...
13:40:08.453 10.0.0.1        TCP    1.1.1.1:853/domain-s                     ↓ 10.0.1.5:39012 (nas)                           4     320B   0.15s  ......S.
```

---

## Contents

- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Configuring the UDM Pro](#configuring-the-udm-pro)
- [Command line options](#command-line-options)
- [Settings file](#settings-file)
- [The status bar](#the-status-bar)
- [Keyboard controls](#keyboard-controls)
- [The web interface](#the-web-interface)
- [The traffic summary](#the-traffic-summary)
- [Output format](#output-format)
- [Hostname resolution](#hostname-resolution)
- [Country marking](#country-marking)
- [JSON output](#json-output)
- [Installing it](#installing-it)
- [Running as a service](#running-as-a-service)
- [Running in Docker](#running-in-docker)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)
- [Tests](#tests)
- [Limitations](#limitations)
- [Extending it](#extending-it)

---

## Requirements

- Python 3.11 or newer
- [netflume](https://pypi.org/project/netflume/), the wire decoder
- [lanname](https://pypi.org/project/lanname/), the hostname lookups

Neither has dependencies of its own, so this brings in three pure Python
packages and nothing else.

```bash
pip install nettail
```

Or, from a checkout, either of:

```bash
pip install -e .        # the nettail command, pointed at the working tree
pip install lanname netflume && python -m nettail
```

Binding to the default port 2055 does not require root on Linux, since it is above
1024. You only need elevated privileges if you choose a port below 1024.

---

## Quick start

```bash
# Listen on the default port
nettail

# Pick a port and only show flows that touch the internet
nettail --port 2055 --external-only

# Passive name resolution plus your own static mappings
nettail --resolve dns --hosts ./lan-hosts

# Dump every decoded field under each flow
nettail --verbose

# Spell out each template an exporter sends, without the field lines
nettail --templates

# Machine readable, one object per line
nettail --json > flows.jsonl

# Or to a file of its own, with the table still on the screen
nettail --json flows.jsonl

# Keep thirty days of flow history rather than fourteen, for the browser to
# scroll back into and search, and to replay a tab that was in the background
nettail --flow-retention-days 30

# Or keep no flow history at all
nettail --flow-store off
```

Press `Ctrl-C` to stop. A summary prints on exit with datagram counts, template
statistics, name resolution hit rates, and the top ten external addresses by
volume.

---

## Configuring the UDM Pro

In the UniFi Network application:

**Settings > CyberSecure > Traffic Logging**

On some firmware versions this lives under **Settings > System > Integrations**
instead. Look for a section named NetFlow or NetFlow (IPFIX).

| Setting | Value |
| --- | --- |
| NetFlow (IPFIX) | Enabled |
| Collector address | IP of the machine running this script |
| Collector port | 2055 |
| Sampling | **Off** |
| Networks / VLANs | Select every network you want visibility into |

### Sampling must be off

This matters more than anything else on the page. Sampled export throws away most
flows before they leave the router. A malware beacon is a handful of small flows per
hour, and at 1:1024 sampling you will never see it. Sampling is fine for bandwidth
graphs and useless for security monitoring.

If your firmware does not let you disable sampling, the flow data is not trustworthy
for detection work and you should look at a mirror port with Zeek instead.

You do not have to take the router's word for it. The collector reads the sampling
rate an exporter advertises and says so on stderr the first time it sees one:

```
10.0.0.1 reports 1-in-1000 sampling. The byte and packet counts shown are a sample,
so real traffic is roughly 1000x higher. Turn sampling off at the exporter for true
counts.
```

The rate is repeated in a **Sampling** section of the exit summary. It is read from
whichever form the exporter uses: `samplingInterval` or `samplerRandomInterval` on
v9, `samplingPacketInterval` with `samplingPacketSpace` or `samplingSize` out of
`samplingPopulation` on IPFIX, and the sampling field of the header on v5. Nothing
is printed when an exporter reports no sampling, or a rate of one in one.

If an exporter later reports that sampling is off, meaning an interval of one or
a selection that skips nothing, the remembered rate is dropped and a line says
the counts are complete again. An option record that says nothing about sampling, such
as one carrying interface names, never changes what is remembered.

Detection depends on the exporter actually sending options data. Silence is not
proof that sampling is off, so check the UniFi UI as well. On v5 there are no options
records at all: sampling is read from the header, and an exporter that stops
sampling simply clears the field, which is reported as nothing rather than as a
change.

### Local traffic may never arrive

Selecting every network in the table above reads like a request for visibility into
all of them. On a UDM Pro it is not what you get. Traffic to and from the internet
arrives. Traffic between two local hosts may not, and the two reasons for that are
worth telling apart, because only one of them is surprising.

**Two hosts on the same VLAN never produce a flow record at all.** They talk through
a switch and the gateway routes nothing between them, so there is nothing for it to
account. This is not a fault and no setting changes it. A flow exporter running on
the router cannot see traffic that never reaches the router, and every tool reading
NetFlow from a gateway has this property, this one included.

**Two hosts on different VLANs are routed by the gateway and may still be missing.**
This is the surprising one. Traffic between separate subnets has to pass through the
UDM Pro, and a `tracert` or `traceroute` between the hosts shows it as a hop, so the
router demonstrably handles the packets. They can still be absent from the export,
with every network selected.

Two mechanisms would account for that and they cannot be told apart from outside the
box. The routing may be offloaded to hardware along a path the flow accounting does
not sit on, or the accounting may be scoped to the internet-facing path by design.
The consequence is the same either way, which is why the distinction matters less
than it looks: neither this collector nor anything in the export configuration
changes it.

This is behaviour observed on a UDM Pro rather than anything Ubiquiti documents, so
establish it on your own hardware before concluding. Three checks, in order of
effort:

1. `tracert` or `traceroute` between the two hosts. The UDM's address as a hop means
   it routes them, and the rest of this section applies. A switch address instead
   means a layer 3 switch is doing the routing and the gateway has nothing to report,
   which is a different problem with a different answer.
2. **Insights > Flows** in the UniFi Network application. Sessions listed there and
   absent from your export mean the data exists on the box and only the export scope
   is holding it back. That is the version worth raising with Ubiquiti, being a
   demonstrable gap rather than a suspicion.
3. This collector's own exit summary. Compare `flows decoded` under **Summary** with
   `flows` under **External traffic**. Two equal figures mean every flow that arrived
   had a public endpoint, so nothing internal is being exported at all.

If it is east-west visibility you need, a gateway is the wrong vantage point for it.
Mirror the VLANs you care about to a capture host at the switch and read packets
rather than flow records, which is the same advice as for sampled export and for a
different reason.

### Other notes

- Make sure a host firewall on the collector is not dropping inbound UDP on your
  chosen port. `sudo ufw allow 2055/udp` or the nftables equivalent.
- If flows appear with the UDM's own WAN address as the source, you are seeing
  post-NAT records and have lost internal host attribution. Check which networks are
  selected in the export configuration.

---

## Command line options

```
usage: nettail [-h] [--version] [--config FILE | --save-config [FILE]]
               [--bind BIND] [--port PORT] [--external-only] [--names]
               [--macs] [--verbose] [--templates] [--json [FILE]]
               [--flow-store [FILE]] [--flow-retention-days DAYS]
               [--flow-prune-every SECONDS] [--flow-commit-every SECONDS]
               [--resume] [--resume-every SECONDS] [--colour WHEN]
               [--no-color] [--header-every HEADER_EVERY] [--sticky-header]
               [--hide-status] [--no-supplemental-services] [--web]
               [--web-port PORT] [--web-bind ADDR] [--web-host NAME]
               [--web-url URL] [--web-token TOKEN] [--web-colour WHEN]
               [--web-readonly] [--web-detail-refresh SECONDS]
               [--size-scale-max BYTES | --size-scale-dynamic]
               [--size-scale-window FLOWS] [--country] [--country-db FILE]
               [--update-country-db] [--country-style {auto,flag,code}]
               [--resolve {off,dns,all}] [--hosts FILE] [--resolve-public]
               [--fqdn] [--resolve-workers RESOLVE_WORKERS]
               [--resolve-timeout RESOLVE_TIMEOUT]
```

### General

| Option | Default | Description |
| --- | --- | --- |
| `--version` | | Print the version and exit |
| `--config FILE` | searched | Read settings from this file instead of looking for one. See [Settings file](#settings-file) |
| `--save-config [FILE]` | `~/.nettail/nettail.conf` | Write what this run would have used to a file and exit without collecting anything |
| `--bind BIND` | `0.0.0.0` | Address to bind the UDP socket to |
| `--port PORT` | `2055` | UDP port to listen on. `0` has the system pick a free one, and the startup line names the port it picked |
| `--external-only` | off | Only display flows where the source or destination is a public IP. Everything is still counted in the summary |
| `--names` | off | Show a host by its name in place of its address, where a name is known. The `n` key turns it off and on while running |
| `--macs` | off | Show hardware addresses on a line under each flow, on the exporters that send them. The `p` key turns it off and on while running |
| `--verbose` | off | Print every decoded field on an indented line under each flow, and report datagrams that could not be decoded. The `v` key moves the same setting mid-run |
| `--templates` | off | Spell out each template the first time an exporter sends it, and note in one line each time a template is sent again. v9 and IPFIX only; v5 carries no templates. The `t` key moves the same setting mid-run |
| `--json [FILE]` | off | Emit one JSON object per flow. On its own, or given `-`, the objects go to stdout in place of the table. Given a path they are appended to that file instead, and the table, the keys and the browser view carry on as if the flag were not there |
| `--flow-store [FILE]` | on | Where to keep the local SQLite history of shown flows. By default, and on its own, it writes under a per-user data directory (`%APPDATA%\nettail` on Windows, `~/Library/Application Support/nettail` on macOS, and `$XDG_DATA_HOME/nettail` or `~/.local/share/nettail` elsewhere); given a path it writes there instead, and `off` keeps no history. The history is what a browser scrolls back into, what the search page searches, and what a backgrounded tab is replayed from when it comes back. A store that cannot be opened stops the run and says so |
| `--flow-retention-days DAYS` | `14` | How long to keep rows in the durable flow store. At least one day, and a value of 14 keeps the last two weeks unless you change it |
| `--flow-prune-every SECONDS` | `43200` | How often old rows are pruned from the SQLite store. This is 12 hours by default, and it is a background maintenance pass rather than a freeze on the collector |
| `--flow-commit-every SECONDS` | `1` | How often buffered writes are committed to the file. Lower values make the history more current, while higher values allow a little more batching |
| `--resume` | off | Keep the session in the flow store and pick it up at the next start: the statistics behind the status bar, the summary and the details dialog, the templates exporters have sent, what the keys have set, and the flows a browser can click on. A browser left open reconnects to the same view, provided the token is the same. Needs the store, and says so when the store is off; a run with a store and without this flag lets a saved session go. The image, the compose file and the installer all turn it on. See [Resuming a session](#resuming-a-session) |
| `--resume-every SECONDS` | `60` | How often `--resume` saves the session while running, at least. A clean stop saves on the way out, so this is what a crash or a hard kill can lose. A save pauses the collector for as long as it takes, which grows with the tables, so one that took long puts the next further off |
| `--colour WHEN` | `auto` | When to use ANSI colour **on this terminal**: `auto`, `always` or `never`. Under `auto` a terminal gets colour and a redirected stream does not, and `NO_COLOR` in the environment turns it off. The browser view has its own switch, `--web-colour`, and is not decided by this one. `--color` is accepted too |
| `--no-color` | off | The same as `--colour never`, and like it, about this terminal |
| `--header-every N` | `40` | Reprint the column header every N lines. `0` disables repeats |
| `--sticky-header` | off | Pin the column header to the top row of the window. The `k` key moves the same setting mid-run. See below |
| `--hide-status` | off | Turn off the two-line status bar at the foot of the window, which is shown by default whenever output is going to a terminal. The `b` key toggles it while the collector runs. See [The status bar](#the-status-bar) |
| `--no-supplemental-services` | off | Name ports from the system services database alone. Without it, a short list shipped with this program fills in the ports the system does not know. See [Service names](#service-names) |

### Web interface

All off unless `--web` is given. See [The web interface](#the-web-interface).

| Option | Default | Description |
| --- | --- | --- |
| `--web` | off | Also serve the display to a browser |
| `--web-port PORT` | `2056` | Port for the web interface. `0` has the system pick a free one, and the printed URL names the port it picked unless `--web-url` gave the URL |
| `--web-bind ADDR` | `127.0.0.1` | Address for the web interface. Anything other than loopback exposes this network's traffic over cleartext HTTP, and is warned about at startup |
| `--web-host NAME` | none | A name the view answers to. Under the loopback default it is added beside `localhost`; under another `--web-bind`, which otherwise answers to any name, it restricts the view to the names given. May be repeated |
| `--web-url URL` | none | The address a browser opens when a reverse proxy stands in front of the view, such as `https://flows.example.com`. The view answers to that name with no port or with the URL's own and takes the page's requests (key presses, row clicks, filters, scrolling back and searches) from that origin, the printed URL becomes it, and the name narrows the view as `--web-host` does. The proxy serves the view from the root of that name. See [Behind a reverse proxy](#behind-a-reverse-proxy) |
| `--web-colour WHEN` | `on` | Colour in the browser view: `on` or `off`. A browser is a colour-capable reader whatever stdout is, so a redirected run does not take the colour out of it. `--web-color` is accepted too |
| `--web-token TOKEN` | random | Use this token in the URL instead of a fresh random one, so a bookmark survives a restart, and so does a tab left open under `--resume`. Taken from `NETTAIL_WEB_TOKEN` in the environment when the flag is not given, which is how an installed service receives one without it appearing in `ps` |
| `--web-readonly` | off | Serve the display but accept no keys from the browser |
| `--web-detail-refresh SECONDS` | `5` | How often the flow details dialog asks the collector for its figures again. `0` leaves them still until **Refresh** is pressed. See [Clicking a flow](#clicking-a-flow) |

### Sticky header

`--sticky-header` keeps the column header on the top row while flows scroll
underneath it, so you never lose track of which column is which. It works by
setting a VT100 scroll region (DECSTBM) covering every row but the first, then
letting output scroll inside that region as usual.

The `k` key moves the same setting while the collector runs, in both
directions, which is worth having for the first item below: pin the header
while you read the columns, let it go when you want the scrollback back.
Letting it go leaves the flows where they are, and pinning it again scrolls
one row rather than clearing the screen, so an hour of history is not the
price of pressing a key. In a window too short to hold a header the key says
so and changes nothing, as the `b` key does for the bar.

Two things to know before turning it on:

- **You lose scrollback.** Most terminals discard lines that scroll out of a
  margin region instead of pushing them into the scrollback buffer, so you can
  only see what is currently on screen. If you want to scroll back through past
  flows, leave the flag off and stay with `--header-every`, or keep the
  display and write the flows to a file with `--json flows.jsonl`.
- **It needs a real terminal.** On Windows the script enables virtual terminal
  processing automatically, which covers Windows Terminal and modern conhost.
  If stdout is redirected to a file or a pipe, or the window is too short, the
  flag prints a notice and falls back to `--header-every`. The header alone
  needs six rows; with the status bar up, which is the default, it needs
  eight.

The header is redrawn when the window is resized (the size is re-measured every
16 flow lines), and the scroll region is released on Ctrl-C so the summary and
your shell prompt are not trapped inside it. `--header-every` is ignored while
the header is pinned, since the repeats would be redundant.

### Flow size colour

| Option | Default | Description |
| --- | --- | --- |
| `--size-scale-max BYTES` | `100K` | Top of the BYTES colour scale. Accepts a plain byte count or a `K`, `M`, `G`, `T` suffix (powers of 1024, matching the column) |
| `--size-scale-dynamic` | off | Re-range the scale to the largest flow seen so far instead of a fixed top. Mutually exclusive with `--size-scale-max` |
| `--size-scale-window FLOWS` | off | Scope the dynamic scale to the last N flows instead of the whole run. Implies `--size-scale-dynamic`, so it cannot be combined with `--size-scale-max` |

See [Size colour scale](#size-colour-scale) for what the colours mean.

### Country marking options

| Option | Default | Description |
| --- | --- | --- |
| `--country` | off | Mark every public address with the country it is in. Implied by `--country-db` |
| `--country-db FILE` | searched | The database to read. Without it, the first of `/etc/nettail/country.mmdb`, `/usr/share/GeoIP/GeoLite2-Country.mmdb` and `/var/lib/GeoIP/GeoLite2-Country.mmdb` that exists, and a few more besides |
| `--update-country-db` | off | Fetch DB-IP's free country database, put it where the next run will read it, and exit without collecting anything. Replaces the database that is there, or fetches a first one where there is none, and leaves a DB-IP file alone when it is already the newest build. With `--country-db` it refreshes that file instead of searching |
| `--country-style {auto,flag,code}` | `auto` | How **this terminal** is shown a country: `flag` for the emoji, `code` for the two letters, `auto` for the letters wherever a flag is known not to be drawn. The browser is sent the flag whatever this says, and draws it or not by its own fonts |

See [Country marking](#country-marking) for where the database comes from and
what is marked.

### Hostname resolution options

| Option | Default | Description |
| --- | --- | --- |
| `--resolve MODE` | `all` | `off`, `dns`, or `all`. See below |
| `--hosts FILE` | none | Static mappings in `/etc/hosts` format. Repeatable |
| `--resolve-public` | off | Also reverse-resolve public addresses via PTR |
| `--fqdn` | off | Show `nas.lan` instead of `nas` |
| `--resolve-workers N` | `4` | Background lookup threads |
| `--resolve-timeout SEC` | `1.0` | Budget for the mDNS and NetBIOS probes together, mDNS taking at most half |

---

## Settings file

Everything the collector takes on the command line it takes in a file instead,
under the same name without its leading dashes. There is no second list of
what can be set: the file is read against the same parser the command line is,
so an option that exists is settable, and one that does not is reported as an
unknown key.

```ini
# nettail.conf
port = 2055
external-only = true
web = true
web-bind = 127.0.0.1
flow-retention-days = 30
resolve = dns
hosts =
    /etc/hosts.lan
    /etc/hosts.iot
```

A `[nettail]` header is allowed and is not needed: there is one section and
nowhere else for a setting to be, so a file that opens with `port = 2055` is
read as though it had one. A key may be written with dashes as the flag is or
with underscores as Python spells it, and an option with two spellings answers
to both: `colour` and `color` are one setting, as they are one flag. Writing
one option twice under two of its names is reported rather than silently
resolved, and the first is the one used. A switch takes `true` or `false`, and
`yes`, `no`, `on`, `off`, `1` and `0` besides. An option that may be repeated
takes one value a line, indented under the key. A comment is a line beginning
with `#` or `;`, and a `%` is a `%` rather than anything clever.

**The command line wins.** What the file says becomes the default and anything
typed overrides it, so a config file is where the settings you always want live
and the command line is for today. What neither says falls back to what the
program shipped with, which is how a default this program changes later still
reaches you.

The one exception is an option that may be repeated, `--hosts` and
`--web-host`. Typing one of those adds to what the file listed rather than
replacing it, because that is what repeatable means everywhere else here. A run
that wants none of them wants `--config` pointed at a file that lists none.

The durable flow store is a different shape of option. It is on unless
something turns it off, so a file needs to say nothing to have one;
`flow-store = /var/lib/nettail/flows.sqlite3` writes there instead of in the
default per-user path, and `flow-store = off` keeps no history at all. `false`
and `no` mean off too, since a file reads them as switches, and `true` means
the default path, as `--flow-store` on its own does. The retention and cadence
settings are ordinary values, so `flow-retention-days = 30`,
`flow-prune-every = 3600`, and `flow-commit-every = 2.5` all work exactly as
the flags do.

Options that are alternatives win the same way, and it is worth saying because
they are the one place where winning means the file's setting is dropped
rather than replaced. With `size-scale-max` in your file, `--size-scale-dynamic`
on the command line gives you a dynamic scale and the file's fixed top is set
aside for that run, exactly as though it had not been there. The same goes for
`--size-scale-window`, which rules out a fixed top too. Neither is an error:
you asked for one of a pair of alternatives and got it.

There is a second thing worth knowing before you rely on it: a switch turned on
in a file cannot be turned off from the command line, because switches here
have no `--no-` form. Colour is not quite an exception and is worth spelling
out, since it is the setting most likely to be in a file: `colour` is a choice
rather than a switch, so `colour = never` in a file still yields to `--colour
always` like any other value. `no-color = true` is a switch, so it yields to
nothing, and it beats `--colour always` besides, because `--no-color` means
`--colour never` however it arrived. Set `colour`, not `no-color`, in a file
you want to argue with later. Anything else, and the answer is a different
file.

### Where it is looked for

The first of these that exists is read, and only that one. They are not merged:
a setting that comes from two files at once is a setting nobody can find by
looking at either.

On Linux, and anything else that is not Windows or macOS:

```
./nettail.conf
~/.nettail/nettail.conf
~/.nettail.conf
~/nettail.conf
$XDG_CONFIG_HOME/nettail/nettail.conf   (or ~/.config/nettail/nettail.conf)
/etc/nettail/nettail.conf
/etc/nettail.conf
```

macOS has `~/Library/Application Support/nettail/nettail.conf` after the home
directory and `/usr/local/etc/nettail/nettail.conf` before `/etc`. Windows has
none of the Unix ones, and looks in the working directory, the home directory,
and then:

```
%APPDATA%\nettail\nettail.conf
%LOCALAPPDATA%\nettail\nettail.conf
%PROGRAMDATA%\nettail\nettail.conf
```

The working directory comes first so that a directory can carry its own
settings, which is useful and is also the one thing about this feature worth
being careful with: a `nettail.conf` in the directory you happen to be in is a
file somebody else may have put there. **Which file was read is printed at
startup, every time**, and that is the whole mitigation:

```
settings from /home/you/.nettail/nettail.conf
```

`--config FILE` reads that file instead of looking for one, and nothing is
searched for.

The file is UTF-8. A byte order mark in front of it is allowed and ignored,
which is what Notepad leaves; a file saved as UTF-16, which is what PowerShell's
`Out-File` writes unless told otherwise, is reported as such rather than read as
nonsense.

A key it does not know and a value it cannot use are each reported and stepped
over: that line costs its own line, and the collector starts with everything
else the file said. A line the format itself cannot read is a different thing,
because an INI file is read whole or not at all. A line with no `=` in it, or a
key written twice, loses the file rather than the line, and the collector says
so and starts on its defaults. Writing a repeated option twice is the way to
meet that:

```ini
# wrong, and it costs the whole file
hosts = /etc/hosts.lan
hosts = /etc/hosts.iot

# right
hosts =
    /etc/hosts.lan
    /etc/hosts.iot
```

Three things stop the collector rather than being stepped over, each of them
about a file that has not said what it meant:

- **A file named with `--config` that cannot be read.** One found by searching
  is a complaint, because nobody asked for it by name; one typed is an
  instruction, and a service that ran on stock defaults for ever while
  printing a line about a file it never opened would be worse than a refusal.
- **A file setting two options that are alternatives**, such as
  `size-scale-max` beside `size-scale-dynamic`. The command line refuses those
  together and so does a file, in the same words. One of each, a file saying
  one and the command line the other, is not refused: that is the command line
  winning, and it is described under precedence above.
- **`--config` with nothing after it**, which is what `--config "$CONF"` in a
  script comes to when the variable is unset. An empty name is a file that was
  named and cannot be read rather than a reason to go looking, so the run stops
  instead of quietly taking its settings from the working directory.

### Saving one

`--save-config` writes what this run would have used and exits without
collecting anything. With no path it writes `~/.nettail/nettail.conf`, which is
the second place the search looks, so the next run finds it without anything
else being said.

```bash
nettail --port 9995 --external-only --web --save-config
```

The file is written rather than edited: what comes out is generated whole from
what this run would have used, so a comment you wrote in the file being
replaced does not survive it. Keep a file you have annotated somewhere else, or
save to a new name and merge.

What it writes is every option, in the order the help lists them, each under
its own help text. What this run set is written live; everything else is
commented out with its default beside it. So the file is a complete list of
what can be set and a short list of what is set, and a default this program
changes later still reaches somebody who never touched that option.

```ini
# only show flows involving a public IP
external-only = true

# print every decoded field under each flow, and report datagrams that
# could not be decoded
#verbose = false
```

`--web-token` is the one thing never written into a file that did not already
have one. It is a secret and a settings file is not: it is the file you edit,
copy between machines and paste into an issue. `NETTAIL_WEB_TOKEN` in the
environment is where a token belongs, which is how the installed service
receives one. Reading a token from a file works, for somebody who put it there
on purpose.

There is one exception and it is the ordinary case rather than a corner. A bare
`--save-config` writes `~/.nettail/nettail.conf`, which is also the second place
the search looks, so the file being written is very often the file just read. A
token in it is written back where it already was, with a line saying why.
Dropping it would mint a fresh one at the next restart and quietly break every
bookmarked URL. Saving anywhere else leaves the token behind, so this can put a
secret back where it was and can never put one somewhere new.

`--config` and `--save-config` cannot be given together: they are opposite
directions through the same door, and a command line asking for both has not
decided which.

---

## The status bar

Two lines along the foot of the window, holding the figures you would otherwise
have to stop and ask for. It is on whenever the collector is printing to a
terminal. There is no flag to turn it on, only `--hide-status` to turn it off,
and the `b` key to take it away and bring it back while the collector runs.

```
up 04:12    pkts 3.1k 12/s   flows 12.4k 1.2k/s   rx 48.0M 9.4 Mbps   ext 61% in 28.1M out 12.9M   peak 142.0 Mbps         top 93.184.216.34 (edge) 5.4M
live        all flows        v9 tmpl 6            scale dyn 4.0M      ok                           TCP 78% 443/https 41%   names all/short 412 found 88 missed
```

The first row is the wire: how long the collector has been up, what has arrived
and how fast it is arriving now, how much of it crossed the internet and which
way, the fastest the link is known to have run, and the external address
currently holding the most of it. Rates are averaged over the last five seconds
rather than the whole run, so the figures say what the network is doing rather
than what it has done. `peak` is the same floor the summary reports as the
minimum link speed: a rate the link certainly reached, not an estimate of what
was asked of it.

The second row is the run: whether anything is paused or filtered, which
versions the exporters are speaking and how many templates have been learned,
where the size colour scale is topped out, whether anything is going wrong, the
leading protocol and service, and how names are being looked up and how that is
going.

The middle field of that row is the one to watch. It reads `ok` while nothing
is wrong and turns into the count of whatever is: export gaps, data sets that
arrived before their template, malformed datagrams, name lookups dropped from a
full queue, sampling in force. They share the one field rather than each taking
their own, which is what keeps the two rows the same length. Four things going
wrong at once would otherwise push the run row four fields past the wire row.

Within a field the figures are drawn plainly and everything wrapped around
them is dimmed: `48.0` carries where the `M` after it recedes, `78` where the
`TCP` before it does. It is the same hue either way, so the palette still means
what it meant, red for loss and green for running, and it is only the weight
that separates the number being read from the unit naming it. A field
with no figures in it at all, `live` or `ok`, is left alone; there is nothing
there to tell apart. Terminals that ignore the dim attribute simply show the
field as it was before.

### Reading down as well as across

Field *n* of the wire row and field *n* of the run row begin in the same column,
so the bar is a grid rather than two independent lines and the eye can drop
straight down it. Seven fields on each row, which is why the run row is ordered
as it is: the wire row runs from a short runtime to a long address, so the run
row is ordered narrowest first to match, pairing wide with wide. Ordered any
other way, `names all/short 412 found 88 missed` would sit under `up 04:12` and
leave twenty-odd blank columns after it.

A column is as wide as the wider of the two fields sharing it, and that is what
the alignment costs. The rows no longer each spend the window on their own
contents, so between them they run out of room sooner than either would alone.
The full set of fourteen fields needs about 150 columns. Below that the bar
shortens, and the last column belongs to whichever row holds the wider field in
it, so the other row stops short of the right margin.

Neither row ever wraps. When the window is too narrow to hold everything, whole
fields are dropped rather than a line being cut mid-figure, and what goes first
is whatever matters least: the peak rate, then the leading service, then the
exporter versions. Anything reporting trouble outranks everything merely
describing the run, so a narrow window will show you `gaps 2` long after it has
given up on `TCP 78%`. The rows are dropped from independently, so below about
150 columns they will not always hold the same number of fields; the columns
they do have still line up.

The bar redraws twice a second at most, however busy the network is, and it is
wiped and the margins released before the summary is printed, so the report
lands on a screen that nothing is still holding on to.

Starting it scrolls the window clear rather than erasing it. Something has to
make room: setting a scroll region puts the cursor back on the top row, and
printing flows over whatever was already there would be worse than either
alternative. So the bar pushes a windowful of blank lines up first, and what
you had on screen goes into the scrollback with everything else instead of
being wiped, the same courtesy the bottom margin was chosen to preserve.

### What it costs, and what it does not

The bar reserves its two rows with a scroll region, the same VT100 mechanism
behind `--sticky-header`, but it sets only the bottom margin and leaves the top
of the window alone. That difference is the whole point. A terminal decides a
line is worth keeping when the line leaves the top of the screen, and with a
bottom margin lines still leave the top of the screen exactly as they always
did. Most terminals go on feeding scrollback as usual:

| Scrollback kept | Scrollback discarded |
| --- | --- |
| xterm, GNOME Terminal, Konsole, rxvt, Apple Terminal | kitty, iTerm2 |

This is the same technique `apt` uses to keep a progress bar below its output,
and the terminals in the right-hand column are where people notice apt's output
missing from their history ([kitty#3113][kitty]).

**Windows Terminal is untested.** It is not in either column above because
nobody has checked, and guessing would be worse than saying so. Ten seconds
settles it, in a plain terminal window rather than through a pager or a tool
that captures output:

```powershell
"$([char]27)[1;10r"; 1..30 | % { "line $_" }; "$([char]27)[r"
```

Scroll up. If `line 1` through `line 20` are in the history, your terminal keeps
scrollback under a bottom margin and the bar costs you nothing. If they are
gone, it belongs in the right-hand column, and `--hide-status` is how you get
your history back.

[kitty]: https://github.com/kovidgoyal/kitty/issues/3113

### With the header pinned as well

`--sticky-header` and the status bar compose, and turning both on gives you a
window with a header nailed to the top row, flows scrolling in the middle, and
the bar along the bottom. A scroll region is a single pair of margins rather
than two independent settings, so the two features do not each claim one: the
header writes one region covering both reservations, and the bar draws inside
what it was given.

Scrollback is lost in that combination, because the top margin is set. That is
already the price of `--sticky-header`, and the bar does not add to it.
On a window with fewer than eight rows the header stands down and says so,
leaving the bar and `--header-every` to carry on.

### When it does not appear

With the records on stdout, redirected to a file or a pipe, on a terminal
that will not take a scroll region, or in a window shorter than six rows, the
bar never starts and nothing is said about it. `--json` naming a file is not
one of those: stdout has the table on it and the bar draws under the table as
usual. Unlike `--sticky-header`, which prints a
notice when it cannot do what you asked for, the bar was never asked for, so
its absence is not news.

---

## Keyboard controls

While the collector is running it also takes single keypresses. Nothing has to
be enabled: if stdin is a terminal and the records are not going to stdout,
the keys are live and one line under the startup banner says so:

```
keys: the collector takes single keypresses; press ? to list them
```

That is the whole of it. The line used to name every key, which ran to two
hundred characters and wrapped on any ordinary terminal, and it scrolled
away with the banner regardless, so the reader who wanted it an hour later was
no better off for its having been thorough. `?` answers that reader instead,
whenever they ask. What the line still has to say for itself is that there are
keys at all: someone who does not already know the program answers the
keyboard has no reason to press anything, `?` included.

| Key | What it does |
| --- | --- |
| `esc` | Close the program. The exit summary prints as it would on `Ctrl-C` |
| `space` | Pause and resume printing. Flows still arrive and are still counted while paused; they queue up and print when you resume |
| `x` | Clear the screen. While paused it also throws away the queue |
| `s` | Print the traffic summary now, without stopping |
| `l` | List the local addresses seen this session and the names they answered to |
| `c` | Clear the collected statistics and restart the runtime clock |
| `b` | Hide the status bar, or bring it back, in both views at once. See [The status bar](#the-status-bar) |
| `k` | Pin the column header to the top row, or let it scroll away. See [Sticky header](#sticky-header) |
| `d` | Toggle re-ranging of the size colour scale |
| `m` | Ask for a new fixed top for the size colour scale, and switch to it |
| `h` | Cycle host name resolution: off, dns, all |
| `n` | Show a host by its name in place of its address, where a name is known |
| `p` | Show hardware (MAC) addresses on a line under the flow |
| `v` | Print every decoded field on a line under the flow, which is what `--verbose` asks for at startup |
| `t` | Spell out each template an exporter sends, which is what `--templates` asks for at startup |
| `f` | Toggle full domain names |
| `e` | Toggle showing only flows with a public endpoint |
| `g` | Mark public addresses with the country they are in, or stop. See [Country marking](#country-marking) |
| `q` | Print a QR code for the `--web` URL, with the URL under it. See [The web interface](#the-web-interface) |
| `?` | List every key and what it does, without stopping |

Every key prints one line saying what changed, so there is no guessing about
which mode you are now in. The exceptions are `s`, `l`, `q` and `?`, whose
output is its own confirmation and needs nothing said on top of it. What `s`
prints is exactly the report the program prints on the way out, as a snapshot
of the moment it was asked for, and the collector keeps running. Press it as
often as you like; press `c` first if you want the next one to cover only what
happens from now on.

`b` gives the two bottom rows back to the flows and takes them again on the next
press. Turning it off releases the scroll region; turning it back on scrolls up
only the two rows it is about to cover, so nothing already on screen is painted
over. In a window with no room for both the bar and a pinned `--sticky-header`,
the header keeps it and `b` says so rather than displacing what you asked for.

`--names` starts a run with `n` already on, and `--macs` does the same for `p`.
Every key that turns part of the display on has a flag beside it now, which
also means both can be set in a settings file: a key is for changing your mind
and a flag is for saying so at the start.

`n` swaps the address for the name, rather than printing the name after it:
`192.168.1.42:51234 (macbook-pro)` becomes `macbook-pro:51234`. A host that has
answered to nothing keeps its address, so a column under `n` is a mixture of
the two, and deliberately so: hiding the machines nothing is known about
behind a blank would hide exactly the ones worth noticing. It only affects rows
printed from then on, the same bargain `h` and `f` strike, and it says so if
nothing is being looked up at all.

`p` puts the two hardware addresses on a second line, under the columns the
addresses sit in. Only exporters that send the MAC elements have anything to
show: NetFlow v5 has no field for them, and plenty of v9 exporters leave them
out. Where a flow carries none the line is not printed at all rather than
printed empty, so turning `p` on costs nothing on an exporter that cannot
answer. Where only one end is known the other reads `-`.

Expect the destination to repeat itself, and do not read it as the far
machine's. A MAC address is hop by hop and the exporter is the hop: every
frame a router receives is addressed at layer 2 to the router, so the
destination MAC on a routed flow is whichever of the router's own interfaces
took the packet in. A gateway exporting from several ports shows one such
address per port and no more, however many hosts sit behind them.

The source side is better, though only where the sending machine is on the
same segment as the port that took the frame in. There it names that machine,
an address each. Put an internal router in between and it names the router,
one address for every host behind it, collapsing the way the destination side
does, and on the port facing the internet it names your ISP's router, one
address standing in front of every remote host there is. The element written
on the way out rather than the way in is `postDestinationMacAddress`, and what
it names is the next hop, which is the far machine only where the far machine
is on the segment the frame left by. An exporter sending the ingress pair need
not send it at all.

`g` is the country marking, and it is the one key whose answer depends on
something outside the program: with no database loaded there is nothing to turn
on, and it says so rather than appearing to work. A run started with
`--country` has it on already, so the key is there for turning it off, which is
worth having when a wide column and a long hostname are competing for the room.

`l` lists every local address that has answered to a name at any point in the
session, not what happens to be cached, since names expire and the cache
evicts, and the useful question hours later is still "what did you see". Where
an address has answered to more than one name they share a row, most recent
first, with the superseded ones dimmed:

```
Local hosts seen
  192.168.1.5        tv
  192.168.1.20       nas  nas-old
```

A reader without colour is given a trailing `*` on a superseded name instead,
and a footer saying what the star means. That is decided per reader rather
than per run: a terminal with `--no-color` gets the stars while a browser
watching the same collector is still shown the dimmed form. The list holds
5000 addresses and five names each; past that the least recently seen are
dropped.

`?` prints the whole list, a key and a sentence a line, and changes nothing:

```
Keyboard controls
  space  pause and resume printing, holding flows meanwhile
      x  clear the screen, and the held flows with it while paused
      s  print the traffic summary now, without stopping
      l  list the local addresses seen, and their names
      c  clear the statistics and restart the runtime clock
      b  hide the status bar at the foot of the window, or bring it back
      k  keep the column header pinned to the top row, or let it scroll away
      d  re-range the size colour scale as flows arrive, or pin it
      m  ask for a new fixed top for the size colour scale
      h  cycle host name resolution: off, dns, all
      n  show a host by its name in place of its address
      p  show hardware addresses on a line under each flow
      v  print every decoded field on a line under each flow, or stop
      t  spell out each template an exporter sends, or stop
      f  show full domain names instead of the first label
      e  show only flows with a public endpoint, or show all
      g  mark external addresses with the country they are in, or stop
      q  print a QR code for the web interface URL, and the URL under it
      ?  this list
    esc  close the program, printing the exit summary
```

The listing and the dispatch that runs the keys are built from one table in
`keys.py`, and the suite holds the two to each other. A key that works and is
listed nowhere is as much a defect as one that is listed and does nothing, and
neither is the sort of thing anyone notices until they go looking for a key
that is not there. The key `?` itself is a constant that the table, the
dispatch and the reminder line all take it from, so the line cannot come to
point at a key that is not the one that answers.

Like `s` and `l` it goes to stderr, so a run with stdout redirected into a file
answers on the terminal where the question was asked rather than dropping a
listing into the middle of the flows.

### What the keys do not do

`space` holds at most 2000 flows. Past that the oldest are dropped and the count
is reported when you resume. Pausing is for reading what is on screen, not for
recording. Decoding never stops, so the summary and the address tables are
unaffected by how long you pause.

`c` clears the datagram, flow, template and export-gap counters, the address
tables, the name resolution counters, and the runtime clock. It deliberately
leaves the learned templates alone, along with the sequence positions each
exporter has reached, and the sampling rates, which are facts about the
exporter rather than statistics. Resetting the sequence positions would make
every exporter look as though it had restarted.

`d` honours whatever `--size-scale-window` was set to, so re-ranging is over the
last N flows if a window was given and over the whole run otherwise. Turning it
off returns the scale to its previous fixed top rather than to the default. `m`
accepts the same `K`, `M`, `G`, `T` suffixes as `--size-scale-max`; escape
cancels, and anything unparseable leaves the scale as it was.

`h` and `f` both affect what gets looked up from that moment on. Switching to
`dns` or `all` from `off` starts the lookup threads, which a collector started
with `--resolve off` does not have. Toggling `f` empties the name cache, because
every name in it was already shortened or not on the way in.

Names appear as new flows arrive rather than all at once: rows already on screen
are not revisited, and an address that failed to resolve during an earlier `dns`
period stays uncached-as-missing for its 300 second negative TTL, so it may take
that long to try again. Switching back to `off` stops new lookups but leaves the
worker threads idling; they are daemon threads and end with the program.

### When the keys are off

Keys need a terminal on stdin. With the records on stdout, redirected into a
file, or run from systemd, key handling never starts and the collector behaves exactly as it
did before, with no reminder line and no terminal mode changes. The terminal is put
into cbreak mode, not raw, so `Ctrl-C` still interrupts, and it is restored on
exit alongside the scroll region the status bar and the sticky header share.

One consequence worth knowing: with keys live the socket wait drops from one
second to a quarter, so that a keypress on a silent network is answered
promptly rather than up to a second later.

---

## The web interface

`--web` mirrors the display into a browser. It is off unless you ask for it,
it binds loopback, and the URL it prints carries a token that nothing else
knows.

```bash
nettail --web
```

```
Listening for NetFlow/IPFIX on 0.0.0.0:2055
Hostname resolution: reverse DNS, mDNS, NetBIOS (sends probes to the LAN)
v9 and IPFIX exporters resend templates periodically. Data records before the
first template are counted as deferred.
Web interface: http://127.0.0.1:2056/t/QoYm2ZP4rD8xN1sVbTgKcW7eL9uHjX3f/
press q for a QR code of that URL
keys: the collector takes single keypresses; press ? to list them
```

Open that URL and you get the same flows, in the same colours, with the same
keys. The terminal keeps working throughout; this is a second view of one
collector rather than a second collector.

### Getting there from a phone

The URL carries a token, so it is not the sort of thing anyone wants to copy
off a screen by hand. Press `q` and the collector draws it as a QR code, with
the URL printed underneath in case the code is no use to you:

```
Web interface
█████████████████████████████████████████
█████████████████████████████████████████
████ ▄▄▄▄▄ █▄▀▀▄▄██▄ ▀  ██ ███ ▄▄▄▄▄ ████
████ █   █ ███▄█ ██▄ ▀██  ▀▀▄█ █   █ ████
████ █▄▄▄█ ██▄▀▄▀█▄  ▄ ▄█   ██ █▄▄▄█ ████
████▄▄▄▄▄▄▄█ █ ▀▄▀▄▀ █▄▀▄█▄▀▄█▄▄▄▄▄▄▄████
████  ▀  ▀▄▀▀ ▄▄▀ ██ ██▄▄ █ ▄▀▄█▀██▀▄████
████▄  █▄█▄▄▄▀  ▀ █ ▄▀█▀▄█▀ ▀▀▄ ▄ ▀█▄████
████ █▄▄ ▄▄ ▀▄█▄▄ ▀▀▄█▄▄▄▄▀▄█▄▄▄█ █▄▄████
████▄▄▀▀ ▀▄█▀██ ▄▄█ ▄▄█ █▄ ▀█▄▄▄ ▄▀█▀████
████ █▄█▄▀▄▀▄  ▀▀▀  █▀▀█▀███ ▀ █ ▄█  ████
████▄▄▄▀ ▄▄▄███▄▀█▀ █▄█▄▀▄█▄▄ ▄ ▀█▀▀ ████
████ ▀▄ ▀█▄ ▀█▄█▄▄  ▀▀▀ ▄██▀█ █▄▀▄▀▀█████
████ █    ▄▀▄ ██▄█ ▄▀ ▀███▀▄██▄▄▀▀ ▄▄████
████▄▄▄███▄▄ ▀ █▀▄▄█▀▀▄▄▀▄██ ▄▄▄ █▀ █████
████ ▄▄▄▄▄ ██  █▀▀   █▄ █▄▀▄ █▄█ █▀▀▀████
████ █   █ █ ▀█ ▄██▀█▀█▄ ▀█ ▄▄▄ ▄█▀▀▀████
████ █▄▄▄█ █▀▄ ▀▄ ▄▄▄▄█  ▄▄▀▄█▀▄ █▀  ████
████▄▄▄▄▄▄▄█▄▄▄▄█▄██▄███▄███▄████████████
█████████████████████████████████████████
█████████████████████████████████████████
http://127.0.0.1:2056/t/QoYm2ZP4rD8xN1sVbTgKcW7eL9uHjX3f/
```

The symbol is drawn out of half block characters, two rows of it to each row
of text, because a QR code is square and a terminal cell is not. Dark modules
come out as the window's background, which is right on a dark terminal and
inverted on a light one; scanners have coped with an inverted symbol for
years, and there is no way for a program to ask what colour the window is.

The symbol is 41 columns wide and 21 rows tall. With the heading over it and
the URL under it that is 24 rows in a window wide enough to print the URL on
one line, and more in a narrower one, where the URL wraps and is counted at
the rows it really takes. What it is measured against is the space between the
pinned header and the status bar rather than the whole window, and the window
it measures is the one this block is going to, which is stderr and need not be
the one the flows are going to. Anything smaller, or a stderr that is not a
window at all, gets the URL by itself: a code that has wrapped or scrolled is
not a degraded code, it is an unreadable one, and the URL underneath was the
point of it anyway.

The key does not cross to the browser. Its answer is drawn for a terminal and
written only there, and what it encodes is the address of the page a browser
is already looking at.

The encoder is in this repository rather than being a dependency. That is a
trade about what a dependency costs here: this program installs three pure
Python packages and nothing else, its suite has no dependencies at all, and
the container image pins every byte it installs by hash. A QR code is a
standard that was fixed in 2015 and does not move, so the code that makes one
is written once and then left alone. It handles versions 1 to 5 at error
correction level L, which is a URL of up to 106 bytes, and anything longer
gets the plain URL.

### What it shows

Everything the terminal shows, arriving as it arrives:

- **Flow rows**, in a table with the column header pinned to the top. The
  endpoint columns are wider than a terminal's, so a long hostname that would
  have been trimmed to an ellipsis is shown whole.
- **The banner**, including for a browser that connects an hour in. It travels
  in the greeting each stream opens with rather than being printed once and
  missed.
- **Decoder notices**, the running commentary about sampling and lost exports.
- **The traffic summary and the host list** when the `s` and `l` keys print
  them, and the exit summary when the collector stops.
- **A status footer** carrying what the terminal's status bar carries.

And two things the terminal does not show. Click a flow row and a dialog opens
with everything the collector knows about it; see [Clicking a
flow](#clicking-a-flow). And with a flow store, a second page searches the
flows the collector has kept; see [Searching the stored
flows](#searching-the-stored-flows).

### Clicking a flow

A row in the browser is clickable. Clicking one opens a large dialog holding
four things:

- **The flow**, spelled out. Both ends with their hostname, service name, which
  side of the boundary they are on and their country where one is known; which
  way it crossed, in words; its start and end as absolute local times; its
  duration, size and packet count both exactly and in the short form the table
  uses; its TCP flags as words rather than as `.A....S.`; why the exporter
  stopped counting it; and then every remaining field of the record under a
  label, including elements this build has no name for. It is a superset of
  what `--verbose` prints under a flow.
- **The datagram it arrived in**, which nothing else in the program shows: the
  exporter, the version, the observation domain, the export sequence number,
  the exporter's clock against this machine's, the size of the datagram and how
  many flows were in it, the sampling rate in force, and how many exports the
  sequence number says were missed before it.
- **Both endpoints**, each with when it was first and last seen by this
  collector, its flows, bytes and packets, how many addresses it has talked to,
  what share of everything seen it accounts for, and three tables: by protocol,
  by service, and its busiest peers.
- **The pair**, which is the conversation between the two ends whichever of
  them opened it, with its own protocol and service tables.

**"Received" and "sent" in an endpoint panel are read from that address**, not
from the edge of the network. An address received what was sent to it and sent
what it was the source of, so a public web server's panel says it sent what it
served. The traffic summary's external table is asked a different question
about the same bytes and calls that same traffic inbound; the two are not
disagreeing.

Each table shows its busiest twenty rows and says how many it left out.

The figures move on their own every five seconds, and **Refresh** asks for them
at once. `--web-detail-refresh` sets the interval and `--web-detail-refresh 0`
holds them still until Refresh is pressed. `Esc`, the backdrop and **Close**
all shut the dialog. Keys are not forwarded while it is open, so typing `x` in
it does not clear the table underneath.

The collector keeps the last four thousand flows each tab was sent, which is as
many rows as the page itself keeps. Clicking a row older than that says so, and
still shows the two endpoint panels and the pair, since those are kept for as
long as the run. Under `--resume` those panels and the last four thousand flows
sent to anybody are part of the session a restart keeps, so a row from before
the restart is answered after it as it was before. Without `--resume` a row
left over from before a restart says the flow has gone, and it is worth knowing
that it does: a bookmarked tab reconnects with the previous run's rows still on
the page, and none of them can be looked up in the run that replaced it.

A tab that went to the background and came back is a new watcher as far as the
collector is concerned. Its older rows stay clickable for as long as they are
among the last four thousand flows sent to anybody, which on a busy link under a
narrow filter may not be long.

It works under `--web-readonly`. Asking what a flow was changes nothing, and a
view served for watching is still a view worth reading properly.

The colour is the collector's too, and it is the same colour the rest of the
program uses: an address takes the colour of the side of the boundary it is
on, a hostname is green, a protocol is the colour of the PROTO column, a
service is split at its slash the way the traffic summary splits one, and a
figure is picked out against the units and short forms that restate it. Under
`--web-colour off` the dialog is plain along with everything else.

The terminal has no equivalent. Everything in the dialog is worked out,
written out and coloured by the collector, on the thread that owns the
figures, and the page lays out what it is handed without naming a single
field, flag or protocol of its own.

### Keys and buttons

The keys live in a drawer, shut by default so the flows have the window. Open
it with **Keys** in the top bar and every control is there as a labelled
button, in a grid, with the key it mirrors beside it. Press the key itself and
it does the same thing. The drawer remembers whether you left it open.

A button that mirrors a setting shows whether that setting is on, and it reads
that off the collector rather than tracking it locally, so a key pressed at the
terminal or in another browser moves this one too.

The buttons are built from the collector's own key table, so a key added to the
program appears in the browser without the page being touched. Four keys are
treated differently.

`esc` closes the program, which would end it for everybody, this terminal
included. That is not something that should arrive as a side effect of
mirroring a keyboard, so it does not cross at all: stop the collector where you
started it.

`q` does not cross either, for a duller reason: there would be nothing for it
to do. It draws the URL of this page as a QR code, for a terminal, on the
terminal, and a browser showing that page has the address in its own bar
already.

`k` is kept back for the same reason as `q`. It pins the terminal's column
header, and the browser's table has a head of its own that is always there, so
pressing it in a browser would move something no browser can see.

`?` has no button, for a reason of its own: it prints the list of keys, and the
drawer is that list, labelled and already in front of you. The key itself still
works. Press it and the listing appears among the flows, as it does at the
terminal, showing the keys a browser can press.

The `m` key asks for a value, which at a terminal means typing a line. In a
browser it prompts and sends the answer along with the key.

One key goes the other way. The down arrow works the **Follow** box, and it is
the browser's own: the page answers it without telling the collector, and the
terminal has nothing like it. It is in neither the drawer nor the `?` listing,
both of which are the collector's key table and nothing else. See
[Following the tail](#following-the-tail).

### While the tab is in the background

A tab you switch away from gives up its connection after about fifteen seconds,
and takes it back when you return. This is not tidiness. A hidden tab is
throttled and may be frozen outright, and while it is, the browser goes on
reading the connection and buffering what arrives with nothing running to
consume it. On a busy link that buffer grows until the tab is killed for
memory, which happens while you are not looking at it.

The delay before disconnecting means switching away and straight back costs
nothing. While the tab is parked the collector gets its watcher slot back.

Switching tabs is the easy case to notice and the mildest one. Minimising the
whole window is worse, for two reasons. A window that is not on screen can be
starved of time without ever being marked hidden, and the buffer is itself what
puts the tab under memory pressure, so the browser freezes it, and a frozen tab
no longer runs the timer that would have closed the connection. The buffering
that caused the freeze then outlives it.

So the page watches three things rather than one. It gives the connection up
when the tab is marked hidden, when the browser says it is about to freeze it,
and when its own clock shows it has not been run for ten seconds. Any of the
three is enough on its own, and whichever noticed, coming back works the same
way and reports the same count.

On return the page asks the collector for whatever it missed, and the flow
store is what makes that possible. The browser is replayed the rows the durable
history still has, plus everything accepted since, capped at four thousand
flows. The page appends them before the live stream resumes, so
it does not look like the tail jumped forward and then dropped back to the live
feed.

```
12,431 flows arrived while this tab was in the background. The page is
replaying the ones it still has and whatever has arrived since.
```

That figure is the collector's own count of flows that passed the display
filter, asked for on reconnection rather than counted by the page, which by
definition saw none of them. The totals in the status bar and the traffic
summary are unaffected: nothing was missed by the collector, only by the view.

### Durable flow history

nettail keeps a local SQLite file of the flows a browser was shown, one row per
flow with its ingest ID and enough facts to answer a later replay. It is on
unless `--flow-store off` says otherwise. It lives in a per-user data directory
rather than in the working tree, so a restart still has the history it had
before, and it is created readable only by the current user. The file is opened
in WAL mode so a reader elsewhere is never blocked by the writer.

A store that cannot be opened stops the run before anything is bound, with a
line naming the file and the two ways out: give `--flow-store` a path that can
be written, or turn it off. That applies to the default path as much as to one
you typed, so an account with no home directory needs somewhere to put it. The
unit and the image both arrange that, in `/var/lib/nettail`; see
[Running as a service](#running-as-a-service) and
[Running in Docker](#running-in-docker).

The store is kept for a limited time. `--flow-retention-days` sets the window,
`--flow-prune-every` decides how often old rows are dropped, and
`--flow-commit-every` decides how often buffered writes are flushed to disk.
That means a tab that went to the background can still ask for the rows it
missed, and the [search page](#searching-the-stored-flows) has something to
search, without the process having to keep every flow it ever saw in memory.

A flow an exporter sent with only its post-NAT addresses, and no address from
before translation, used to be stored with no address to search by. That is
put right for flows stored from the release with the search page on, but one
stored before it cannot be found by address, only by a search that names
none.

### Resuming a session

A collector run as a service or in a container is restarted for reasons that
have nothing to do with the network it watches: an image pulled, a host
rebooted, an upgrade. The flows already survive that, in the store. With
`--resume` the rest of the session does too. It is saved in the same file and
picked up at the next start:

- the statistics: the status bar's figures, every table in the traffic
  summary, and the endpoint and pair figures the details dialog shows;
- the templates exporters have sent, so v9 and IPFIX records are read from the
  first datagram after the restart rather than counted as deferred until the
  exporter next resends;
- the sampling rates exporters have advertised, so they are not reported again
  as news. These and the templates are what an exporter says about itself,
  and one rebooted or upgraded while the collector was down may say something
  else under the same template IDs, so after half an hour down both are left
  to be learned again, as they would be without `--resume`;
- what the keys have set, from a terminal or a browser;
- the last four thousand flows sent to a browser, so rows from before the
  restart are still answered when clicked;
- the run time, as time spent watching. The time the collector was down is
  not counted, so an average over the session is not diluted by it.

A browser left open across the restart waits for the collector to come back,
however long that takes, and reconnects to the same view: the rows it had stay
where they were, the flows that arrived after it lost its connection are
replayed from the store, and the figures carry on from where they stopped. It
writes one line where the restart happened, because flows an exporter sent
while nothing was listening never arrived anywhere:

```
The collector was restarted and carried on its session where it stopped. Flows
sent to it while it was down never arrived, so they are not here or in its
figures.
```

That needs the address the tab holds to still work, and the token is in it. A
token made up for the run is made up again at the next, so give the collector
one with `NETTAIL_WEB_TOKEN` or `--web-token`; a run with `--resume` and no
token of its own says at startup that a browser's URL will not survive a
restart. A tab that meets a collector with a different token says so, once,
and goes on asking every thirty seconds rather than stopping: a reverse proxy
answering for a container that is restarting looks the same from the page, and
in that case it reconnects by itself when the collector is back.

A setting the command line or the settings file has changed since the last run
is not overridden by a key pressed before the restart. Each setting is saved
with the value the run started with, and the key's value is put back only when
this run started with the same. So a key pressed in a browser survives a
`docker restart`, and an edit to the compose file that changes the same setting
wins.

Some things are not kept. Pause is an act and not a setting, and the flows it
was holding go with the process; they are in the store, and a tab is replayed
them. The cache of host names is filled again within a lookup's timeout, so
the rows a reconnecting tab is replayed show addresses where the live rows
after them show names, and the `l` key's list of local hosts starts again. The
position of each exporter's sequence numbers is learned again, so exports sent
while the collector was down are not reported as lost on the network. And the
exit summary goes to the terminal or the log only, not to the browser, since
the session is not over.

The session is saved when the collector stops cleanly, which `docker stop`,
`docker restart` and `systemctl restart` all do, and every `--resume-every`
seconds while it runs, which is what a crash or a hard kill can lose. A save
pauses the collector for as long as it takes: milliseconds on a home network,
and about two seconds with fifty thousand addresses and pairs, which is where
their tables are capped, so a save that took long puts the next one further
off. A save with nothing new since the last, on a quiet network, is skipped. A
session that cannot be read, from another build or a damaged file, is met with
a line saying so and a new session, never with a run that refuses to start.
Nor is a session picked up when the store holds flows that arrived well after
it was last due to be saved, which is what a run that was not keeping it,
such as an image rolled back to an earlier release, leaves behind: its figures
would come back without that run's flows in them.

`--resume` is off unless asked for, because a run at a terminal that is stopped
and started again is usually meant to start afresh. The image, the compose file
and the installer all turn it on. A run with a store that is not asked to
resume lets a saved session go, and says so, so that leaving the flag out
means starting afresh for good rather than until the flag comes back. With
`--flow-store off` there is nowhere to keep a session, and `--resume` says so
at startup and the run goes on without one.

### Scrolling back in time

With a flow store, the page does not end where its history begins. Scroll
to the top of the table and it asks the collector for the flows that came
before the oldest row it holds, and puts them on above, five hundred at a time,
with the view held still while they arrive. Keep scrolling and it keeps asking,
until a line says you have reached the start of what the collector has stored.

A [filter](#filtering-new-flows) applies to what is fetched: with one in force,
only the older flows that match it are sent, the collector doing the matching
exactly as it does for new ones. The rows already on the page are left as they
were, so above the filter's line there may be unfiltered rows from before it
and, above those, filtered rows from the store.

Scrolling fires nothing when the table is shorter than the window, so a wheel
turned up at the top asks as well, and so does unticking **Follow**, which is
the way that works on a phone.

While you are up in the history, new flows still arrive at the bottom, and the
page still keeps at most a few thousand rows. It keeps the ones you are reading
and drops the newest instead, and when you come back to the tail, by scrolling
there or by ticking **Follow**, a line says how many arrived meanwhile and the
collector sends them again, in the same way it sends a tab what it missed while
in the background, and with the same cap of four thousand.

An older row opens the [details dialog](#clicking-a-flow) like any other. The
collector keeps the record and the datagram only for the last few thousand
flows it sent live, so a row fetched from the store is answered with the
statistics for its two ends and for the pair, which are what the dialog shows
for any flow the collector no longer holds.

### Searching the stored flows

With a flow store, the top bar has a **Search** link, and it opens a second
page in a tab of its own, at the same address with `search` on the end. The
live tab goes on following the flows meanwhile. The search page looks through
every flow the store still holds, by any of these:

- **Source**, the address a flow came from
- **Destination**, the address it went to
- **Port**, either end's port, from 0 to 65535
- **From** and **To**, the timeframe it arrived in

A box left empty matches anything. Answers come five hundred rows at a time,
newest first unless **Order** says oldest first, with a line naming the day at
the top of a search and wherever the day changes from one row to the next.

**Each address box is held to its own side.** An address in Source finds the
flows it sent and not the ones sent to it, and Destination is the other way
round. To see a conversation in both directions, search for it twice with the
two addresses swapped; to see everything one address did, search for it once
in each box. The port is the one box that matches either end, so `53` finds
the queries and the answers both. An address may be written any way that is
legal, so `2001:DB8::0001` finds what the store holds as `2001:db8::1`, and
spaces pasted round it are ignored. It is matched whole: there is no search by
prefix or by range.

**The timeframe is the collector's clock.** The boxes are read in the time zone
of the machine the collector runs on, which need not be the browser's, and the
page says which beside them, as `collector time, UTC+01:00` or whatever the
offset is. A From is the start of the minute it names and a To runs to the end
of the minute it names, so the same minute in both boxes is that one minute,
and a To of the current minute takes in the flows still arriving in it. An
empty From is the first stored flow and an empty To is now. **last hour**,
**last day** and **everything** fill the timeframe in for you: a new search
writes the From it searched from back into its box, and writes a To back only
when you typed one, so a To left empty stays empty and goes on meaning now.
The page opens on the last hour, and a search from the boxes later still runs
up to the moment it is made.

**A row can sit just outside its timeframe.** The timeframe is matched on when
a flow arrived at the collector. The TIME a row shows is when the flow started,
exactly as its live row showed it, and an exporter sends a flow only once it
has ended or been running long enough to report, so the TIME is earlier. A
flow that started at 13:58 and arrived at 14:01 is found by a search from
14:00 and shows 13:58. The rows are in the order they arrived, too, so the
TIME column can step back from one row to the next.

**Names are the ones the flow had.** A searched row shows the hostname the
collector knew for each address when the flow arrived, which the store keeps
with it, and nothing is looked up to draw it: what an address answers to today
is not what it answered to then. A flow stored before its name was known, or by
a release that kept no names, shows its address. So does a flow an exporter sent
with only its post-NAT addresses, if it was stored before the release with the
search page: releases before it kept no names for those. The keys still decide
how a row is drawn, so `n` puts names in place of addresses here as on the live
page, and `p` and `v` add their lines under a row. The flags are the exception
to all of that: they come from whatever country database the collector has
loaded now, and any credit that database is owed sits at the foot of the page.

**A search is a moment behind, and no further back than the store.** The
collector writes flows to the store in batches, every `--flow-commit-every`
seconds and once a second by default, and a search reads only what has been
written, so the last second or so of flows may not be found yet. Nor does it
reach past `--flow-retention-days`, and it finds only what the store kept,
which is the flows the collector showed: under `--external-only`, a flow
between two machines on this network was never stored.

**A slow search stops and can be carried on.** A search walks the store for
five seconds at most. One that runs out of time says how far it got and offers
**Keep searching**; one that fills its page offers **Older** or **Newer**,
whichever way the order runs; and one that found everything says so. Carried
on, a search counts on from the rows already shown and puts the next ones
under them. Here are the lines four pages of one search ended with, newest
first, each with the button it offered:

```
500 flows shown, the oldest at 09:12:44.031.    [Older]
1,000 flows shown, the oldest at 08:57:03.418.    [Older]
1,204 flows so far. Searched back to those that arrived by 08:41 on 17 December.    [Keep searching]
1,377 flows. That is every match.
```

Carrying on searches the same timeframe the first page did, so a search of
the last hour does not move on with the clock between pages. A new search
empties the table.

Only one search runs at a time, from every browser watching the collector
together, and a second is told `Another search is running. Try again in a
moment.` The search page holds no connection open, so it is not one of the
four browsers the live view allows. It works under `--web-readonly`, since
reading what was stored changes nothing the collector is doing. A search the
collector refuses says why in the line under the table, in the collector's own
words, such as `an address is one IPv4 or IPv6 address`. A searched row cannot
be clicked: the [details dialog](#clicking-a-flow) answers about the flows the
collector sent a tab live, and a searched row was never one of those.

It needs the store. Under `--flow-store off` there is nothing to search, the
link does not appear, and the page's address answers `this collector keeps no
flow history`.

### Following the tail

**Follow**, beside the connection indicator, decides whether new flows pull the
view down with them. It is on to start with. Scroll up and it clears itself, so
you can read something without wrestling the page for it; scroll back to the
bottom and it fills again.

The down arrow key toggles it, from anywhere on the page but the filter box,
which saves reaching for the box every time something worth reading goes past.
Typed into the filter box, the arrow stays there and only moves the cursor. It
is the one key the page answers by itself. Following the tail is this tab's
business rather than the collector's, so nothing about the press leaves the
browser, and two windows watching one run scroll independently.

The page takes the key rather than leaving it to the browser, so wherever a
browser would have answered it by scrolling the flows down a line, it no longer
does. It has to be that way round. At the bottom of the table that scroll lands
where it started, and the box is set from the scroll position, so the tick the
keypress had just taken off would go straight back on. Every other way of
moving the view is untouched, and moving it off the bottom clears the box as it
always did.

It does nothing while a flow dialog is open. The dialog is what you are looking
at, the arrow scrolls what is in it, and Follow is not worth working from
behind one.

The terminal has no equivalent, which is why the key is in neither the drawer
nor the `?` listing. A console cannot hold its view still without holding the
flows back, and holding the flows back is what `space` already does. The key
reader also swallows the arrow keys on purpose, so that a cursor key is never
mistaken for the escape that closes the program.

If it was on when you switched away from the tab, returning puts you back at
the bottom straight away rather than leaving you where you were until the next
flow arrives to carry you there.

`--web-readonly` serves the display and accepts nothing back, which is the
setting for a session left up on a machine other people use. The down arrow
goes on working there, since it never reaches the collector and so there is
nothing for a readonly one to refuse.

### Filtering new flows

The box beside **Keys** narrows what the page shows from now on. Type one term
and press Enter, or click away from the box, and a flow that arrives after that
is shown only when the term is exactly one of these:

- either end's address
- either end's port
- the service name either port has, such as `https`
- the hostname either address answered to, when it answered to one

Case does not matter and everything else does: the match is against the whole
value, so `443` finds port 443 and `44` does not. An IPv6 address is matched
without the brackets and the port the row writes around it. A hostname counts
only if the name was known when the flow arrived, since that is when its row
was drawn.

It works forwards only. Rows already on the page stay exactly as they were, and
a line goes into the table when a filter is applied or cleared, so you can see
where the narrowing starts. Emptying the box shows every new flow again
straight away, without waiting for Enter, and that includes emptying it with
the clear button or the Escape key where a browser gives the box either.

The filter belongs to the tab. The terminal is unaffected, two tabs on one run
can filter differently, and it works under `--web-readonly`, since it changes
what one browser is sent and nothing the collector is doing. It survives the
tab going to the background and coming back, and is not remembered across a
reload.

The collector does the matching rather than the page, so a filtered tab is
never sent the flows it would have thrown away. That is what keeps the
[details dialog](#clicking-a-flow) working under a filter: the collector keeps
the last four thousand flows each tab was sent, not the last four thousand it
published, so flows a filter hid cannot push out the ones still on the page.
The same matching decides what a [scroll back in time](#scrolling-back-in-time)
fetches from the store.

### What it is safe to do with

What this serves is a live map of which machines on your network talked to
which, with hostnames attached, and the control route can switch hostname
resolution to active mDNS and NetBIOS probing. Treat the URL as a password.

- It binds `127.0.0.1`. Only this machine can reach it.
- The URL carries a random token. Without it every request is a 404.
- The `Host` header is checked on every request, which is what stops a web page
  you happen to have open from reaching it by rebinding a name to `127.0.0.1`.
  Under this bind the view answers to its address, to `localhost`, and to no
  other name unless `--web-host` or `--web-url` gave it.
- The page loads nothing from anywhere and is served under a content security
  policy that names the hashes of its own script and style.
- Hostnames off the wire are shown as text and never as markup, which matters
  because a hostname is whatever some machine on your network answered.

`--web-bind` will put it on another address, and the collector says plainly
what that means when you do:

```
the web interface is bound to 0.0.0.0, not to loopback. Anyone who can reach
that address and guess nothing worse than the token can read which machines on
this network talked to which, and the hostnames behind them. This is plain
HTTP, so the token in the URL travels in the clear and so does everything it
fetches.
```

Put it on another address and it answers to any name, so opening it from the
next machine by this one's name works as you would expect. The `Host` check
keeps checking the port and stops comparing names, because rebinding is an
attack on what only loopback can reach: on a LAN address the view is reachable
directly and the token is what guards it. Jupyter, Syncthing and Ollama each
settled on the same rule. `--web-host` then narrows it, to the names given and
the address a connection arrived on:

```
nettail --web --web-bind 0.0.0.0 --web-host z2m
```

Under the loopback default the same flag adds a name beside `localhost`. It
may be repeated, and the URL printed at startup uses the first one unless
`--web-url` gave the address. Under a wildcard bind with no name the printed
URL says `127.0.0.1`, and the banner says to put this machine's address or
name in its place from elsewhere.

There is no TLS and no login. If you want it reachable from elsewhere, put it
behind something that provides both, and bind it to loopback so that thing is
the only way in.

### Behind a reverse proxy

A proxy that terminates TLS changes two things the view checks. The browser
names the proxy's address in its `Host` header, usually with no port, and its
`Origin` says `https`. Left to itself the view refuses the first with the same
404 a wrong token gets and the second with a 403 on every key press, so the
page either never loads or loads and takes no keys. `--web-url` tells it the
address the browser opens:

```
nettail --web --web-url https://flows.example.com
```

The view then answers to that name with no port or with the URL's own, takes
the page's requests from exactly that origin (key presses, row clicks,
filters, scrolling back and searches alike), and prints that address with the
token on the end. The name narrows the view as `--web-host` does, so under a
routable `--web-bind` it answers to its own address and that name rather than
to any name at all. Nothing from an `X-Forwarded-` header is read: anybody who
can reach the port directly can send one.

The proxy has to serve the view from the root of a name of its own, since the
routes start at `/t/`, and has to pass the event stream through unbuffered.
The view asks nginx for that itself with `X-Accel-Buffering`, and sends a
heartbeat every fifteen seconds, inside the read timeout any proxy is likely
to have. No websocket support is needed.

In Nginx Proxy Manager that is a proxy host for the name, forwarding over
`http` to the address and port the view is bound to, with a certificate on
the SSL tab and nothing on the Advanced tab. The forward address has to be one
the proxy's container can reach. Under the compose file's host networking the
default `127.0.0.1` is the host's loopback, which a proxy in a container of
its own cannot reach, so bind the view to the gateway of the proxy's Docker
network instead and forward to that:

```
docker network inspect <proxy-network> -f '{{(index .IPAM.Config 0).Gateway}}'
```

Under host networking that gateway is an address of the host itself, and
nothing is published in front of it. Every container on the host can reach it,
whichever network it is on, and so can any machine with a route to it; the
token is the only guard, and the hop from the proxy is plain HTTP. The
collector says as much at startup. A proxy running on the host itself, or with
host networking of its own, can reach `127.0.0.1` and needs none of this.

The token is in the URL, so pin it with `NETTAIL_WEB_TOKEN` or a restart
prints an address the bookmark no longer matches.

### With `--json`

The two work together, and it is a genuinely useful pairing:

```bash
nettail --json --web > flows.jsonl
```

stdout stays machine-readable while a browser gets the human view. Two things
follow from that.

Records on stdout turn the local keyboard off, so the browser becomes the
only place keys can be pressed. And `pause` holds the browser view only:
stdout is the part of the interface meant to be parsed, so it keeps flowing
rather than gaining holds and drops that a consumer would have to cope with.

Naming a file instead is the other way round, and wants no redirect at all:

```bash
nettail --json flows.jsonl --web
```

The terminal keeps its table and its keys, the browser keeps everything it
had, and the records go to the file. `pause` there holds both views and
leaves the file flowing, for the same reason it left stdout flowing.

Colour needs no flag there. `--colour` is about this terminal, and a
redirected stdout still turns it off, but the browser has its own switch and
it is on: a reader with a browser open is a colour-capable one whatever became
of stdout. `--web-colour off` is how a run says otherwise.

### Limits

- Four browsers at once. Each holds a connection open for as long as its tab
  is, and the cap is what stops that being unbounded. The search page holds
  none and is not counted.
- One search at a time, from every browser together, five hundred rows to a
  page, and five seconds of walking the store before a search stops to say how
  far it got.
- A browser that falls a long way behind has the oldest events dropped and is
  told how many, rather than being shown a gap that looks like continuity.
- The page keeps the last few thousand rows and trims the rest, saying so when
  it does. A tab left open on a busy link would otherwise become unusable.
- The collector keeps the last four thousand flows each browser was sent, to be
  asked about, matching what the page itself keeps. An older row is still
  clickable and says the flow itself has gone.
- IPv4 only, matching the collector socket.
- The page fetches one thing besides itself, `flags.woff2`, and only when
  there are country flags on it to draw. Besides the stream it asks the
  collector questions only when the reader does something, a click on a flow,
  a filter, a scroll back, a key, and once when a stream is refused, to tell a
  collector that is restarting from one with another token. Everything else it
  needs is inside it, and it reaches for nothing off this machine at all. The
  search page is the same: it fetches the same font on the same terms, and
  asks the collector something only when a search is made, the one it opens
  with included.

---

## The traffic summary

Runtime is reported as `hh:mm:ss`, and the hours are not wrapped at a day: a
collector left running for a week says `170:24:03` rather than starting again
at midnight. The status bar quotes the same clock in its `up` field, without
the leading hours until there are some.

Printed on the way out, and on demand with the `s` key. It describes every flow
that was decoded, whether or not it was displayed, so `--external-only` narrows
the screen without narrowing the report.

```
Summary
  runtime            01:00:00
  datagrams received 61
  bytes received     40.0K
  flows decoded      6
  templates learned  3
  option records     2

Protocols
                      bytes    flows    packets       in/out
  TCP                 26.1M        4      21.5k       0B/6.0M
  UDP                  9.6K        2         82       0B/9.6K

Services
                      bytes    flows       in/out
  445/microsoft-ds    20.0M        1       0B/0B
  443/https            5.2M        2       0B/5.2M
  22/ssh             878.9K        1       0B/878.9K
  53/domain            9.6K        2       0B/9.6K

Busiest 5 pairs by volume
  192.168.1.13            <-> 192.168.1.20                       20.0M
  192.168.1.10   (laptop) <-> 93.184.216.34                       5.2M
  140.82.121.4            <-> 192.168.1.12   (buildbox)         878.9K

Busiest 5 pairs by packets
  140.82.121.4            <-> 192.168.1.12   (buildbox)          17.0k
  192.168.1.10   (laptop) <-> 93.184.216.34                       4.1k
  192.168.1.13            <-> 192.168.1.20                         400

Longest 5 flows
    1h00m  TCP    192.168.1.12:51004   (buildbox) -> 140.82.121.4:22          878.9K
     8.0s  TCP    192.168.1.13:51005              -> 192.168.1.20:445          20.0M
     3.0s  TCP    192.168.1.10:51000   (laptop)   -> 93.184.216.34:443          5.1M

External traffic
  total              6.1M
  inbound            0B
  outbound           6.1M
  flows              5
  minimum link speed 14.4 Mbps
  concurrent demand  14.6 Mbps  if every flow sent evenly

Name resolution
  names found        4 (dns 1, mdns 2, netbios 1)
  unresolved         2

Top external addresses by bytes
                                                        bytes       in/out
  93.184.216.34                                          5.2M       0B/5.2M
  140.82.121.4                                         878.9K       0B/878.9K
  9.9.9.9                                                4.9K       0B/4.9K

Top internal addresses by bytes
                                                        bytes       in/out
  192.168.1.13                                          20.0M       0B/20.0M
  192.168.1.20                                          20.0M    20.0M/0B
  192.168.1.10   (laptop)                                5.2M       0B/5.2M
  192.168.1.12   (buildbox)                            878.9K       0B/878.9K
```

**Protocols and services.** A flow is filed under whichever of its two ports has
a name, destination first, since that is the one being connected to in the
ordinary case. The number is always shown even when the name is known, as in
`443/https` or `53/domain`, because a name is a convention and the number is the
fact, and the number is what you reach for when writing a firewall rule or
searching a capture. Two ephemeral ports have no name between them, so those
read `51002/tcp`, and a flow with no ports at all is filed under its protocol.

Both tables carry the same `in/out` column the address tables do, and the words
mean what they mean everywhere else here: in is what entered this network and
out is what left it. A protocol has no side of the edge to be read from, though,
so its two halves are only what crossed: a flow that stayed inside this network
crossed nothing and is in neither of them. That is why `445/microsoft-ds` above
reads `0B/0B` beside a total of 20.0M, which is the useful thing about the
column rather than a gap in it. Twenty megabytes of SMB that never left the
building looks exactly like twenty megabytes that did, until this column, and
subtracting the two halves from the total is how much stayed inside. Exactly
so in the sample above, and in most reports: the one thing that spoils the
arithmetic is a flow between two public addresses, which touched the edge
coming and going, is counted in both halves, and so comes off twice.

**Pairs.** Every table that names an address shows its hostname beside it where
one is known, so `192.168.1.10   (laptop) <-> 93.184.216.34`. Within a column
every name opens three spaces past the widest named address in it, so the
brackets line up down the table rather than trailing each address by one, and
the first address of every row is drawn at one width for the whole table, so
the arrows fall in a column too rather than wherever the address in front of
them happened to stop. Each address column is drawn as wide as its rows need,
and no narrower than the width shown here, up to what the terminal has room
for: a name is shown whole wherever it fits, and only a row that would wrap is
trimmed with `...` instead. Without a terminal to measure, in a file or in the
browser's copy from a detached run, a row may run to 120 columns before that
happens.

Direction is collapsed: a conversation is one row whichever end
opened it. Both tables are over every flow, internal ones included, which is
usually what you want when the question is "what is talking to what".

Only the busiest handful is ever reported, so the tables do not hold every
conversation a long run has ever seen: past 50,000 distinct pairs, addresses or
services the rarest are dropped and the report says how many. What survives is
whatever ranks highest by either measure, so the rows shown are unaffected.

**Longest flows** are ranked by the duration the exporter reported. A flow with
no usable start and end is not in the running, which mostly means v5 exporters
with a wrapped uptime counter.

**External traffic** means every flow with at least one public endpoint, the
same definition `--external-only` uses, down to the same code: the display, the
filter and the summary all ask one helper where a flow's two ends are, so an
exporter that reports only post-NAT addresses is treated the same way by all
three. Inbound is what arrived from a public address and outbound is what left
for one; a flow between two public addresses is counted in both directions
rather than assigned to one.

**Top addresses** come as two tables, one for each side of the network edge:
the busiest public addresses, then the busiest private ones. Each total is
split by direction in the `in/out` column beside it, and the words mean what
they mean under **External traffic**: in is what entered this network and out
is what left it, whichever end the address is on. So a public address is read
by what came from it and what went to it, and a private one by what it
received and what it sent, and the two halves of an internal conversation show
the same bytes from opposite sides, as `192.168.1.13` and `192.168.1.20` do
above. Multicast destinations are left out of the internal table, since an
mDNS group at the top of a list of machines is not a machine, and so are the
reserved ranges, which is where the limited broadcast `255.255.255.255` falls.
A subnet broadcast such as `192.168.1.255` stays in and can rank high on a
chatty LAN: it is private like any other address, and nothing in a flow record
says what prefix length the network uses, so no collector can tell it apart
from a machine.

### Minimum link speed, and concurrent demand

The last two lines are the interesting ones, and the easiest to misread. They
answer different questions and only one of them is a bound.

**Minimum link speed** is a floor in the strict sense: the link cannot have been
slower. Two things are true without assuming anything about how a flow spread
its bytes. First, a flow delivered all of its bytes inside its own lifetime, so
the link reached at least that flow's average at some instant within it. Second,
flows that began *and* ended inside the same second delivered all of their bytes
during that second, so those add up. The larger of the two is reported.

**Concurrent demand** is an estimate, not a bound. Every external flow is
spread evenly across its own lifetime and the rates are laid on a timeline; the
tallest point is the answer. It describes the shape of the traffic and is
usually the more interesting number, but it cannot be claimed as a minimum:
two flows whose lifetimes overlap need not have been sending at the same
instant. A flow of 1000 bytes across `[0s, 10s]` and another across `[9s, 19s]`
look like 1.6 kbps of overlap, yet each could have been sent in its own nine
second half, needing only 889 bps and never overlapping at all.

Neither number is a speed test. Real traffic is burstier than an even spread, so
the true peak is higher than both, often much higher for short flows. A quiet
network produces small numbers because nothing demanded more, not because the
link cannot do more.

Flows with no duration contribute to neither, since they say nothing about how
long anything took; if none of the flows were timed, the line says so rather
than claiming zero. On a very busy run the concurrent estimate is built from the
first 50,000 timed external flows and says so. The floor is unaffected by that
cap.

### Colour

Nothing in the report is left in the terminal's plain text, because a wall of
white is the hardest thing on the page to read. Every element says what it is:

| Element | Colour |
| --- | --- |
| Section headings | bold blue |
| Labels, column headers, notes, punctuation | grey |
| Counts: flows, packets, datagrams, durations | cyan |
| Byte figures | the size ramp, see below |
| A public address | cyan |
| An address on this network | blue |
| The arrow between two addresses | magenta |
| A hostname | green |
| A port number | cyan, its service name green |
| Protocols | the colours they have in the flow display |
| Warnings and losses | yellow and red, as elsewhere |

The addresses follow the distinction the flow display already draws, so a row
tells you at a glance which end of a conversation is out on the internet. The
arrow between them is punctuation rather than data, and gets a colour of its
own so it does not read as part of either address.

Byte figures are painted along the same cool-to-hot ramp the BYTES column uses,
but ranged differently. The flow display needs a scale that means the same thing
from one line to the next, so it uses a fixed or slowly moving top. A report is
read all at once, and the useful question is which of these figures is large
compared with the others in front of you, so the ramp is stretched over exactly
the values being printed, smallest to largest, and a figure's colour places it
among its neighbours rather than against any absolute idea of large. Only the
rows actually shown are ranged over, so the smallest figure on screen is the one
at the cold end even where rarer ones were counted but not printed.

Nothing is always the cold end: a zero sits at the bottom of the ramp, and a
report whose every figure is zero is painted entirely cold, which is what a run
that carried nothing should look like. Equal figures share the middle of the
ramp only when there is something there to be equal about. Counts of flows and
packets are left alone; the ramp is about volume.

On a terminal with `--no-color`, with `NO_COLOR` set, or with stdout
redirected, the report arrives with no escapes at all. A browser watching the
same run still gets the coloured one, because the colour is taken out on the
way to the reader that refused it rather than never painted.

---

## Output format

```
TIME         EXPORTER        PROTO  SOURCE                                     DESTINATION                                 PKTS    BYTES     DUR  FLAGS
13:40:03.000 10.0.0.1        TCP    192.168.1.42:51234 (macbook-pro)         ↑ 140.82.114.4:443/https (github)               23     4.1K   4.90s  ...AP.SF
13:40:03.000 10.0.0.1        UDP    192.168.1.77:5353/mdns (hue)             ⇄ 224.0.0.251:5353/mdns                          2     180B   4.90s
13:39:56.103 10.0.0.1        TCP    10.0.1.5:44321 (nas)                     ↑ 104.244.42.1:443/https (twitter-edge)        412    57.5K  12.50s  ...AP...
13:40:08.453 10.0.0.1        TCP    1.1.1.1:853/domain-s                     ↓ 10.0.1.5:39012 (nas)                           4     320B   0.15s  ......S.
```

| Column | Meaning |
| --- | --- |
| `TIME` | Flow **start** time in local time, to the millisecond. Not the time the record was received |
| `EXPORTER` | Source address of the device that sent the flow record |
| `PROTO` | IP protocol name, or the raw number for anything uncommon |
| `SOURCE` / `DESTINATION` | `ip:port/service (hostname)`, e.g. `104.18.32.7:443/https (cloudflare)`. The well known service name follows the port it describes; parentheses always hold the resolved hostname. Either annotation is omitted when unknown, and the service is dropped before the hostname when the column is tight. The `n` key shows the name in place of the address instead |
| (unnamed) | Which way the flow crossed the boundary: `↓` in from the internet, `↑` out to it, `⇄` between two addresses on this network. See below |
| `PKTS` | Packet count, abbreviated above 1000 |
| `BYTES` | Byte count, abbreviated with binary units |
| `DUR` | Flow duration in seconds |
| `FLAGS` | Union of TCP flags seen during the flow. Blank for non-TCP |

### Which way it went

The unnamed column between the two endpoints says which side of the router each
end sat on, which is usually the first thing worth knowing about a row.

| Arrow | Meaning |
| --- | --- |
| `↓` | A public address to a local one: something arriving from the internet |
| `↑` | A local address to a public one: something leaving for the internet |
| `⇄` | Both ends local: a conversation that never left the network |
| blank | Neither, or not enough to say: two public addresses, or an end that could not be read |

This is the way round your router's own dashboard draws it, where a download
points down, and the way round a network diagram is drawn, with the internet
above and everything here below it. Read the arrow as pointing at where the
flow went: `↑` is something heading out, `↓` is something coming down off the
internet to a machine here.

Multicast and link-local addresses count as local. A flow to `224.0.0.251` never
went near the internet whatever else is true of the address, and the arrow is
only ever about which side of the boundary each end was on. Anything that fits
none of the three gets a blank rather than a guess: an arrow pointing the wrong
way would be worse than no arrow.

Both internet arrows are drawn in the same colour as a public address elsewhere
in the display, and the local one is dimmed, so a screen of `⇄` stays quiet and
an `↑` or `↓` stands out of it.

The local mark is a stacked pair rather than a single `↔` for a practical
reason. One left-right arrow has to fit two heads and a shaft across a single
cell, and a console that gives it no more width than a letter renders it as a
smudge. Stacking two arrows spreads the same detail down the cell instead,
where there is room, which is why `↑` and `↓` read cleanly at any width, and
why `⇄` does too.

### Service names

The name after a port, `443/https` and `5353/mdns`, comes from the system
services database: `/etc/services` on Linux and macOS, `services` under
`System32\drivers\etc` on Windows. Those files are not the same from one
machine to the next. A Linux box names port 5353 and a Windows box does not, so
the same capture reads `5353/mdns` on one and a bare `5353` on the other, which
is a poor thing for a column whose whole job is to say what a port is.

So a short list ships beside the program, in `nettail/supplemental-services`,
and is consulted when the system database has nothing to say and only then. A
machine that already names a port keeps its own answer, and the list can only
ever fill a gap. It holds mDNS, LLMNR, SSDP, DNS over TLS, CoAP, MQTT and the
NetBIOS trio, in the format `/etc/services` uses:

```
mdns            5353/udp     # multicast DNS, what Apple and Linux answer to
llmnr           5355/udp     # link-local name resolution, Windows' own
```

Edit it to add your own. A line that cannot be read is skipped rather than
treated as an error, so a typo costs one name and not the whole file. Ports at
or above 49152 are never looked up in it, for the same reason the system
database is not asked about them: that range is ephemeral, and a name there
would describe whichever port the kernel handed a client rather than a service.

`--no-supplemental-services` ignores the list entirely and leaves the system
database as the only source. If the file has been deleted or cannot be read,
the collector says so once at startup and carries on with the system database,
which costs a handful of ports their names and nothing else.

A file that opens but yields no entries at all is reported the same way, and is
the case the message really exists for: one unreadable line goes quietly, but a
file where every line fails that way has lost the whole list while looking from
the outside exactly like one that worked. Saving it as UTF-16 rather than UTF-8
does that to every line at once, so save it as UTF-8.

### TCP flag string

Eight fixed positions, high bit to low bit. A dot means the flag was not set.

```
C E U A P R S F
│ │ │ │ │ │ │ └── FIN
│ │ │ │ │ │ └──── SYN
│ │ │ │ │ └────── RST
│ │ │ │ └──────── PSH
│ │ │ └────────── ACK
│ │ └──────────── URG
│ └────────────── ECE
└──────────────── CWR
```

`...AP.SF` is a complete, normally closed connection. `......S.` on its own with a
low packet count is a connection attempt that never completed, which is what a port
scan or a dead C2 server looks like.

### Colour

| Element | Colour |
| --- | --- |
| Destination is a public IP | cyan |
| Destination is private | dim |
| Destination is multicast | grey |
| TCP / UDP / ICMP | green / yellow / magenta |
| Flow size (BYTES column) | muted blue through green to dusty red, see below |

### Size colour scale

The BYTES column is tinted along a cool-to-hot ramp so flow size reads at a
glance: slate blue for the smallest flows, through teal and green, into khaki,
sand and a dusty red at the top of the scale.

Every step is picked from the muted part of the 256-colour cube, none at full
saturation, none with a channel turned off or pushed to the top. The rest of
the output is drawn in the terminal's own sixteen colours, which take their
tone from whatever theme is in use, and a ramp of primaries beside them looks
like something that wandered in from another program. These carry the same
weight: enough separation to rank a column at a glance, without any one figure
shouting. The same ramp does both jobs, so the live display and the report
agree.

Byte counts span several orders of magnitude, so position on the ramp is
**logarithmic**: each step is a constant multiple of bytes, not a constant
number of them. The bottom of the ramp is fixed at 64 bytes, below the size of
a bare ACK, so the interesting range is not squashed into the top few colours.
Anything at or above the top of the scale is red; nothing overflows.

With the default 100K top:

| Flow size | Colour |
| --- | --- |
| up to 64B | blue |
| 256B | sky blue |
| 1K | teal |
| 1.5K | green |
| 4K | lime |
| 10K | yellow |
| 32K | orange |
| 64K | orange-red |
| 100K and up | red |

Two ways to set the top of the scale, and they cannot be combined:

- `--size-scale-max BYTES` moves the fixed top. Use this when you want colours
  to mean the same thing across runs, or when you know roughly what a large
  flow looks like on your network. `--size-scale-max 1M` spreads the ramp over
  a wider range and leaves everyday flows cooler.
- `--size-scale-dynamic` re-ranges the scale as it runs: the largest flow
  seen so far always lands on red, and everything else is coloured
  relative to it. Every decoded flow counts, including ones hidden by
  `--external-only`. Colours therefore shift over the life of the run, and the
  same size may be a different colour before and after a big flow arrives. The
  scale never shrinks, and it starts at 4K so a capture of nothing but tiny
  flows does not run hot immediately.

#### Scoping the dynamic scale to recent flows

A run-long dynamic scale has one weakness: a single large transfer pins the top
of the ramp for the rest of the session, and everything after it stays cool
even when the traffic picks up again. `--size-scale-window N` fixes that by
ranging the scale over only the last N flows:

```
nettail --size-scale-window 500
```

The top of the scale is then the largest flow among the most recent 500, and it
falls again once that flow ages out, so the colours track what the traffic is
doing now rather than what it did an hour ago. Every decoded flow counts toward
the window, including ones `--external-only` hides. The 4K minimum still
applies, so a quiet stretch does not paint tiny flows red.

Pick N for the timescale you care about: a few hundred flows on a busy link is
a short recent-history window, while several thousand behaves closer to
run-long. `--size-scale-window` implies `--size-scale-dynamic`, so passing both
is allowed but redundant; passing it with `--size-scale-max` is an error, since
a fixed scale has nothing to re-range.

The window maximum is maintained in a monotonic deque, so the cost per flow is
constant regardless of how large N is.

Colour is dropped from this terminal under `--no-color`, when `NO_COLOR` is
set, or when stdout is not a TTY, and from the browser under
`--web-colour off`. The ramp uses 256-colour escapes, which every current
terminal supports, Windows Terminal included.

### Export gaps

Every export message carries a sequence counter, and a jump in it means messages
went missing on the way here. Without watching it the loss is silent: a flow that
never arrives looks exactly like a flow that never happened. Once an exporter's
counter has been read for long enough to be trusted (see below for when that
is), the exit summary reports either way:

```
  export gaps        none
```

or, when exports have gone astray:

```
Export gaps
  10.0.0.1           240 flow records never arrived
```

Neither line appears for an exporter whose counter could not be read
unambiguously, because nothing is being claimed about it in either direction.

An exporter can run several observation domains, and each is an independent
sequence space, so they are counted separately rather than added together. The
domain and version are named when an exporter has lost exports on more than one:

```
Export gaps
  10.0.0.1 v9 domain 7 40 data records never arrived
  10.0.0.1 v9 domain 0 2 export messages never arrived
```

The first gap for an exporter is also reported while running, since the useful time
to know is while it is still happening. Usual causes are a saturated link between
the router and the collector, or this collector not keeping up: the receive loop
is single threaded, and a socket buffer that fills drops datagrams silently.

What the counter counts differs by version: v5 counts flow records, IPFIX counts
data records, and v9 is *specified* to count export packets but is widely built to
count records instead. Rather than trust the version, each exporter is watched until
one reading lands exactly on the next message, and that becomes the rule for that
exporter. Until one does, nothing is reported. A wrong rule would invent a loss
on every message, and a collector that cries wolf about dropped flows is worse
than one that stays quiet. An exporter sending a single record per message is
ambiguous and is watched without ever being judged.

Repeated or reordered datagrams are counted separately and are not losses. So is a
counter restart, which is what an exporter reboot looks like.

### Timestamps

Flow start time is derived in this order of preference:

1. `flowStartMilliseconds` and friends (IPFIX elements 150 to 157), which are
   absolute epoch times
2. `first_switched` (v5 and v9), which is milliseconds since the exporter booted.
   The absolute time is reconstructed from the header's `sysUptime` and `unix_secs`

The reconstruction is rejected and the export time substituted if the result lands
more than a day from now, which guards against the uptime counter wrapping at 49.7
days.

A row read back out of the flow store, replayed, scrolled back to or searched
for, shows the time worked out when the flow arrived, which the store keeps
with it, rather than working it out again. Worked out again a day or more
later, a v5 or v9 time would land more than a day from now and be replaced by
the export time.

---

## Hostname resolution

All lookups run in background worker threads behind a TTL cache. The packet receive
loop only ever reads the cache and never blocks. UDP has no backpressure, so anything
that stalls that loop silently drops flows.

**Practical consequence:** the first flow involving a new address prints a bare IP.
Later flows print the name once a worker has found it. Static mappings from `--hosts`
are the exception, since they need no network round trip and appear immediately.

### Sources, first hit wins

| Order | Source | Catches | Sends packets? |
| --- | --- | --- | --- |
| 1 | `--hosts` static file | Whatever you put in it | No |
| 2 | Reverse DNS (PTR) | Devices with DHCP hostnames registered by the UDM | Only to your resolver |
| 3 | mDNS reverse query to `224.0.0.251:5353` | Apple and Linux devices | Yes, to the LAN |
| 4 | NetBIOS node status, udp/137 | Windows machines, network printers | Yes, to the host |

The mDNS query sets the QU (unicast response) bit so the collector does not have to
join the multicast group. The NetBIOS parser picks the unique workstation name
(suffix `0x00` with the group bit clear) rather than the workgroup name.

`--resolve-timeout` is one budget for both probes rather than one each. mDNS takes
at most half of it and NetBIOS whatever is left, which is the other half when mDNS
spends its own and more when the multicast send fails outright. So an address that
answers nothing costs a worker the timeout rather than twice it, and a device that
was going to answer answers in tens of milliseconds either way.

### Choosing a mode

```bash
--resolve all     # PTR, then mDNS, then NetBIOS. Best hit rate. Default.
--resolve dns     # PTR only. Fully passive from the LAN's point of view.
--resolve off     # Nothing looked up. --hosts entries still apply.
```

`all` is the default because on most home networks PTR alone resolves almost nothing,
and a resolution feature that silently finds no names is worse than not having one.

That said, this is a security monitoring tool, and a collector that generates its own
traffic shows up in its own data. If that matters to you, use `--resolve dns` and put
the devices you care about in a `--hosts` file. That combination probes nothing and
is deterministic. The startup banner always states which mode is active.

### Static hosts file

Standard `/etc/hosts` syntax. First name on the line wins, aliases are ignored,
`#` comments are stripped.

```
# lan-hosts
192.168.1.1     udm-pro
192.168.1.42    macbook-pro.lan     mbp
192.168.1.77    living-room-appletv
192.168.10.20   ring-doorbell
10.0.1.5        nas.lan
```

```bash
nettail --hosts ./lan-hosts --hosts /etc/hosts
```

### Caching

| Result | TTL |
| --- | --- |
| Name found | 3600 s |
| No name found | 300 s |

The cache holds 50,000 addresses. When it is full the least recently used entry is
dropped, one at a time, and the total is reported as `cache evictions` in the exit
summary. Dropping the oldest matters: flushing the whole cache would send every
active host back through resolution at the same moment, which under `--resolve all`
means a burst of mDNS and NetBIOS probes onto the LAN.

The lookup queue holds 4096 pending addresses; overflow is counted as
`lookups dropped` in the exit summary rather than blocking.

---

## Country marking

Off unless asked for. With `--country`, every public address is marked with the
flag of the country a database says it sits in, everywhere an address is shown:
in the flow rows, in the summary's tables, and in the top talker on the status
bar.

```
140.82.114.4:443/https 🇺🇸 (github)
```

The flag goes after the port and the service name and in front of the brackets,
which mean a resolved hostname and nothing else. Under the `n` key, which shows
a host by its name instead of its address, it rides along with the name: it is
the same host, and the country is a fact about the host rather than about the
notation. Where a narrow column has to choose, the service name is dropped
before the flag is.

An address on this network is never marked, whatever a database says about the
range it belongs to. A private address has no country to be in, and the
question the mark answers is about the far end of a flow. That is why the
summary's internal table has no flags in it while the external one does, and
why only one end of most rows carries one.

### Where the data comes from

Nothing ships with this program, and nothing is fetched unless you say so at
the keyboard. No address ever leaves this machine to be asked about: a country
is read out of a file that is already here. What a flag says is whatever that
file says.

The file is a MaxMind format database, `.mmdb`, which is what the free country
databases are distributed as. Any of these does:

- **DB-IP IP to Country Lite**, no account needed, updated monthly, CC BY 4.0:
  <https://db-ip.com/db/download/ip-to-country-lite>
- **MaxMind GeoLite2 Country**, free with an account:
  <https://dev.maxmind.com/geoip/geolite2-free-geolocation-data>
- Whatever `geoipupdate` or your distribution's `geoip-database` package has
  already put in `/usr/share/GeoIP`, which is where a machine that syncs one
  keeps it current for you.

A City database answers the country question too and is read the same way, so
a machine that already has one needs no second file.

With no `--country-db` the first of these that exists is read:

```
/etc/nettail/country.mmdb
/usr/share/GeoIP/GeoLite2-Country.mmdb
/var/lib/GeoIP/GeoLite2-Country.mmdb
/usr/local/share/GeoIP/GeoLite2-Country.mmdb
/usr/share/GeoIP/dbip-country-lite.mmdb
/usr/share/GeoIP/GeoLite2-City.mmdb
/var/lib/GeoIP/GeoLite2-City.mmdb
```

On Windows none of those exists or ever could, so two of this program's own
are looked at instead, the per-user one first because it is the one you can
create without being an administrator:

```
%LOCALAPPDATA%\nettail\country.mmdb
%PROGRAMDATA%\nettail\country.mmdb
```

There is one more place on Unix, after all of those: whichever of
`$XDG_DATA_HOME/nettail/country.mmdb` and
`~/.local/share/nettail/country.mmdb` your environment settles on. It is last
so that a machine already syncing a database into `/usr/share/GeoIP` goes on
reading the copy something else keeps current, and it exists because every
path above it belongs to root, which is no use for a database you fetched for
yourself.

### Being offered one

Finding none, at a terminal, you are asked whether to fetch one:

```
no country database found. Looked in /etc/nettail, /usr/share/GeoIP,
/var/lib/GeoIP, /usr/local/share/GeoIP, /home/you/.local/share/nettail.
asking db-ip.com whether there is one to fetch
DB-IP publish a free one, IP to Country Lite, under the Creative Commons
Attribution 4.0 licence. It is 3.9M to fetch and about twice that unpacked,
at /home/you/.local/share/nettail/country.mmdb. No address goes anywhere
either way: a country is read out of the file on this machine, then and
afterwards.
fetch it now? [y/N]
```

The default is no, and so is a bare return, an end of input and anything that
is not `y` or `yes`. Ctrl-C ends the run rather than answering it. Say yes and
the file is fetched, unpacked, opened to check that it really is a database,
and only then moved into place, so an interrupted fetch leaves nothing behind
for a later run to trip over.

The middle line is the one request that goes out before you have agreed to
anything. It is a HEAD, so it fetches no file: it asks whether there is one
there and how big it is, and the size you are quoted is the server's own
answer rather than a figure written down here. It is printed rather than done
quietly because it is the only time this program contacts anybody without
being told to, and a run that reached out silently would be worse than one
that did not reach out at all.

That question is also what decides whether you are asked at all. A machine
with no route out, behind a proxy that refuses, or on a network that drops the
request gets no prompt, because a yes there was never going to work. It is
told what went wrong and where to go instead:

```
no address will be marked: db-ip.com could not be reached (...). A country
database is a MaxMind format .mmdb file, and either of the free ones does:
DB-IP's IP to Country Lite at https://db-ip.com/db/download/ip-to-country-lite,
which needs no account, or MaxMind's GeoLite2 Country at
https://dev.maxmind.com/geoip/geolite2-free-geolocation-data, which needs a
free one. Put it at /home/you/.local/share/nettail/country.mmdb, or point
--country-db at it wherever it is.
```

The collector then runs on exactly as it would have, with no address marked.

DB-IP is the only publisher this can offer, because it is the only one that
can be fetched at all. Their lite build sits behind a plain URL under a licence
that asks for a credit and nothing else, while GeoLite2 wants an account and a
licence key before a byte moves and obliges you to delete a copy within thirty
days of a newer one. Neither of those is a thing a yes or no at a prompt can
stand in for, so a GeoLite2 file is one you fetch yourself and point
`--country-db` at.

The credit that licence asks for is this program's to pay rather than yours. A
run reading a DB-IP database says `IP Geolocation by DB-IP, https://db-ip.com`
on its startup line, and the browser view, which is the reader DB-IP's own
wording asks for a link, puts one at the end of its status bar, and the search
page puts one at its foot. Both come from what the file says it is rather than
from how it arrived, so a DB-IP file you fetched by hand is credited exactly as
one fetched here is.

Nothing is asked where nobody could answer. Both stdin and stderr have to be a
terminal, which they are not under systemd, cron, a pipe or a container. Those
runs make no request either: the terminal check comes before the HEAD, not
after it, so a collector running as a service never contacts db-ip.com at all.
Nothing is asked either when there is nowhere writable to put a file, since a
yes there could only have been followed by a refusal.

Finding none where the question cannot be put is one line at startup saying
where it looked, and the collector runs on unmarked. So is a file that will not
open or does not read as a database, so is a declined offer, and so is a fetch
that fails. A successful load says which file it read and when the file was
built, and says so out loud when that was more than a year ago, naming the flag
in the next section that fetches a current one, since a country assignment that
has moved since looks exactly like one that has not.

### Asking for one outright

`--update-country-db` fetches the same file without waiting to be offered it.
It is the other half of the prompt above, and it covers the two cases that
prompt cannot reach: a database that is already there and has gone old, and a
machine with nobody sitting at it.

```
$ nettail --update-country-db
replacing the DBIP-Country-Lite at /home/you/.local/share/nettail/country.mmdb, built 2025-09-01
DB-IP publish a free country database, IP to Country Lite, under the Creative
Commons Attribution 4.0 licence. Fetching it to
/home/you/.local/share/nettail/country.mmdb. No address goes anywhere either
way: a country is read out of the file on this machine, then and afterwards.
countries from /home/you/.local/share/nettail/country.mmdb, built 2026-09-01.
IP Geolocation by DB-IP, https://db-ip.com
```

Nothing is collected. It fetches, says what it did, and exits with a status a
script can read. The first line is absent where there was no database to
replace, and where there was one it names the build and the day it was made, so
that swapping a GeoLite2 file you put there by hand for a DB-IP one is
something you are told about rather than something you find out later. What
lands is opened and read as a database before any of this reports success.

A DB-IP file that is already the newest build is left where it is, and the run
says so and exits with success, so it is cheap to run at every start:

```
$ nettail --update-country-db
the DBIP-Country-Lite at /home/you/.local/share/nettail/country.mmdb, built 2026-09-01, is the newest DB-IP has published, so it is left as it is
```

A file built this month is the newest without asking anybody. One built last
month may still be, for the first few days of a month before DB-IP puts the new
build up, and there the run asks db-ip.com which build is the newest before
deciding, with the same HEAD request the offer above makes. A file from anybody
else is replaced however new it is, after being named.

No question is put and no terminal is looked for. Every guard on the offer
above is there to avoid mistaking an empty pipe for a yes, and typing the flag
is the yes: a run from cron that types it meant it. That is also why it is the
one country option a settings file cannot hold. An errand written into a file
would reach out to db-ip.com and exit on every run for ever after, which is the
one thing this whole feature is arranged to make impossible without somebody
saying so.

Where it writes is the part worth knowing. With `--country-db` it refreshes
that file and nothing else. Without it the file goes where the next run will
read it, which is the writable path in the list above; and a database sitting
*higher* in that list stops it rather than being quietly shadowed:

```
/usr/share/GeoIP/dbip-country-lite.mmdb is searched before
/home/you/.local/share/nettail/country.mmdb and is what every run here reads,
so a database fetched into the second would never be looked at. Refresh that
file however it is kept, or point --country-db at the one to replace.
```

That is the machine whose `geoipupdate` already keeps a copy current. Fetching
underneath it would have left you with a new file, an old answer, and nothing
on screen to say which of the two you were being shown.

Running as a service, `/etc/nettail/country.mmdb` is the path to use: it is
first in the list above and the installer already owns that directory. In a
container the image points `XDG_DATA_HOME` at `/var/lib`, so the last path in
the list is `/var/lib/nettail/country.mmdb`, on the volume that keeps the flow
history, and `--update-country-db` fetches into it:

```
docker compose run --rm nettail --update-country-db
```

Run it again to refresh the file, which fetches only when DB-IP has published a
newer build, and restart the service to read the new one. Mounting a file of
your own at `/etc/nettail/country.mmdb` works too, and then that file is the one
to keep current, since it is read first. The unit and the compose file do not
pass `--country` themselves, so adding the flag to either is what turns it on,
the same decision `--web-bind` leaves to you.

Reading the format is about two hundred lines in `country.py` rather than a
dependency, for the same reasons the QR encoder is not one: this program
installs three pure Python packages and nothing else, the test suite has no
dependencies at all, and the container image pins every byte it fetches by
hash. A library here would make all three false at once, for a file you have to
supply either way.

### Flags, and terminals that cannot draw them

A flag emoji is not a picture in the font sense. It is the country's two
letters written as regional indicator characters, and a terminal draws a flag
if it has one and the two letters in boxes if it does not. Nothing can be asked
which it will do.

So `--country-style auto`, the default, gives the letters wherever a flag is
known not to be drawn and the flag everywhere else:

```
140.82.114.4:443/https US (github)
```

Known not to be drawn means Windows, which ships no flag in any of its fonts;
macOS Terminal, which does not draw one dependably and is the one terminal that
says who it is in the environment; the Linux console, `TERM=dumb`, and no `TERM`
at all; a stream that is not a terminal, since letters survive a file, a pipe
and a paste into anything; and a stream whose encoding cannot carry the
characters. Everything else is given the flag. `--country-style flag` and `--country-style code` settle it either way
without guessing.

Both forms are two characters wide, which is why the columns line up the same
under either.

The browser is always sent the flag, whatever this terminal was judged able to
draw, and `--country-style` does not decide for it. The two are shown the same
characters everywhere else, so this is arranged the way colour is: the flag is
painted once where the row is built, and spelled back out as two letters on the
way to a terminal that cannot draw it.

Sent is not the same as drawn, and for a while that was the end of it. A flag
is two regional indicator letters, no monospace font has a glyph for the pair,
and the browser falls back to whatever emoji font the machine has. Windows has
none that draws a flag, by a decision that has held for a decade, so Chrome and
Edge there drew the country's two letters in a pair of boxes and nothing about
the page could change it.

So the collector ships the font and serves it. `flags.woff2` is 78 KB of
colour vector flags and nothing else, fetched from the token's own URL and used
for the regional indicator letters alone, so a machine that already draws flags
goes on using its own font for every other character on the page. It is the one
file either page asks for besides itself, and the one exception to each being
served as a single file. A build without it falls back to the machine's emoji
fonts exactly as before, which is what the fonts named after it in the
stylesheet are for.

It is fetched only by a page that has flags to draw. The collector says in every
status frame whether it is marking countries, and the page asks for the font on
the strength of that and nothing else, once: a run without `--country` never
sends it, and pressing `g` mid-run has the browser fetch it within a repaint
interval. The search page is told the same with every search's results and asks
on the same terms. It is served with a year's caching and marked immutable,
since it changes only with a new version of this program, under a URL whose
token has changed as well.

The font is Twemoji artwork, used under CC BY 4.0 and taken from TalkJS's
[country-flag-emoji-polyfill](https://github.com/talkjs/country-flag-emoji-polyfill)
unchanged. `nettail/flags-licence` ships beside it and says so, with the source
and the checksum; the test suite holds the two to each other so the file cannot
come to describe a font that is not there.

### What it is worth

Not much, taken literally, and it is worth knowing which questions it can
answer. A country database records where an address block is registered or
routed, which is not where the machine is and not where the person is. A CDN
answers from wherever it likes, an anycast address is in every country at once,
a VPN puts everybody in whichever country the exit is in, and a block that
changed hands answers with whoever the file was built before.

What it is good for is noticing: a home network that suddenly has flows to a
country nothing on it has ever talked to is worth a second look, and that is a
question a rough answer answers perfectly well. It is not evidence of anything
on its own.

`--json` carries the two letter code rather than the flag, in `src_country` and
`dst_country`, and carries it whenever a database is loaded. See
[JSON output](#json-output).

The `g` key turns the marking off and on while the collector runs.

---

## JSON output

`--json` writes one object per line, flushed immediately, suitable for piping
into another process.

```bash
nettail --json | ./ioc_match.py
nettail --json | jq -c 'select(.dst_port == 443)'
```

On its own, or given `-`, it writes to stdout in place of the table, which is
what makes those pipes work. Given a path it appends to that file instead and
leaves the display alone, so a run can be watched and recorded at once:

```bash
nettail --json flows.jsonl          # table on screen, records in the file
tail -f flows.jsonl | ./ioc_match.py
```

The file is appended to rather than emptied, so a restarted collector keeps
what it wrote before, and it is line buffered, so `tail -f` shows a flow when
the flow arrives. A settings file names a destination the same way, `json =
flows.jsonl` or `json = -`; the words a switch is spelled with are refused,
since a file called `true` is not what anybody meant.

Field names follow the normalised names in the `IE` table, so v5, v9, and IPFIX all
produce the same keys where the underlying data is equivalent. Metadata keys are
added with a leading underscore. The first three describe the flow; the rest
describe the export message it arrived in, which is where the answer lives to
whether anything was lost on the way and how far behind the exporter's clock
is:

| Key | Meaning |
| --- | --- |
| `_exporter` | Source IP of the exporting device |
| `_version` | `5`, `9`, or `10` |
| `_timestamp` | Flow start as a unix float |
| `_domain` | Observation domain, which on v5 is the engine ID |
| `_sequence` | The export sequence number of the datagram |
| `_export_time` | The exporter's own clock when it sent the datagram, as a unix integer |
| `_uptime` | Milliseconds since the exporter booted, which is the clock `first_switched` and `last_switched` are measured against. Absent on IPFIX, which does not carry one |
| `_received` | When this collector received the datagram, as a unix float |
| `_sampling_rate` | The 1-in-N rate in force for this exporter, `1` when unsampled |

A key is written only where the header carried the fact, which is why `_uptime`
is absent from IPFIX rather than being `null`.

`src_host` and `dst_host` are present only when a hostname is known, so their absence
is normal and not a schema change. `src_country` and `dst_country` are the same:
present when a country database is loaded and has an answer for that end, and
absent otherwise, which is every run that did not ask for one. They carry the
two letter code and never the flag, because this is the half of the output
meant to be parsed. See [Country marking](#country-marking). All four are for
the address the row shows at that end, which for a flow an exporter sent with
only its post-NAT addresses is the post-NAT one. Releases before the search
page looked those flows up by `src_addr` and `dst_addr`, which they do not
have, and wrote none of the four for them.

Example:

```json
{"src_addr":"10.0.1.5","dst_addr":"104.244.42.1","src_port":44321,"dst_port":443,
 "proto":6,"tcp_flags":24,"packets":412,"octets":58900,
 "flow_start_ms":1787230327192,"flow_end_ms":1787230339692,"in_if":1,"out_if":2,
 "_exporter":"10.0.0.1","_version":10,"_timestamp":1787230327.192,
 "_domain":0,"_sequence":81423,"_export_time":1787230340,
 "_received":1787230340.118,"_sampling_rate":1,"src_host":"nas"}
```

Unrecognised information elements are preserved rather than dropped. Standard
elements with no entry in the `IE` table appear as `ie<id>`, and enterprise-specific
elements appear as `e<enterprise>.<id>`.

---

## Installing it

`scripts/install.sh` sets nettail up either as a systemd service or as a Docker
container. It asks which, then asks for the ports and the resolver mode:

```
sudo scripts/install.sh
```

Every answer can be given as a flag instead, and `--non-interactive` refuses to
guess rather than hanging on a prompt nobody is there to answer:

```
sudo scripts/install.sh --systemd --non-interactive \
    --flow-port 2055 --web --web-port 2056 --resolve dns
```

Either way it generates a web token and keeps it in `/etc/nettail/nettail.env`,
mode 0640. That file is the whole of the web interface's authentication, and it
is why the installer is safe to run again: an upgrade keeps the token, so a URL
you bookmarked carries on working.

The token reaches the collector through the environment and never through the
command line, so it does not appear in `ps` output. systemd puts it there with
`EnvironmentFile` and Compose with `env_file`, and nettail reads
`NETTAIL_WEB_TOKEN` itself when `--web-token` was not given.

The systemd install builds a virtual environment in `/opt/nettail` from
`requirements.lock`, verifying the hash of every file, creates a `nettail`
system user and group, and writes a hardened unit. The Docker install writes
`/etc/nettail/docker-compose.yml` using host networking, for the reasons in
[Running in Docker](#running-in-docker), and brings it up.

Neither puts the browser view on the network. `--web-bind` stays at its
loopback default in both, because that is a decision worth making deliberately
rather than one an installer should quietly make for you.

## Running as a service

`SIGTERM` is handled the same as `Ctrl-C`, so the exit summary still prints when
systemd stops the unit.

```ini
# /etc/systemd/system/nettail.service
[Unit]
Description=NetFlow collector
After=network-online.target

[Service]
Type=simple
User=netflow
# Somewhere for the flow history, which is on by default: a system user
# usually has no home to keep it in, and a store that cannot be opened
# stops the run.
StateDirectory=nettail
Environment=XDG_DATA_HOME=/var/lib
ExecStart=/opt/netflow/venv/bin/nettail \
    --port 2055 \
    --resolve dns \
    --hosts /opt/netflow/lan-hosts \
    --json
StandardOutput=append:/var/log/netflow/flows.jsonl
StandardError=journal
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### With the web interface

A unit is the case `--web` was most worth building for: the flows go to a file
and there is no terminal to watch, so the browser becomes the only human view.

```ini
EnvironmentFile=/etc/netflow/nettail.env
ExecStart=/opt/netflow/venv/bin/nettail \
    --port 2055 \
    --resolve dns \
    --hosts /opt/netflow/lan-hosts \
    --json \
    --web
```

Three things are worth knowing about that.

**Keep it on loopback.** The default bind is `127.0.0.1`, and on a server that
means reaching it through an SSH tunnel:

```bash
ssh -N -L 2056:127.0.0.1:2056 netflow-host
```

Then open the URL the unit logged, on your own machine. That gives you TLS and
authentication from SSH, which is more than `--web-bind` on its own will ever
give you.

**Pin the token.** A fresh random token every restart means a fresh URL every
restart. An environment file keeps one bookmark working, and with `--resume` on
the `ExecStart` line it is also what lets a tab left open pick the session up
again after `systemctl restart`:

```ini
# /etc/netflow/nettail.env
NETTAIL_WEB_TOKEN=the-token-you-want-to-keep
```

There is no `--web-token` on the `ExecStart` above, and that is on purpose.
systemd expands a `${...}` in `ExecStart` into the process arguments, so a
token fetched back onto the command line that way is visible in `ps` to every
user on the machine, which is the whole thing the file was protecting it from.
nettail reads the variable itself, so the file in front of the process is the
entire delivery.

Make that file readable only by the service user. The token is the whole of the
access control.

**Colour needs nothing.** Output is redirected here, so this unit's own
output has no colour in it, and the browser still does: the two are separate
switches and the browser's is on. `--web-colour off` turns it off if a plain
view is wanted.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now nettail
journalctl -u nettail -f
```

Rotate the output with logrotate using `copytruncate`, since the script holds the
file descriptor open.

---

## Running in Docker

An image is published on every release, to both
[GHCR](https://github.com/mjaksn/nettail/pkgs/container/nettail) and
[Docker Hub](https://hub.docker.com/r/mjaksn/nettail), for `linux/amd64`,
`linux/arm64` and `linux/arm/v7`.

The image is for the web interface. nettail is a console program first, and its
display wants a real terminal, so a detached container has nothing to show. The
browser view is the mode that works properly without one, and it is what the
image runs by default.

```
docker run -d --name nettail --restart unless-stopped \
    --network host ghcr.io/mjaksn/nettail:latest --web --web-bind 0.0.0.0 --resume
docker logs nettail        # the URL, with its token, is printed at startup
```

Under host networking the container's `0.0.0.0` is the host's, so that puts the
view on every address the host has, and from another machine it opens by the
host's address or by its name. `--web-host` narrows it to the names given, and
the printed URL then carries the first unless `--web-url` gave the address:

```
docker run -d --name nettail --restart unless-stopped \
    --network host ghcr.io/mjaksn/nettail:latest \
    --web --web-bind 0.0.0.0 --web-host z2m --resume
```

Arguments after the image name replace its default command, `--resume`
included, which is why both of these name it again.

`docker-compose.yml` in this repository is the same thing as a Compose file,
with the options worth knowing about written out beside it.

### Use host networking

This is the setting that matters, and it is not a performance nicety.

A flow collector cares who sent the datagram. Behind Docker's bridge that
address is rewritten to the gateway, so **every exporter on your network shows
up as `172.17.0.1`** and they cannot be told apart. The EXPORTER column becomes
a constant. Host networking keeps the real address.

It also keeps Docker's userland proxy out of the datagram path. The collector
asks the kernel for a 4 MB receive buffer because flow bursts are lossy, and a
hop in front of that socket undoes part of what the buffer is for.

Host networking is a Linux arrangement, and on Linux it is the only one in
which this image is fully usable. Docker Desktop on Windows and macOS does not
give a container the host's interfaces: `--network host` there puts the
container in the namespace of the Docker Desktop virtual machine, so a view
bound inside it is not on your loopback at all, and nothing answers. What works
on Docker Desktop is the bridge, with both ports published:

```
docker run -d --name nettail --restart unless-stopped \
    -p 2055:2055/udp -p 127.0.0.1:2056:2056 ghcr.io/mjaksn/nettail:latest
```

The view is reachable that way, because `0.0.0.0` inside the container is a
routable bind and the `Host` check does not compare names under one; the
publish to `127.0.0.1` is what keeps it private. Publish the web port with a
different number on the host side and the page is a 404, for the reason and
with the fix in [Moving the web port](#moving-the-web-port). The cost that
remains is the exporter address: every exporter shows as the gateway, as
above. For anything beyond a look, run the collector locally or in a Linux VM
with host networking.

### Why the image binds 0.0.0.0

`--web-bind` defaults to `127.0.0.1`, and that default is right on a host.
Inside a container it is unreachable: loopback there belongs to the container's
own network namespace, not to yours, so a published port would answer nothing.
The image therefore passes `--web-bind 0.0.0.0`.

That moves the loopback guarantee rather than dropping it. **Publish the web
port to `127.0.0.1` and it is exactly as private as the default was:**

```
-p 127.0.0.1:2056:2056        only this machine can reach the view
-p 2056:2056                  every interface the host has, over plain HTTP
```

The collector notices it is in a container and says this at startup, in place
of the warning it prints for a routable bind on a host. That warning still
appears everywhere else, unchanged; what would be useless is printing it on
every single container start, when the image asks for `0.0.0.0` every time and
the thing it should be warning about cannot be seen from inside.

With host networking none of this applies. The namespace is the host's, so
`--web-bind 127.0.0.1` works exactly as it does outside a container, the `Host`
check matches, and the startup line is the ordinary one. That is the arrangement
to prefer, and the compose file uses it:

```
docker run -d --name nettail --network host \
    ghcr.io/mjaksn/nettail:latest --web --web-bind 127.0.0.1
```

### Moving the web port

Both halves of the publish have to name the same port. `-p 127.0.0.1:9000:2056`
looks reasonable and answers 404 to everything, the token page included,
because the port is part of what the `Host` header is checked against: the
browser writes `9000` in that header, the collector inside the container is
listening on `2056` and knows nothing of the mapping, and the two cannot
agree. The refusal is the same 404 a wrong token gets, deliberately, so that
somebody probing cannot tell which of the two they got right.

Since 0.5.1 the collector says so on stderr the first time it happens, naming
both ports, which is where `docker logs` will show it. It says it once a run:
it is a fact about how the collector was started rather than about the
request, and repeating it per request would let anyone who can reach the port
scribble over the display.

To move the port, move both sides and tell the collector:

```
docker run -d --name nettail --restart unless-stopped \
    -p 2055:2055/udp -p 127.0.0.1:9000:9000 ghcr.io/mjaksn/nettail:latest \
    --web --web-bind 0.0.0.0 --web-port 9000
```

Publishing `9000:2056` and leaving the collector on its default does not work
and cannot be made to. The same applies outside Docker: a tunnel in front of
this that changes the port needs `--web-port` set to the port the browser will
actually name. A reverse proxy is the exception, because it connects to this
port whatever the browser named, and what it needs is `--web-url`; see [Behind
a reverse proxy](#behind-a-reverse-proxy).

### What it does and does not carry

The one thing the collector writes is its flow history, in
`/var/lib/nettail` inside the container. Without a volume there it goes with
the container, and a pull and recreate starts it again from nothing, so mount
one if the history should outlast the container:

```
-v nettail-history:/var/lib/nettail
```

The compose file does this already. The image runs with `--resume`, so the
volume holds the session as well as the flows, and a restart carries on
counting where it stopped; see [Resuming a session](#resuming-a-session). Take
`--resume` out of the command for a restart that starts counting again, as
`Ctrl-C` and a fresh run do; the saved session is let go at that start.
`--flow-store off` keeps no history at all, and no session either.

A browser left open across a restart reconnects by itself only if the token
in its URL still works, and one the collector made up is made up again at the
next start. Keep one in a file and hand it over with `--env-file`, which keeps
it out of `ps` on the host as well as in the container:

```
echo "NETTAIL_WEB_TOKEN=$(openssl rand -base64 24 | tr '+/' '-_' | tr -d '=')" > nettail.env
docker run -d --name nettail --restart unless-stopped --env-file nettail.env \
    -v nettail-history:/var/lib/nettail \
    --network host ghcr.io/mjaksn/nettail:latest --web --web-bind 0.0.0.0 --resume
```

The compose file reads `nettail.env` beside it when there is one. That uses
`env_file` with `required: false`, which needs Docker Compose 2.24 or later; an
older Compose refuses the whole file, and the comment above the block says
what to change it to.

Two more things are worth mounting. Your own static name mappings:

```
-v ./lan-hosts:/etc/nettail/lan-hosts:ro
```

and then `--hosts /etc/nettail/lan-hosts`. And a country database, if you want
`--country`, which is a file you fetch rather than one this image could ship.
The image can fetch it into the history volume, where it is found without
being named. Under the compose file:

```
docker compose run --rm nettail --update-country-db
```

which uses whatever volume the compose file gave the service, so nothing has
to name it. The compose file also carries a `country-db` service, commented
out, that does the same at every `docker compose up` and holds the collector
back until it has finished. Uncomment it together with the collector's
`depends_on` block and `--country`. A fetch that fails still lets the collector
start, with the database it already had or with none, and that service's logs
say why. Under a plain `docker run` with the volume above, name the same
volume:

```
docker run --rm -v nettail-history:/var/lib/nettail ghcr.io/mjaksn/nettail:latest --update-country-db
```

Either fetches, says where the file went and exits. Running it again replaces
the file once DB-IP has published a newer one and otherwise leaves it alone, so
it costs nothing to run often; restart the collector to read a new one. A
detached container is never offered a database, since it has nobody to ask, so
this command is how one arrives. Or mount a file you keep yourself:

```
-v ./dbip-country-lite.mmdb:/etc/nettail/country.mmdb:ro
```

That is the first place nettail looks, so it needs no path either, and while it
is there `--update-country-db` refuses to fetch a copy that would only be read
after it. Then add `--country`. See [Country marking](#country-marking).

It runs as an unprivileged user, UID and GID 10001. The default port is 2055,
which is above 1024 and so needs no privilege to bind.

### The console display, if you want it

```
docker run -it --rm --network host ghcr.io/mjaksn/nettail:latest --port 2055
```

An argument after the image name is not optional. The image's default command
is `--web --web-bind 0.0.0.0 --resume`, so a run with nothing after the image name
starts the browser view on every address the host has rather than a bare
collector. `-it` is not optional either: without a terminal the keyboard
controls turn themselves off and the sticky header has nothing to stick to. For
anything longer than a look, install it locally instead: this is a console
program, and a container is a poor terminal.

For a machine readable stream, `--json` needs no terminal and pipes as usual:

```
docker run --rm --network host ghcr.io/mjaksn/nettail:latest --json > flows.jsonl
```

## How it works

### Protocol support

| Version | Header | Templates | Notes |
| --- | --- | --- | --- |
| NetFlow v5 | 24 bytes | none, fixed 48-byte records | Fully decoded on the first packet |
| NetFlow v9 | 20 bytes | FlowSet 0 (data), 1 (options) | Templates cached per exporter and source ID |
| IPFIX / v10 | 16 bytes | Set 2 (data), 3 (options) | Enterprise fields and variable-length encoding supported |

Templates are keyed by `(exporter address, observation domain, template ID)`.
Different exporters can reuse the same template IDs for different layouts, so the key
has to include all three.

IPFIX variable-length fields are handled: a declared length of `0xFFFF` means the
value is prefixed by a one-byte length, or by `0xFF` followed by a two-byte length
for values 255 bytes or longer.

Options templates are parsed and stored so that options data sets can be walked
without desyncing the parser mid-message. What is read out of the data itself is
the sampling rate; the rest, interface names and application ID mappings among
it, is decoded and not displayed.

### Layout

Reading the wire is not part of this repository any more, and neither is
finding out what a machine is called. Decoding v5, v9 and IPFIX, the template
store behind them, sequence gaps and advertised sampling rates live in
netflume; hostname discovery and its cache live in lanname. Both were lifted
out of this program and released on their own. What is left here is the
display: the part that decides what a flow should look like. Mostly that
means a terminal, and since 0.2.0 the same display can be mirrored into a
browser, which draws what the terminal draws rather than deciding anything
of its own.

| It comes from | What lives there |
| --- | --- |
| `netflume` | decoding v5, v9 and IPFIX, and the templates behind them |
| `netflume` | information element definitions, shared by all three versions |
| `netflume` | what a field is: address kind, protocol, flags, and the system's own service names |
| `netflume` | the sampling rate an exporter advertises, and gaps in its sequence numbers |
| `lanname` | hostname discovery over reverse DNS, mDNS and NetBIOS, and its cache |

The `nettail` command installed by the package is a console script pointed at
`cli.main`; `python -m nettail` reaches the same function through
`__main__.py`, which is how a checkout runs it and how the test suite starts
subprocesses. Everything else is the package:

| Module | What lives there |
| --- | --- |
| `__main__.py` | what `python -m nettail` runs |
| `colour.py` | ANSI codes, the switch that disables them, and the stream that takes them out for one reader and not the other |
| `values.py` | sizes, rates and durations, written for a column |
| `sizescale.py` | the colour ramp behind the BYTES column |
| `services.py` | port names, the system database first and a shipped list after |
| `supplemental-services` | port names for what the system database does not know, shipped as package data |
| `config.py` | settings read from a file, and one written back out |
| `country.py` | reading a MaxMind format database, the flag an address is marked with, and spelling it out for a terminal that cannot draw one |
| `display.py` | laying one flow out as a line of text |
| `sticky.py` | pinning the column header to the top of the window |
| `statusbar.py` | the two-line bar along the foot of the window |
| `qr.py` | the web interface URL, encoded and drawn as a QR code |
| `feed.py` | the events a browser watches, and the bounded queues they wait in |
| `web.py` | serving those events over HTTP, and taking keys back from a browser |
| `search.py` | searching the stored flows by address, port and time, and the words a search is answered with |
| `web.html` | the live page, shipped as package data |
| `search.html` | the page that searches the stored flows, shipped as package data |
| `web-shared.css`, `web-shared.js` | the style, the colour converter, the font loader and the country credit both pages draw with, spliced into each when it is loaded, shipped as package data |
| `flags.woff2` | the country flags the browser view draws, shipped as package data, and the one file either page fetches besides itself |
| `flags-licence` | where that font came from and under what terms, which has to travel with it |
| `cli.py` | argument parsing, the receive loop, and the exit summary |
| `tally.py` | the running totals behind the traffic summary |
| `keys.py` | reading keypresses, and what each one does |

Dependencies run one way, from `cli` down towards `colour` and `values`, with
`web` above `feed` and both below `cli`, so there are no import cycles.
`nettail/__init__.py` re-exports the public names, which is what makes
`from nettail import SizeScale` work wherever the class actually lives. Nothing
from either dependency is re-exported: a program that wants the decoder should
import netflume, and one that wants the resolver should import lanname, and get
the version it pinned rather than whichever one this package happens to be
sitting on.

`cli.py` owns the socket and hands each datagram to a `netflume.Decoder`, which
returns a message and says nothing. netflume prints nothing at all, by design,
so the running warnings about sampling and lost exports are raised there as
objects and turned into text here, in `report_events`. lanname is the same way
about an unreadable hosts file, which is why that warning is worded here too.

### Robustness

A malformed or truncated datagram increments `parse_errors` and is discarded. The
listener keeps running. Set lengths, record lengths, and DNS compression pointer
loops are all bounds-checked.

---

## Troubleshooting

### Nothing appears at all

Confirm packets are arriving before suspecting the parser:

```bash
sudo tcpdump -ni any udp port 2055
```

If tcpdump is silent, the problem is the exporter configuration, routing, or a
firewall, not this script.

### Nothing appears for the first few minutes

Expected with v9 and IPFIX. Exporters resend templates on their own schedule,
typically every 60 to 600 seconds, and data records that arrive before their template
cannot be decoded. Those are counted as `data sets with no template` in the exit
summary. Wait.

If that counter keeps climbing after ten minutes, the exporter is sending data for a
template it is not retransmitting, or template datagrams are being dropped in transit.

### Only some flows show up

Three possibilities. The exit summary names the first two outright, and the third is
what is left when neither of them appears.

**Sampling**, if a `Sampling` section appears or a warning was printed while running.
See [Configuring the UDM Pro](#configuring-the-udm-pro).

**Export loss**, if an `Export gaps` section appears. Exports left the router and
never reached the decoder. See [Export gaps](#export-gaps).

**Never exported**, if neither section appears and what is missing is local traffic.
Nothing was lost, because nothing was sent: the router may not export flows between
local hosts at all, whether or not it routes them. See
[Local traffic may never arrive](#local-traffic-may-never-arrive).

### Hostnames never resolve

Try each source in isolation:

```bash
# Is PTR working at all?
dig -x 192.168.1.42

# Does the device answer mDNS?
avahi-resolve -a 192.168.1.42

# Does it answer NetBIOS?
nmblookup -A 192.168.1.42
```

If all three come back empty, the device genuinely does not advertise a name and a
static `--hosts` entry is the only option. Check the `Name resolution` block in the
exit summary to see which sources are producing hits.

### The browser view is a 404 from another machine

The token is right and the page is still a 404. A wrong token and a refused
`Host` header get the same 404 on purpose, so nothing at your end says which
it was. The `Host` check refuses a request in four cases: the collector is on
its loopback default, which no other machine reaches anyway; `--web-host` was
given and the name in the address bar is not on it; the port in the address
bar is not `--web-port`, which happens behind a port forward or a Docker
publish that maps one port to another; or a reverse proxy is in front and
`--web-url` does not name the address the browser opened. Under a routable
`--web-bind` with no `--web-host` and no `--web-url`, any name works. See [The
web interface](#the-web-interface).

### Key presses in the browser are refused with 403

The page loads and every key press, click on a row, filter and scroll back in
time is answered `bad origin`, and so is every search, which the search page
says in the line under its table. The browser's `Origin` header named a site the
view does not take. The collector says which on stderr: the first refusal in
full, naming the route, the origin that was sent and the ones that would have
been taken, then a line for each refusal after it, up to five every ten seconds
with the rest counted, since a page with a details dialog open asks again on its
own every few seconds. Behind a reverse proxy that is nearly always one of three
things: the page is served over `https` and `--web-url` was not given;
`--web-url` was given but is not quite the address the browser opened, a scheme
or a port apart, since the origin has to match it exactly; or the proxy rewrites
the `Host` and `Origin` headers to names that disagree. Under a routable
`--web-bind` with no `--web-host` and no `--web-url`, the origin has to name the
same host and port as the `Host` header that request arrived with. See [Behind a
reverse proxy](#behind-a-reverse-proxy).

### `unsupported_version` climbing

Something is sending non-NetFlow traffic to the port, or the exporter is configured
for sFlow. sFlow is a different protocol and is not supported.

### High CPU

Reduce `--resolve-workers`, or switch to `--resolve dns` or `--resolve off`. On a busy
link, `--json` piped to a separate process is cheaper than rendering the coloured
table.

---

## Tests

```bash
python tests/run.py               # every suite
python tests/run.py tally keys    # only suites whose name contains either
python tests/run.py -v            # print every check, not only failures
```

3356 checks across 44 suites, in about a minute and a half. No test
dependencies and no test runner to learn: the suites need only netflume and
lanname, the same as the collector.

### Traffic for the checks a suite cannot make

Nothing in the suite draws on a terminal or opens a browser, so the sticky
header and the status bar sharing a scroll region, the QR code, a country flag,
the details dialog, the search page and whether the columns still line up are
all pinned by somebody looking at them. That needs flows arriving while you
watch, and `tests/tools/send_flows.py` sends them. It is a tool rather than a
suite: `run.py` collects `test_*.py` and nothing else, so it never runs on its
own.

```bash
python tests/tools/send_flows.py --port 2057
python tests/tools/send_flows.py --port 2057 --exporter ipfix
```

Which exporter to ask for is the one thing worth knowing. NetFlow v5 has a
fixed record with no field for a hardware address and no templates at all, so
a v5 run can never make the `p` key or `--templates` show anything, however
long it is left running. That is the documented behaviour and it looks exactly
like a key that has stopped working, since the line under a flow is not drawn
at all rather than drawn empty. Ask for `--exporter ipfix` when what you are
looking at is `p`, `t` or `v`: it sends the ingress MAC pair and resends its
template the way a real exporter does.

They cover this program and not its decoder. How a gap is spotted, how a
template is stored and how a sampling rate is read are netflume's questions and
netflume's suites answer them, as name resolution and its cache are lanname's;
what is checked here is everything downstream of that, including the two places
a gap or a sampling rate is put into words.

Each suite is a plain script that runs top to bottom, prints a line per check
and exits non-zero if any failed:

```
PASS  a skipped message is reported
PASS  and attributed to the stream
FAIL  counted in data records  got 'export messages'
```

That shape suits what these tests mostly do, which is build state up over a
sequence of steps and assert along the way. `tests/harness.py` holds the little
they share: `check`, `finish`, a colour stripper, and a stream that claims to
be a terminal.

`tests/run.py` gives each suite its own process. That is not fussiness: several
of them replace `socket.socket`, `shutil.get_terminal_size` or the keyboard for
their duration, and sharing an interpreter would let one suite's fakes decide
another suite's result.

### What is covered

| Suite | What it holds |
| --- | --- |
| `test_tally` | breakdowns, the direction split behind them, busiest pairs, longest flows, and the link speed floor against a brute-force sweep |
| `test_sequence_gaps` | learning how each exporter counts, and telling loss from reordering and restarts |
| `test_options_records` | options data kept out of the flow display, sampling rates read from every form exporters use |
| `test_keys`, `test_keys_end_to_end` | every keyboard control, and scripted keys driven through the real receive loop |
| `test_key_help` | the `?` listing, the table and the dispatch agreeing, and the reminder line pointing at a key that answers |
| `test_size_scale`, `test_size_window`, `test_size_observe` | the BYTES colour ramp, its sliding window, and what it ranges against |
| `test_sticky_header`, `test_sticky_resize`, `test_sticky_shutdown`, `test_sticky_toggle` | the scroll region, what a resize does to it, giving the terminal back, and the `k` key handing the margins to the status bar and taking them back |
| `test_status_lines`, `test_status_bar`, `test_status_shutdown` | what the bar says at every width, the rows it claims, and the two features sharing one scroll region |
| `test_flow_display` | the direction arrow, names in place of addresses, the mac line sitting under the columns it belongs to, a stored row drawn with its own time and its own names, and those names kept for the addresses the row draws |
| `test_templates` | a template spelled out the first time it arrives, a line for each resend after that, the shape again when an ID is redefined, and none of it without `--templates` |
| `test_flow_store` | the flow store: where the file goes by default, one row in and back out, writes held until the commit cadence, retention, and a flow with only post-NAT addresses stored under them |
| `test_search` | the stored flow search: each address held to its own side, port 0 and either port, a flow with only post-NAT addresses found by either box, a cursor that always advances and survives a prune, the time budget, the timeframe read in the collector's zone with a To through the end of its minute, and every sentence a search is answered with |
| `test_resume` | `--resume`: the tally, the traffic tables, the ring and a whole session read back exactly as they were saved, a template that needs no resend, a key kept only where the command line agrees, a damaged session met with a new one, and a collector killed hard and started again |
| `test_colour` | colour decided per reader, painted once and taken out again for whichever of the two refused it |
| `test_help_colour` | the help staying plain on 3.14, where argparse settles colour before this program can |
| `test_hosts_and_gradient` | the local host list, and the report ramp spanning the rows it prints |
| `test_summary_key` | the traffic summary printed on demand, and the clock it is dated by |
| `test_sticky_with_gradient` | the pinned header and the size ramp sharing one screen |
| `test_services` | the supplemental port names, the parser behind them, the system database keeping precedence, and the ephemeral floor pinned to where netflume actually puts it |
| `test_json_dest` | `--json` naming a file: the record in it and the table on the screen at the same time, the bare flag unchanged, appending across runs, and the switch words a settings file used to spell it with refused rather than opened |
| `test_config` | every option set in a file against the same option typed on the command line, the search order on platforms this machine is not, and a saved file read back |
| `test_country` | the database reader against files the suite writes itself, at all three record widths, and the flag reaching a flow row, the summary and `--json` while never reaching an address on this network |
| `test_qr` | the encoder against pinned symbols: the format information and its BCH check, the mask that was chosen, and the padding codewords no reader ever looks at |
| `test_readme_samples` | the transcripts this README quotes, against what the program prints today |
| `test_endpoints`, `test_top_talkers` | one definition of a flow's ends, both directions counted, and each address table split by direction |
| `test_traffic` | per address and per pair accounting, chiefly that a direction there is read from the endpoint rather than from the edge of the network, and that every table it keeps is bounded |
| `test_detail` | the flow details report, with its TCP flag names and its field labels held against netflume's own tables so an addition upstream fails here rather than arriving as a bare key |
| `test_web_feed` | the event bus: what it publishes, what it drops when a browser falls behind, and the greeting a late arrival gets |
| `test_web_server` | the stream against a real server: the greeting, the events, the watcher cap, and the exit summary reaching a browser that is still open; the shared code spliced into both pages; and the search route, with every refusal it gives |
| `test_web_security` | everything the web interface refuses: forged tokens, forged `Host` and `Origin` headers, paths that try to reach the filesystem, and keys the collector does not answer |
| `test_web_keys` | browser keys driven through the real receive loop, including the two `--json` interactions nobody would notice going wrong, and searches drawn there with nobody watching and nothing arriving |
| `test_container_warning` | which of the two web bind warnings is printed, and that guessing at a container only ever chooses prose |
| `test_size_end_to_end` | a real collector on loopback, fed real v5 datagrams, with the scale fixed and re-ranging |
| `test_version` | `--version`, and the package, pyproject and changelog agreeing about the number |
| `test_installer` | the real install script run into a temporary directory against fakes, and the command line each file it writes carries put back through nettail's own parser |

Nothing reaches the network except `test_size_end_to_end`, which starts a real
collector on the loopback interface, waits to be told the socket is bound, and
sends it NetFlow v5 datagrams; the two web suites, which bind a server on a port
the operating system picks and talk to it over loopback; `test_colour`, which
starts a real collector on ports the operating system picks and reads its
greeting back off the event stream; and `test_config`, which starts one on a
fixed loopback port to watch a setting reach the socket. Nothing leaves the
machine. Everything else drives the code in process with synthetic packets,
which is also the honest limitation: the exporters are imaginary, and how the
colours actually look still needs a human and a terminal. The page is checked
for what it must not contain rather than rendered, so the browser half wants a
human too.

---

## Limitations

- **No sFlow.** Different protocol, different wire format.
- **No IPv6 transport.** The collector socket is `AF_INET`, and so is the web
  interface. IPv6 addresses *inside* flow records are decoded fine, but the
  exporter has to reach the collector over IPv4.
- **Single-threaded receive.** One thread reads the socket, decodes, renders and
  answers keys. Fine for a home or small office link; under heavy load the right
  change is to move the socket read into its own thread feeding a bounded queue.
  `--web` adds threads, but none of them go near the socket or change any
  collector state: they read a queue and serve it, or for a search read the
  flow store through a read-only connection of their own, which is what keeps
  this claim true of the part that matters.
- **Persistence is on by default.** Every shown flow is written to a local
  SQLite file, which a backgrounded tab is replayed from when it comes back,
  which the page scrolls back into and which the search page searches, so a
  web reader is not forced to live entirely in the moment. `--flow-store off`
  turns it off. A browser opened late is still shown the banner, the current
  figures, and whatever retained rows the store can answer from.
- **The web interface has no TLS and no login.** A token in the URL over plain
  HTTP is enough for something bound to loopback and nowhere near enough for
  anything else. See [The web interface](#the-web-interface).
- **No IOC matching.** By design. See below.
- **Countries are as good as the file you supply, which is not very.** A
  database records where a block is registered or routed, not where a machine
  or a person is, and a CDN, an anycast address or a VPN each defeat it
  completely. Nothing ships and nothing is looked up over the network, so a run
  with no database marks nothing at all. See
  [Country marking](#country-marking).
- **Options data is read for sampling only.** Other exporter metadata carried in
  options records, such as interface names and application ID mappings, is
  decoded but not displayed.
- **Flow data is 5-tuple only.** No SNI, no JA3, no DNS names, no payload. If you need
  those, NetFlow is the wrong data source and a mirror port with Zeek is the right one.

---

## Extending it

`--json` exists so that matching, enrichment, and alerting can live in a
separate process. Keeping them out of the receive loop is deliberate, not laziness:
a blocking feed lookup in the hot path drops flows silently.

A reasonable next stage:

```bash
nettail --json | python3 ioc_match.py
```

where `ioc_match.py` holds threat intel indicators in a radix trie (feeds ship CIDRs,
so a hash set is the wrong structure), deduplicates on `(src_addr, dst_addr,
dst_port)` with a TTL cache, and tiers its sources by confidence rather than treating
them all equally.

Useful starting points for feeds, roughly in descending order of signal quality:

- abuse.ch Feodo Tracker, active botnet C2
- abuse.ch ThreatFox, filtered to confidence 75 and above
- Spamhaus DROP, hijacked and criminal-controlled netblocks
- Emerging Threats `compromised-ips.txt`

Log-only rather than alert-worthy: FireHOL levels 2 and 3, and any scanner or
brute-force list. Those are inbound-attacker lists, and an outbound match usually
means you hit shared hosting.

Behavioural signals available from flow data are generally better value than IP
reputation lookups, since most modern malware C2 rides infrastructure that will never
appear on a blocklist. Worth building, in rough order of yield:

1. **Beaconing.** Connection interval periodicity with jitter tolerance
2. **Never-before-seen destination ASN** for a given internal host
3. **Long-lived low-volume connections**, the classic tunnel signature
4. **Upload/download ratio inversion** on a host that normally only downloads

---

## License

MIT. Do what you want with it, and keep the notice. See [LICENSE](LICENSE).

One file in the package is somebody else's work. `nettail/flags.woff2`, the
country flags the browser view draws, is Twemoji artwork used under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), taken unchanged from
TalkJS's [country-flag-emoji-polyfill](https://github.com/talkjs/country-flag-emoji-polyfill),
whose build is MIT. `nettail/flags-licence` travels with it and says all of
that where the font is, which is what that licence asks for.
