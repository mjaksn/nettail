"""The stream itself: the greeting, the events, the cap, and the close.

Binds a real server on a port the operating system picks, and reads frames off
it with `urllib`. Every read carries a timeout and every server is stopped in a
`finally`, because a suite that hangs takes a CI job with it and this one runs
on nine of them.
"""
import base64
import datetime
import hashlib
import http.client
import ipaddress
import json
import os
import queue
import re
import socket
import sqlite3
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from harness import check, finish

from nettail import display, search, store, web
from nettail.feed import Feed
from nettail.web import (
    ASK_QUEUE_MAX,
    FILTER_MAX,
    HISTORY_ROWS,
    LOOKUP_QUEUE_MAX,
    MAX_CLIENTS,
    RESTORE_MAX,
    WebInterface,
    unpad,
)

TIMEOUT = 6.0

# A quoted single character used as an object key, which is how a hand-written
# table of keys looks and how nothing else in that function does.
KEY_LITERAL = r"""['"][a-z ]['"]\s*:"""


def open_stream(site, host=None):
    host = host or "127.0.0.1:%d" % site.port
    url = "http://%s/t/%s/events" % (host, site.token)
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"Host": host}), timeout=TIMEOUT)


def read_frames(stream, want, limit=200):
    """Pull frames off a stream until `want` of them have names, or it stops."""
    frames = []
    name = None
    for _ in range(limit):
        raw = stream.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace")
        if line.startswith("event: "):
            name = line[7:].strip()
        elif line.startswith("data: ") and name:
            frames.append((name, json.loads(line[6:])))
            name = None
            if len(frames) >= want:
                break
    return frames


# -- the padding a terminal needs, taken off before the browser sees it --
#
# `row_cells` pads every cell out to its column, because that is how a terminal
# makes a column. A table does not need it, and leaving it on made the browser's
# DESTINATION column ninety-six characters wide.
#
# The page used to trim it and could not: a coloured cell ends in its reset
# escape with the padding in front of that, so a trim anchored at the end of the
# string found no whitespace and removed nothing. SOURCE, the one cell
# deliberately left uncoloured, was the only endpoint that came out right.

check("padding comes off an uncoloured cell",
      unpad("192.168.1.10:51000" + " " * 78) == "192.168.1.10:51000")
check("and off a coloured one, which is the case that was broken",
      unpad("\033[36m8.8.8.8:443\033[0m".replace("\033[0m", " " * 79 + "\033[0m"))
      == "\033[36m8.8.8.8:443\033[0m")
check("through however many escapes trail it",
      unpad("\033[36mx" + " " * 9 + "\033[0m\033[2m\033[0m")
      == "\033[36mx\033[0m\033[2m\033[0m")
check("a cell with no padding is untouched",
      unpad("\033[2m...AP...\033[0m") == "\033[2m...AP...\033[0m")

# Leading spaces are how a right-aligned column aligns, so they stay.
check("leading spaces on a right aligned cell are kept",
      unpad("     12") == "     12")
check("even under colour",
      unpad("\033[38;5;71m    1.5K\033[0m") == "\033[38;5;71m    1.5K\033[0m")
check("and a cell of nothing but padding empties",
      unpad("      ") == "")

# -- the splice that puts the shared code into a page -----------------------
#
# Pure, so it is asked about here with strings rather than through a server.
# A marker missing or doubled is a page that would be served without the
# converter or with two of it, and either way the browser says nothing, so
# both are refused when the page is loaded rather than discovered in a tab.

STYLE_MARK = "/*@shared-style@*/"
SCRIPT_MARK = "/*@shared-script@*/"
check("the splice puts each shared file where its marker is",
      web.splice("a %s b %s" % (STYLE_MARK, SCRIPT_MARK), "S", "J")
      == "a S b J")
# The script holds `\x1b\[` and the like, which a replacement read as a
# pattern would mangle. What goes in has to go in as it is.
check("and puts it in as it is, backslashes and all",
      web.splice("%s|%s" % (STYLE_MARK, SCRIPT_MARK), r"\1\g<0>", r"\x1b\[")
      == r"\1\g<0>|\x1b\[")
for why, broken in (
        ("the style marker missing", "a %s" % SCRIPT_MARK),
        ("the script marker missing", "a %s" % STYLE_MARK),
        ("the style marker twice", "%s %s %s" % (STYLE_MARK, STYLE_MARK,
                                                 SCRIPT_MARK)),
        ("the script marker twice", "%s %s %s" % (STYLE_MARK, SCRIPT_MARK,
                                                  SCRIPT_MARK))):
    try:
        web.splice(broken, "S", "J")
        refused = False
    except ValueError:
        refused = True
    check("a page with %s is refused" % why, refused)

# There are two pages now, and a refusal that does not say which is a
# startup error somebody has to go looking for. The page is swapped for one
# with no markers in it by name, so what is pinned is load_page's message
# rather than the contents of any real page.
_real_packaged = web._packaged
web._packaged = lambda name: ("<style></style><script></script>"
                              if name == "unmarked.html" else _real_packaged(name))
try:
    web.load_page("unmarked.html")
    said = ""
except ValueError as exc:
    said = str(exc)
finally:
    web._packaged = _real_packaged
check("a page refused at load is named in the refusal",
      "unmarked.html" in said, repr(said))

bus = Feed()
asks = queue.Queue(maxsize=ASK_QUEUE_MAX)
lookups = queue.Queue(maxsize=LOOKUP_QUEUE_MAX)
site = WebInterface(bus, queue.Queue(maxsize=8), {"e"}, bind="127.0.0.1",
                    port=0, asks=asks, lookups=lookups)
url = site.start()


def post(route, payload, origin=None):
    """POST a json body to one of the control routes, and give back the code.

    Rather less than `test_web_security`'s poster, which has to forge a Host
    and a token as well. What is being checked here is what the route makes of
    a body it was given, so everything else about the request is right.
    """
    headers = {"Host": "127.0.0.1:%d" % site.port,
               "Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    request = urllib.request.Request(
        "http://127.0.0.1:%d/t/%s/%s" % (site.port, site.token, route),
        data=json.dumps(payload).encode("utf-8"), headers=headers,
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            return answer.status
    except urllib.error.HTTPError as exc:
        return exc.code


def post_raw(target, route, payload, origin=None):
    """POST to `target` and give back the code, the headers and the body.

    The search route answers in the response itself, refusals included, so
    unlike `post` this keeps what was said as well as the code.
    """
    there = "127.0.0.1:%d" % target.port
    headers = {"Host": there, "Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    request = urllib.request.Request(
        "http://%s/t/%s/%s" % (there, target.token, route),
        data=json.dumps(payload).encode("utf-8"), headers=headers,
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read()


def post_json(route, payload, to=None, origin=None):
    """POST a search and give back the code and the parsed answer.

    The answer is None when it was not json, which is what the refusals
    made before the search route is reached look like. Waits for the slot
    to come free before returning: it is released after the answer is
    written, so a check that posted again at once could find it still held
    and read a busy refusal that is no fault of the route.
    """
    target = to if to is not None else searching
    code, _headers, raw = post_raw(target, route, payload, origin)
    deadline = time.time() + TIMEOUT
    while target.search_slot.locked() and time.time() < deadline:
        time.sleep(0.01)
    try:
        return code, json.loads(raw.decode("utf-8"))
    except ValueError:
        return code, None


def get_raw(target, route):
    """GET a route from `target` and give back the code, the headers and body.

    A refusal is a code like any other here, so that a page that is not
    served yet fails the checks that read it rather than the whole suite.
    """
    there = "127.0.0.1:%d" % target.port
    request = urllib.request.Request(
        "http://%s/t/%s/%s" % (there, target.token, route),
        headers={"Host": there})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read()


def markers_in_place(name):
    """Whether a page on disk puts each shared file where it can only mean one
    thing: the style inside its style, the script inside its script and after
    the BASE the script reads.

    The splice counts the markers and nothing more, so two swapped round
    would put the converter in the stylesheet and the colours in the script,
    and the page would load and draw nothing, with no error anywhere.
    """
    package = os.path.dirname(os.path.abspath(web.__file__))
    try:
        with open(os.path.join(package, name), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False
    style = re.search(r"<style\b[^>]*>(.*?)</style>", text, re.S)
    script = re.search(r"<script\b[^>]*>(.*?)</script>", text, re.S)
    if style is None or script is None:
        return False
    inside = script.group(1)
    return (STYLE_MARK in style.group(1) and SCRIPT_MARK not in style.group(1)
            and SCRIPT_MARK in inside and STYLE_MARK not in inside
            and -1 < inside.find("var BASE =") < inside.find(SCRIPT_MARK))


check("starting reports a url", url.startswith("http://127.0.0.1:"))
check("with the token in the path", "/t/%s/" % site.token in url)
check("and the port it actually bound", ":%d/" % site.port in url)

try:
    # -- the page ---------------------------------------------------------

    host = "127.0.0.1:%d" % site.port
    page = urllib.request.urlopen(
        urllib.request.Request("http://%s/t/%s/" % (host, site.token),
                               headers={"Host": host}), timeout=TIMEOUT)
    raw = page.read()
    body = raw.decode("utf-8")
    check("the page is html", page.headers["Content-Type"].startswith("text/html"))
    check("and carries its policy", bool(page.headers["Content-Security-Policy"]))
    check("which forbids everything by default",
          "default-src 'none'" in page.headers["Content-Security-Policy"])
    check("the page is not cached", page.headers["Cache-Control"] == "no-store")
    check("no referrer leaves it", page.headers["Referrer-Policy"] == "no-referrer")
    outside = body.replace("http://www.w3.org", "")
    check("the page reaches for nothing outside itself",
          "//fonts." not in outside and "http://" not in outside)
    # Everything off the wire is a string somebody on this network chose: a
    # hostname is whatever answered the reverse lookup, the mDNS query or the
    # NetBIOS probe. So the page has to put those characters on screen as
    # characters. Assigning any of it as markup is the classic hole in a web
    # front end bolted onto a network tool, and this is the check that says it
    # has not been opened. The word itself appears in a comment there, which is
    # why what is looked for is an assignment rather than a mention.
    for hole in (r"innerHTML\s*=", r"outerHTML\s*=", r"insertAdjacentHTML",
                 r"document\.write", r"\.srcdoc", r"eval\("):
        check("the page never builds markup: %s" % hole,
              re.search(hole, body) is None)

    # Nor does it build a selector out of anything it was given. A keystroke is
    # whatever the reader pressed, and a quote or a backslash pasted into an
    # attribute selector makes it invalid, so querySelector throws and takes
    # the handler with it. A literal selector is fine; a concatenated one is
    # the same class of mistake as building markup, so it is checked here.
    check("nor a selector out of what it was given",
          re.search(r"querySelector(All)?\s*\([^)]*\+", body) is None)

    # -- and no list of which keys are settings ---------------------------
    # `setToggles` used to hold one, of four, so b, n, p, g and h never lit
    # however they were pressed. Nothing failed then and nothing would fail
    # now: a key absent from a table written over there is invisible rather
    # than wrong, which is exactly the failure a grep is good for. What the
    # page may do is look a key up in what the collector sent; what it may
    # not do is name one itself. Blunt in the way the markup check above is
    # blunt, and for the same reason.
    start = body.find("function setToggles(")
    check("the page has a setToggles to check", start != -1)
    inside = body[start:body.find("\n  }", start)]
    check("which names no key of its own",
          re.search(KEY_LITERAL, inside) is None,
          "a key written here is a second list of the settings")
    check("and reads the collector's answer instead",
          "payload.toggles" in body)

    # -- the fixed table layout, and what it must not reach ---------------
    # The flow table is laid out from the widths COLUMNS names, which is what
    # keeps an append from costing a pass over every row already on the page.
    # The dialog builds tables of its own with no colgroup and no widths, and
    # a fixed layout gives such a column an equal share of the panel, so the
    # rule has to name the table it means. It began as a bare `table` selector
    # written a release before the dialog existed, and nothing failed: no test
    # here draws, so both halves are greps.
    check("the flow table is laid out fixed",
          re.search(r"#flows\s*\{[^}]*table-layout:\s*fixed", body) is not None,
          "the performance fix is gone or has been renamed")
    check("and nothing else in the page is",
          re.search(r"(?<!#flows)\btable\s*\{[^}]*table-layout", body) is None,
          "a bare selector reaches the dialog's tables too")
    check("the flow table carries the id the rule names",
          re.search(r"<table\s+id=\"flows\"", body) is not None)
    check("and the head is built from the widths the greeting carried",
          "col.width" in body and "colgroup.appendChild" in body,
          "the colgroup is what the fixed layout is fixed at")

    # -- the flags font ---------------------------------------------------
    # The one file this interface serves that is not a page, and the exception
    # to each page being a single file. It is asked for through BASE like the
    # stream and the key route, because the page answers at two addresses, with
    # and without the trailing slash, and a relative url in CSS would resolve
    # against whichever one the reader arrived by.
    check("the page asks for the font through BASE, not relatively",
          re.search(r"BASE\s*\+\s*['\"]/flags\.woff2", body) is not None,
          "a relative url breaks on one of the two addresses the page "
          "answers at")
    check("and registers it for the flag letters and nothing else",
          "U+1F1E6-1F1FF" in body)
    # And asks for it only when the collector says it is marking countries. An
    # eager load is what this replaced: FontFace.load() fetches when it is
    # called, so a page that built the face at startup sent 78 KB to every
    # browser watching a run that will never draw a flag.
    check("and asks for it only when there are flags to draw",
          re.search(r"payload\.countries\s*\)\s*\{\s*wantFlags\(\)", body)
          is not None, "the fetch has to hang off the status")
    check("and asks in one place, so there is one place to be wrong",
          body.count("new FontFace(") == 1, str(body.count("new FontFace(")))
    check("the policy lets it fetch that font, and only from here",
          "font-src 'self'" in page.headers["Content-Security-Policy"])

    # -- one copy of what the two pages share -----------------------------
    # The colour converter, the credit link, the font loader and the base
    # style live in two files of their own and are spliced into a page when
    # it is loaded, so that the search page draws a row exactly as this one
    # does without a second copy of the code to fall out of step with it.
    # Everything above greps what is served, which is the spliced page, and
    # that is the point: a grep of the file on disk would pass for code that
    # no longer lives there.
    package = os.path.dirname(os.path.abspath(web.__file__))

    def packaged(name):
        with open(os.path.join(package, name), encoding="utf-8") as handle:
            return handle.read()

    shared_script = packaged(web.SHARED_SCRIPT_FILE)
    shared_style = packaged(web.SHARED_STYLE_FILE)
    on_disk = packaged(web.PAGE_FILE)
    check("the converter is in the served page exactly once",
          body.count("function ansi(") == 1, str(body.count("function ansi(")))
    check("and it comes from the shared script",
          "function ansi(" in shared_script)
    pages = [name for name in os.listdir(package) if name.endswith(".html")]
    check("and from no page on disk",
          not any("function ansi(" in packaged(name) for name in pages),
          repr(pages))
    check("no marker is left in what is served",
          "/*@shared-style@*/" not in body and "/*@shared-script@*/" not in body
          and "@shared-" not in body)
    check("the page served is the page load_page assembles",
          web.load_page("web.html") == body)

    # Every function the page had, once. A splice that put the shared code in
    # twice, or a move that left a copy behind, is a second definition that
    # quietly wins, and nothing in the browser would say so.
    declared = re.findall(r"function\s+([A-Za-z_$][\w$]*)\s*\(", body)
    check("no function is declared twice in the served page",
          len(declared) == len(set(declared)),
          repr(sorted({n for n in declared if declared.count(n) > 1})))
    for name in ("SGR", "cube", "ansi", "creditLink", "askedForFlags",
                 "wantFlags"):
        spelled = r"(?:function\s+%s\s*\(|var\s+%s\s*=)" % (name, name)
        check("%s is defined once in what is served" % name,
              len(re.findall(spelled, body)) == 1)
        check("and only in the shared script, not the page on disk: %s" % name,
              re.search(spelled, shared_script) is not None
              and re.search(spelled, on_disk) is None)

    def rule_heads(css):
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        return [head.strip() for head in re.findall(r"([^{};]+)\{", css)]

    served_style = "".join(re.findall(r"<style\b[^>]*>(.*?)</style>", body, re.S))
    heads = rule_heads(served_style)
    # `*` heads two rules and `:root` two, one for each colour scheme, and
    # both were so before the style was shared. Anything else heading two
    # rules is a rule that arrived twice.
    twice = sorted({h for h in heads if heads.count(h) > 1} - {"*", ":root"})
    check("no other selector heads two rules in the served style",
          not twice, repr(twice))
    page_heads = set(rule_heads("".join(
        re.findall(r"<style\b[^>]*>(.*?)</style>", on_disk, re.S))))
    for head in rule_heads(shared_style):
        check("the shared rule %s is served" % head, head in heads)
        check("and is not also in the page on disk: %s" % head,
              head not in page_heads)

    # The policy is computed from the assembled page, so its hashes have to
    # be of the bytes a browser is actually handed. Hashed here from the
    # response rather than through the module's own pattern, so that the two
    # are not the same mistake made twice.
    policy = page.headers["Content-Security-Policy"]
    blocks = re.findall(rb"<(script|style)\b[^>]*>(.*?)</\1>", raw, re.S | re.I)
    check("the served page has its style and its script inline",
          sorted(tag.lower() for tag, _ in blocks) == [b"script", b"style"],
          repr([tag for tag, _ in blocks]))
    for tag, inline in blocks:
        token = "'sha256-%s'" % base64.b64encode(
            hashlib.sha256(inline).digest()).decode("ascii")
        check("the policy names the served %s by its hash" % tag.decode(),
              "%s-src %s" % (tag.decode().lower(), token) in policy, policy)
    check("and names nothing else",
          policy.count("'sha256-") == len(blocks), policy)

    # The shared script reads a BASE it does not define, and the page has to
    # have defined it by the time that line runs, so it is the page's own
    # definition that comes first in what is served.
    check("the shared script reads BASE",
          "BASE +" in shared_script)
    check("and leaves defining it to the page",
          re.search(r"\bvar\s+BASE\b|\bBASE\s*=[^=]", shared_script) is None)
    check("which defines it before the shared script uses it",
          -1 < body.find("var BASE =") < body.find("function wantFlags("))
    check("the live page puts each marker inside the block it belongs in",
          markers_in_place(web.PAGE_FILE))

    # The way to the search page, shown only when the greeting says there is
    # a store to search. Asked of the greeting rather than assumed, so a tab
    # kept open across a restart without a store loses the link with it.
    check("the live page has a link to the search page",
          re.search(r'<a[^>]*id="searchLink"[^>]*\shidden', body) is not None)
    check("and shows it on what the greeting says",
          "hello.search" in body)
    check("addressed through BASE like everything else",
          re.search(r'BASE\s*\+\s*"/search"', body) is not None)
    # Every colour the style reads is a variable some rule in it sets, which
    # is what a variable that moved one way and a reader that stayed would
    # break, and a browser would fall back to the initial value in silence.
    used = set(re.findall(r"var\((--[\w-]+)\)", body))
    defined = set(re.findall(r"(--[\w-]+)\s*:", served_style))
    check("every variable the page reads is defined in what is served",
          bool(used) and used <= defined, repr(sorted(used - defined)))

    font = urllib.request.urlopen(
        urllib.request.Request("http://%s/t/%s/flags.woff2" % (host, site.token),
                               headers={"Host": host}), timeout=TIMEOUT)
    body_font = font.read()
    check("the font is served", font.status == 200)
    check("as a woff2", font.headers["Content-Type"] == "font/woff2")
    check("and is one", body_font[:4] == b"wOF2", repr(body_font[:4]))
    check("and is the whole of it, rather than a truncated read",
          len(body_font) == len(site.font) > 20000, str(len(body_font)))
    # Everything else here is no-store, which is right for a live view. This
    # is part of the release rather than the run: it cannot change while the
    # process lives, and a new one comes with a new version and a new token.
    check("it is cached, unlike everything else here",
          "immutable" in (font.headers["Cache-Control"] or ""),
          repr(font.headers["Cache-Control"]))
    check("and is not sniffed for a type of its own",
          font.headers["X-Content-Type-Options"] == "nosniff")

    # Behind the token like every other route. A font is only a font, but an
    # unguarded one answers a scanner that never had the token and says what
    # this is.
    try:
        urllib.request.urlopen(
            urllib.request.Request(
                "http://%s/t/%s/flags.woff2" % (host, "not-the-token"),
                headers={"Host": host}), timeout=TIMEOUT)
        check("the font is behind the token", False, "it was served")
    except urllib.error.HTTPError as exc:
        check("the font is behind the token", exc.code == 404, str(exc.code))

    # What a page whose stream was refused asks, since a browser hides why.
    # Nothing in the answer but its status, and each status means one thing:
    # this is the one a collector that is up and open gives.
    ping = urllib.request.urlopen(
        urllib.request.Request("http://%s/t/%s/ping" % (host, site.token),
                               headers={"Host": host}), timeout=TIMEOUT)
    check("a ping to a collector that is up answers with no content",
          ping.status == 204, str(ping.status))
    check("and says nothing worth keeping",
          ping.headers["Cache-Control"] == "no-store",
          repr(ping.headers["Cache-Control"]))
    # And a token from before a restart meets the gate in front of every
    # route, which is how the page tells it from a collector still starting.
    try:
        urllib.request.urlopen(
            urllib.request.Request(
                "http://%s/t/%s/ping" % (host, "not-the-token"),
                headers={"Host": host}), timeout=TIMEOUT)
        check("a ping with another token is refused", False, "it was answered")
    except urllib.error.HTTPError as exc:
        check("a ping with another token is refused", exc.code == 404,
              str(exc.code))

    # A response that is not a 200 fails an EventSource permanently: the state
    # goes to CLOSED rather than CONNECTING, so the retry branch never sees it.
    # Handling only CONNECTING left the reader on "connecting" for ever with
    # the server's explanation going nowhere, which is exactly what the fifth
    # tab gets when MAX_CLIENTS turns it away with a 503 that says so.
    check("the page notices a connection that was refused outright",
          "EventSource.CLOSED" in body)
    # A browser hides the status of a refused stream, so the page asks the
    # collector which refusal it was. A restart is one of them, on its way
    # down, and has to be waited out rather than given up on. A full cap is
    # the one waiting cannot fix, and moves the indicator off connecting.
    check("and asks the collector why", "whyRefused()" in body
          and 'BASE + "/ping"' in body)
    check("giving up only on a full cap", 'stopTrying("gone", "refused"' in body
          and body.count("stopTrying(") == 2, str(body.count("stopTrying(")))
    # A 404 is either a token from before the restart or a proxy answering
    # for a container that is down, and only the first is for good. The page
    # says what the first would mean, once, and goes on asking slowly, which
    # reconnects by itself in the second.
    check("an address nothing knows is said once and then waited out",
          "unknownTold" in body
          and 'retryLater("the collector does not know this address")' in body)
    # The answer to a ping can arrive after the tab has reconnected another
    # way, and acting on it then would close a stream that is working.
    start = body.find("function whyRefused(")
    inside = body[start:body.find("\n  }\n", start)]
    check("an answer about a refused stream leaves a newer one alone",
          inside.count("if (stream || gaveUp) { return; }") == 2,
          str(inside.count("if (stream || gaveUp) { return; }")))
    # A collector being restarted is unreachable for as long as the restart
    # takes, which a stop and a later start can make hours. The page gave up
    # after five failures once, and a tab left open across a restart then had
    # to be reloaded to see a session the collector had kept for it.
    check("the page never gives up on a collector that is not answering",
          "failures >= 5" not in body and "DOWN_AFTER" in body)
    check("and a retry it schedules itself waits for a hidden tab to come back",
          "document.hidden) { return; }" in body)
    # A restart is told from a dropped connection by the run id in the
    # greeting, and only a greeting after the first can be a restart.
    check("the page tells a restart from a dropped connection",
          "greeted && !!hello.run && hello.run !== runId" in body)
    # And reads what the greeting says about how the process was started in
    # one place for both, so a field added to one cannot be left behind by a
    # tab kept open across a restart.
    check("the first greeting and a restart's are read by one function",
          body.count("function takeGreeting(") == 1
          and body.count("takeGreeting(hello);") == 2
          and body.count("readonly = !!hello.readonly") == 1,
          str(body.count("takeGreeting(hello);")))

    # A tab in the background gives up its stream, because a browser that is
    # not running the page goes on buffering what arrives until the tab is
    # killed for memory. Three separate things ask for it and none of them
    # covers the others: the visibility flag misses a window that is merely
    # starved, the clock watcher cannot run inside a freeze, and the freeze
    # event does not fire for a tab that is only being scheduled seldom. None
    # of this executes here, so these are greps, blunt in the same way the
    # markup checks above are blunt: a quiet deletion of any one of them would
    # otherwise fail nothing and be found again the hard way.
    for trigger, why in (
            (r'addEventListener\(\s*"visibilitychange"', "the tab is hidden"),
            (r'addEventListener\(\s*"freeze"', "the browser freezes it"),
            (r'setInterval\(', "its own clock runs late")):
        check("the page gives the stream up when %s" % why,
              re.search(trigger, body) is not None)
    check("and the grace before it does is not an accident",
          "HIDE_GRACE" in body)

    # The clock watcher is the one cause that can park a tab which is plainly
    # in front of somebody, after a laptop wake or a long stall, so the
    # indicator has to have something to say that is not "in the background".
    check("a tab paused because it was not being run says so",
          "paused, this tab was not being run" in body)
    check("and one paused in the background says that instead",
          "paused in the background" in body)

    # A refusal the page gives up on leaves a dead EventSource behind. Left
    # assigned, it reads as a live stream to anything that checks, and the
    # clock watcher would park it, take the notice off the indicator and
    # reconnect into whatever refused it. Both refusals tell the reader what
    # to do instead, so the page has to mean it. A name is a blunt
    # thing to grep for, but nothing here runs the page, and the alternative
    # is a rule that fails nowhere when it is dropped.
    check("the page records having stopped trying", "gaveUp" in body)
    check("and ignores stale errors from an old stream",
          "currentConnection(es)" in body and
          "if (!currentConnection(es)) { return; }" in body)

    # What arrives on the stream waits for an animation frame and goes on in
    # one append. `toTail` reads `scrollHeight`, which lays the table out, and
    # a table lays out whole, so a row appended per event meant a pass over the
    # whole history; a reconnect, which arrives as a backlog inside a single
    # task, was thousands of those passes and looked from the outside like a
    # frozen tab. Nothing here runs the page, so this is greps again: that the
    # page waits for a frame, and that there is one place a row can reach the
    # table. The second is the one that rots quietly, because an append put
    # back anywhere else works perfectly well until the link is busy.
    check("the page applies what arrives on a frame",
          "requestAnimationFrame" in body)
    start = body.find("function paint(")
    end = body.find("\n  function ", start + 1)
    check("and paint is where a row goes on", start != -1 and end != -1)
    inside, outside = body[start:end], body[:start] + body[end:]
    check("which is the only place one does",
          "rows.appendChild(" in inside and "rows.appendChild(" not in outside)
    # A clear has to take the queue behind it with it. Rows already waiting
    # were on their way to a table the reader has just emptied, and letting
    # them land afterwards would answer the key with the rows it was pressed
    # to be rid of.
    check("a clear empties what is queued behind it", "pendingClear" in body)

    # -- scrolling back in time --------------------------------------------
    #
    # Older rows go on at the other end of the table, and that is the one
    # insertion that does not go through the frame queue: it reorders none
    # of the appends the queue keeps in order. It has to stay the only one,
    # for the reason the append has to, so it is grepped for the same way.
    # And the page puts the scroll position back itself after a prepend, so
    # the browser's own anchoring has to be off or the view moves twice.
    start = body.find("function prependHistory(")
    inside = body[start:body.find("\n  function ", start + 1)]
    check("older rows are prepended in one place",
          body.count("rows.insertBefore(") == 1 and "rows.insertBefore(" in inside)
    check("with the browser's own scroll anchoring off",
          "overflow-anchor: none" in body)
    check("how many rows an answer carries comes from the greeting",
          "hello.history_rows" in body)
    # A cursor is only right under the term it was produced under, and a
    # walk that reached the start did so under that term too, so a filter
    # change starts the walk again.
    start = body.find("function filterTook(")
    inside = body[start:body.find("\n  function ", start + 1)]
    check("a filter change starts the history walk again",
          "historyCursor = null" in inside and "historyDone = false" in inside)
    # The line saying the start was reached is only true under the term that
    # reached it, and left on the page it would end up mid-history once the
    # new term's older rows were put on above it.
    check("and takes the line saying the start was reached off the page",
          "dropHistoryStart()" in inside)
    # And a store the collector could not read is not the start of the
    # history: the page has to tell the two apart.
    check("and a failed answer is not taken for the start of the history",
          "payload.failed" in body)
    check("and the page asks on the history route", '"/history"' in body)
    # An answer is matched to its ask by an id the page gave it, never by the
    # row it named: after a filter change the next ask usually names the same
    # row, and the old term's answer would pass for the new one's.
    start = body.find("function askHistory(")
    inside = body[start:body.find("\n  function ", start + 1)]
    check("each scroll up is sent with an id of its own",
          "historyAskId += 1" in inside and "ask: ask" in inside
          and "historyAsked = before" not in inside)
    # Rows dropped from the newest end while the reader is up in the history
    # are fetched again through the replay a returning tab gets, which has to
    # start after the newest row the page still holds rather than the newest
    # it was sent. Both `resync` and `park` have to work that out.
    start = body.find("function resync(")
    inside = body[start:body.find("\n  function ", start + 1)]
    # Through the delayed reconnect and not a fresh `connect()` in the same
    # breath as the close: the collector frees a watcher's place when its
    # pump next looks, so at the cap an immediate reconnect is a fifth
    # connection, refused, and the refusal ends the tab.
    check("coming back to the tail replays what was dropped meanwhile",
          "lastIngestId = newest" in inside and "reconnectSoon()" in inside
          and "connect()" not in inside.replace("reconnectSoon()", ""))
    start = body.find("function park(")
    inside = body[start:body.find("\n  function ", start + 1)]
    check("and so does a tab parked while up in the history",
          "droppedNewest" in inside and "newestIngest()" in inside)

    # -- the flow details dialog ------------------------------------------
    #
    # Nothing here runs the page, so these are greps again, and each is for a
    # rule that fails nothing at all when it is quietly dropped.
    check("a row opens a dialog rather than a panel", "showModal(" in body)
    check("through one listener on the table rather than one per row",
          re.search(r'rows\.addEventListener\(\s*"click"', body) is not None)
    # Typing x into the dialog would otherwise clear the table underneath the
    # very row the dialog was opened from.
    check("and no keystroke is forwarded while it is open",
          re.search(r"if \(detail\.open\)\s*\{\s*return;", body) is not None)
    # A dialog left open over a parked stream would sit on "asking the
    # collector" until the tab came back, since the answer comes back there.
    check("parking the stream closes it", "detail.close()" in body)
    # The interval starts when the dialog opens and has to stop when it
    # closes, or two open-and-close cycles leave two timers asking.
    check("the dialog asks again on a clock", "setInterval(askAgain" in body)
    check("and the clock is stopped", "clearInterval(" in body)
    check("on whichever way it was closed, through one close listener",
          re.search(r'detail\.addEventListener\(\s*"close"', body) is not None)
    check("the cadence comes from the collector rather than the page",
          "detail_refresh" in body)
    # Every value and every table cell arrives painted, in the escape codes a
    # flow row already carries, because the colour is the collector's to
    # decide for the reason the columns and the buttons are. Assigned straight
    # into textContent the codes would appear on the page as characters, and
    # nothing at either end would fail, so it is a grep.
    check("a fact's value is rendered through the ansi converter",
          re.search(r"value\.appendChild\(ansi\(", body) is not None)
    check("and so is every cell of a table in the dialog",
          re.search(r"td\.appendChild\(ansi\(", body) is not None)

    # The down arrow works the Follow box, and is the one key the page answers
    # by itself: following the tail is the tab's business and the collector has
    # no name for it, so it is in neither KEYS nor the greeting and nothing on
    # the control route would notice it going. Greps again, and three of them,
    # because each half of this is quiet when it breaks. Answered below the
    # readonly guard it would stop working on the display-only collector whose
    # reader most wants it; without preventDefault the browser scrolls, the
    # scroll handler reads the position back into the box, and at the tail that
    # puts the tick straight back on.
    opens = body.find('document.addEventListener("keydown"')
    ends = body.find("// ---- the stream", opens)
    handler = body[opens:ends]
    arrow = handler.find('event.key === "ArrowDown"')
    check("the down arrow is answered by the page", opens != -1 and arrow != -1)
    # Scoped to the branch and not to the rest of the handler, which has a
    # preventDefault of its own for the keys that do go to the collector: read
    # to the end and the check the arrow's own guard is here for would pass
    # with that guard deleted, which is the whole failure it is written for.
    branch = handler[arrow:handler.find("if (readonly)")]
    check("and by working the Follow box rather than by sending a key",
          "followBox.click()" in branch)
    check("and it takes the browser's own scrolling out of the way",
          "event.preventDefault()" in branch)
    check("it is answered before the guard that keeps keys off a "
          "display-only collector",
          -1 < arrow < handler.find("if (readonly)"))
    check("and before the one that hands a keystroke to a focused box",
          arrow < handler.find('tagName === "INPUT"'))
    # The dialog guard is the one thing above it. A dialog owns the reader's
    # keystrokes and the arrow scrolls what is in it, so Follow is not worked
    # from behind one.
    check("but below the guard that leaves everything to an open dialog",
          -1 < handler.find("if (detail.open)") < arrow)

    # -- the filter box ---------------------------------------------------
    #
    # A term typed beside the Keys button goes to the collector, which then
    # sends this tab only the flows it names. Greps again, since nothing here
    # runs the page, and each is for a way of breaking it that would look fine
    # on a quiet link.
    check("the page has a filter box", re.search(r'<input[^>]*id="filter"', body)
          is not None)
    # The collector matches, so the page must not. It keeps a record for each
    # flow a tab was sent, and a page quietly throwing some away would put the
    # records of its own rows back at the mercy of flows it hid.
    check("the page sends its term to the collector",
          re.search(r'BASE\s*\+\s*"/filter"', body) is not None)
    check("and arrives with it on a reconnect",
          "filter=" in body and "var term = reconnectTerm()" in body
          and "encodeURIComponent(term)" in body)
    # A reconnect asks for the term the reader wants, not the last one the
    # collector accepted: a stream that drops while a request is out would
    # otherwise come back under a filter already left. Only a term within the
    # greeting's limit, since a stream refused over one is never retried.
    start = body.find("function reconnectTerm(")
    inside = body[start:body.find("\n  }", start)]
    check("a reconnect asks for the wanted term, where the collector would take it",
          start != -1 and "filterWanted.length <= filterMax" in inside
          and "filterAccepted" in inside)
    # A browser retries a dropped stream with the address it first opened, so
    # a filter confirmed since would be missing from the subscription the
    # retry makes, and the replay would start after whatever row was newest
    # back then: rows the page already has, or none at all. So the page does
    # every retry itself, and `connect` builds the address afresh.
    start = body.find("es.onerror")
    inside = body[start:body.find("\n    };", start)]
    connecting = inside[inside.find("EventSource.CONNECTING"):]
    check("a dropped stream is always retried by the page, not the browser",
          start != -1 and "es.close();" in connecting
          and "retryLater();" in connecting
          and "reconnectTerm()" not in connecting)
    check("from the term wanted and the newest row held now",
          "var term = reconnectTerm()" in body
          and 'params.push("after=" + encodeURIComponent(String(lastIngestId)))'
          in body)
    # And a term applied while the browser's own retry is still pending takes
    # that retry over, since the retry would come back under the old term.
    start = body.find("function applyFilter(")
    inside = body[start:body.find("\n  }", start)]
    check("a term applied while a dropped stream waits to retry takes the retry "
          "over", "EventSource.CONNECTING" in inside and "reconnectSoon()" in inside)
    # One request at a time. Each is answered on its own thread, so two sent
    # together can reach the feed's lock in either order and leave the tab
    # under the term typed first. Nothing here runs the page, so it is the
    # guard that is grepped for.
    start = body.find("function sendFilter(")
    inside = body[start:body.find("\n  }", start)]
    check("and sends it one request at a time, so terms cannot cross",
          start != -1 and "if (filterSending" in inside
          and "filterSending = true" in inside)
    start = body.find("function addFlow(")
    inside = body[start:body.find("\n  }", start)]
    check("and draws every flow it is sent without looking at it",
          start != -1 and "filter" not in inside.lower()
          and "payload.terms" not in body)
    # The note goes on when the collector says the filter took, because that
    # event is the line in the stream between the old filter and the new.
    check("the note follows the collector's filter event, not the POST",
          re.search(r'addEventListener\(\s*"filter"', body) is not None
          and "function filterTook(" in body)
    # Enter is listened for directly. A search box may answer it with its own
    # `search` event and no `change`, and the box is documented as applying on
    # Enter.
    check("Enter applies the filter without waiting for the box to lose focus",
          re.search(r'filterBox\.addEventListener\(\s*"keydown"[^}]*"Enter"[^}]*'
                    r"applyFilter\(\)", body) is not None)
    # The page answers the down arrow above its guard for a focused input, so
    # that it works on the Follow box itself. Typed into the filter box, the
    # arrow would toggle Follow as well, so the box keeps it.
    start = body.find('filterBox.addEventListener("keydown"')
    inside = body[start:body.find("\n  });", start)]
    check("and the down arrow typed in the box stays in the box",
          start != -1 and '"ArrowDown"' in inside
          and "event.stopPropagation()" in inside
          and "preventDefault" not in inside)
    # A refused term is put back in the box as well as in what the page wants,
    # so the box never reads a term the collector is not filtering on.
    start = body.find("function sendFilter(")
    inside = body[start:body.find("\n  }", start)]
    check("a refused term is taken back out of the box",
          "filterBox.value = filterAccepted" in inside)
    # But a request whose answer never came is not a refusal: the collector
    # sets the filter before it answers, so the term may already be in force.
    # The catch must not take the path that puts the old term back.
    catch = inside[inside.find(".catch("):]
    check("and a lost answer is not treated as a refusal",
          'done(null, "could not reach' in catch)
    # There from the start. It needs nothing the greeting carries, and it was
    # hidden until one arrived, so a page without a greeting had no box. Nor is
    # it anywhere near buildKeys, which hides what belongs to the collector's
    # keys under --web-readonly: filtering changes nothing there and a
    # display-only view is still worth narrowing.
    tag = re.search(r'<input[^>]*id="filter"[^>]*>', body)
    check("the box is not hidden waiting for anything",
          tag is not None and not re.search(r"\shidden\b", tag.group(0))
          and "filterBox.hidden" not in body, tag.group(0) if tag else "")
    start = body.find("function buildKeys(")
    inside = body[start:body.find("\n  }", start)]
    check("and is not tied to whether keys are taken", "filterBox" not in inside)

    # -- the greeting -----------------------------------------------------

    bus.set_hello({
        "nettail": "0.1.2",
        "banner": "Listening for NetFlow/IPFIX",
        "columns": [{"name": "TIME", "align": "<"},
                    {"name": "BYTES", "align": ">"}],
        "keys": [{"key": "e", "doc": "show only public flows"}],
        "readonly": False,
    })
    bus.status({"shown": {"flows": "0"}})

    stream = open_stream(site)
    try:
        frames = read_frames(stream, 1)
        check("a stream opens with a greeting", frames[0][0] == "hello")
        hello = frames[0][1]
        check("naming the version", hello["nettail"] == "0.1.2")
        check("carrying the banner", "Listening" in hello["banner"])
        check("the columns the terminal uses", hello["columns"][0]["name"] == "TIME")
        check("their alignments too", hello["columns"][1]["align"] == ">")
        check("and the keys a browser may press", hello["keys"][0]["key"] == "e")
        check("with the status as it stands",
              hello["status"]["shown"]["flows"] == "0")

        # -- events ------------------------------------------------------

        bus.flow({"cells": ["10:00:00", "1.5K"], "record": {"proto": 6}})
        bus.prose("notice", "\033[33msomething\033[0m")
        bus.clear()
        frames = read_frames(stream, 3)
        kinds = [name for name, _payload in frames]
        check("a flow reaches the stream", "flow" in kinds)
        check("so does prose", "prose" in kinds)
        check("and a clear", "clear" in kinds)

        by_name = dict(frames)
        check("the flow carries its cells",
              by_name["flow"]["cells"] == ["10:00:00", "1.5K"])
        check("and the record behind them",
              by_name["flow"]["record"]["proto"] == 6)
        check("prose keeps its kind", by_name["prose"]["kind"] == "notice")
        check("and its escape codes, so the browser sees what the terminal saw",
              "\033[33m" in by_name["prose"]["text"])

        # -- asking about a flow -----------------------------------------
        #
        # The route a click goes out on. It changes nothing, so it is allowed
        # under --web-readonly, which `test_web_security` pins beside the
        # refusal the key route gets there. Everything in the body is text off
        # the wire that ends up in a report published to every browser
        # watching, so all of it is checked at this boundary rather than where
        # the report is built.

        check("a well formed question is accepted",
              post("detail",
                   {"ask": 1, "n": 2,
                    "ends": ["192.168.1.10", "8.8.8.8"]}) == 200)
        check("and reaches the queue the receive loop drains",
              asks.get_nowait() == (1, 2, ("192.168.1.10", "8.8.8.8")))
        check("a question about a flow that is gone still names its ends",
              post("detail", {"ask": 2, "n": None,
                              "ends": ["192.168.1.10", None]}) == 200)
        check("with the missing half kept as nothing",
              asks.get_nowait() == (2, None, ("192.168.1.10", None)))
        # An address is parsed and written back out, so that a browser that
        # spells one differently from the decoder does not ask about a key
        # that cannot be in the tally.
        check("an IPv6 address is normalised on the way through",
              post("detail", {"ask": 3, "n": None,
                              "ends": ["2001:0DB8:0000:0000:0000:0000:0000:0001",
                                       None]}) == 200
              and asks.get_nowait()[2][0] == "2001:db8::1")
        # And the spelling netflume decodes into survives untouched, which is
        # the case that actually happens: what the page sends back is what the
        # collector sent it in the first place.
        decoded = str(ipaddress.IPv6Address(
            bytes.fromhex("00000000000000000000ffffc0a8010a")))
        check("and the decoder's own spelling comes back as itself",
              post("detail", {"ask": 4, "n": None,
                              "ends": [decoded, None]}) == 200
              and asks.get_nowait()[2][0] == decoded, decoded)

        for name, payload in (
            ("an ask that is not a number", {"ask": "one"}),
            ("an ask that is a bool", {"ask": True}),
            ("a negative ask", {"ask": -1}),
            ("an enormous ask", {"ask": 2 ** 80}),
            ("no ask at all", {"n": 1}),
            ("a serial that is not a number", {"ask": 1, "n": "two"}),
            ("a serial that is a bool", {"ask": 1, "n": False}),
            ("ends that are not a pair", {"ask": 1, "ends": ["10.0.0.1"]}),
            ("ends that are not a list", {"ask": 1, "ends": "10.0.0.1"}),
            ("an end that is not an address",
             {"ask": 1, "ends": ["not-an-address", None]}),
            ("an end that is a hostname",
             {"ask": 1, "ends": ["evil.example.com", None]}),
            ("an end that is far too long",
             {"ask": 1, "ends": ["1" * 200, None]}),
            ("a field this route does not know",
             {"ask": 1, "n": 1, "ends": [None, None], "extra": 1}),
            ("a body that is not an object", [1, 2, 3]),
        ):
            got = post("detail", payload)
            check("the detail route refuses %s" % name, got == 400,
                  "got %r" % (got,))
        check("nothing refused reached the queue", asks.empty(),
              repr(list(asks.queue)))

        check("a foreign origin is refused here too",
              post("detail", {"ask": 1, "n": 1, "ends": [None, None]},
                   origin="http://evil.example.com") == 403)
        check("and a matching one is not",
              post("detail", {"ask": 1, "n": 1, "ends": [None, None]},
                   origin="http://127.0.0.1:%d" % site.port) == 200)
        asks.get_nowait()

        # A queue the receive loop is not draining is refused rather than
        # waited on, which is the one thing a request thread may never do.
        while not asks.full():
            asks.put_nowait((0, None, (None, None)))
        check("a full queue is refused rather than waited on",
              post("detail", {"ask": 1, "n": 1, "ends": [None, None]}) == 503)
        while not asks.empty():
            asks.get_nowait()

        # And an unknown route under a good token is still a 404, so the
        # branches that added the detail, filter and history routes did not
        # open the door to anything else.
        check("no other control route appeared",
              post("anything", {"ask": 1}) == 404)

        # The answer goes back on the stream rather than in the response,
        # which is what lets the collector build it on the thread that owns
        # the figures.
        bus.detail({"ask": 41, "held": False, "sections": [],
                    "ends": [], "pair": None})
        frames = read_frames(stream, 1)
        check("the answer arrives on the stream",
              bool(frames) and frames[0][0] == "detail", repr(frames))
        check("with the ask's id on it", frames[0][1]["ask"] == 41)

        # -- a tab's filter ----------------------------------------------
        #
        # Set on this subscription, by the id its greeting carried. The
        # collector does the matching, so what is checked is what reaches the
        # stream afterwards rather than anything the page does.
        check("the greeting names this subscription",
              isinstance(hello.get("client"), str) and len(hello["client"]) >= 16,
              repr(hello.get("client")))
        check("and the filter it is under, which is none yet",
              hello.get("filter") == "", repr(hello.get("filter")))
        check("and the longest term the filter route takes",
              hello.get("filter_max") == FILTER_MAX)
        check("a filter is set by the id the greeting named",
              post("filter", {"client": hello["client"], "term": "HTTPS"}) == 200)
        frames = read_frames(stream, 1)
        check("and the tab is told where it took effect",
              frames == [("filter", {"term": "HTTPS"})], repr(frames))
        bus.flow({"n": 1}, ["53", "domain"])
        bus.flow({"n": 2}, ["443", "https"])
        frames = read_frames(stream, 1)
        check("after which a flow the term does not name never reaches it",
              frames == [("flow", {"n": 2})], repr(frames))
        check("clearing it is setting an empty term",
              post("filter", {"client": hello["client"], "term": ""}) == 200
              and read_frames(stream, 1) == [("filter", {"term": ""})])

        for name, payload, code in (
            ("a client nobody holds", {"client": "nobody", "term": "53"}, 404),
            ("no client", {"term": "53"}, 400),
            ("no term", {"client": hello["client"]}, 400),
            ("a term that is not a string",
             {"client": hello["client"], "term": 53}, 400),
            ("a client that is not a string", {"client": 7, "term": "53"}, 400),
            ("a term longer than any it could match",
             {"client": hello["client"], "term": "x" * (FILTER_MAX + 1)}, 400),
            ("a field this route does not know",
             {"client": hello["client"], "term": "53", "extra": 1}, 400),
            ("a body that is not an object", ["53"], 400),
        ):
            got = post("filter", payload)
            check("the filter route refuses %s" % name, got == code,
                  "got %r" % (got,))
        check("and a foreign origin, as every control route does",
              post("filter", {"client": hello["client"], "term": "53"},
                   origin="http://evil.example.com") == 403)

        # A tab back from the background asks for its filter in the query, so
        # that it is filtering from the first flow of the new subscription.
        host = "127.0.0.1:%d" % site.port
        returning = urllib.request.urlopen(urllib.request.Request(
            "http://%s/t/%s/events?filter=53" % (host, site.token),
            headers={"Host": host}), timeout=TIMEOUT)
        try:
            frames = read_frames(returning, 1)
            check("a stream opened with a filter in its query is under it",
                  frames and frames[0][1].get("filter") == "53", repr(frames))
            check("and has an id of its own",
                  frames and frames[0][1].get("client") != hello["client"])
        finally:
            returning.close()
        # The server notices a closed stream by looking, so its place against
        # the cap comes back a moment later rather than at once, and the cap
        # is counted below.
        deadline = time.time() + TIMEOUT
        while bus.clients > 1 and time.time() < deadline:
            time.sleep(0.05)
        try:
            urllib.request.urlopen(urllib.request.Request(
                "http://%s/t/%s/events?filter=%s" % (host, site.token,
                                                     "x" * (FILTER_MAX + 1)),
                headers={"Host": host}), timeout=TIMEOUT)
            check("a stream asking for an impossible filter is refused", False)
        except urllib.error.HTTPError as exc:
            check("a stream asking for an impossible filter is refused",
                  exc.code == 400, str(exc.code))

        # -- a replay is asked for on the request thread, not built there --
        #
        # A tab back from the background names the newest stored row it holds
        # in `after`. The store that answers belongs to the receive thread, so
        # the request thread puts the ask on a queue, holds the tab off the
        # live feed until the loop releases it, and pumps whatever comes back.
        # It used to read the store itself, which sqlite3 refuses from any
        # thread but the one that opened it, and the refusal arrived after the
        # 200 had gone out: the browser saw a stream that greeted and ended,
        # retried it five times, and told the reader the collector had gone.
        returning = urllib.request.urlopen(urllib.request.Request(
            "http://%s/t/%s/events?after=7&filter=53" % (host, site.token),
            headers={"Host": host}), timeout=TIMEOUT)
        try:
            frames = read_frames(returning, 1)
            check("a stream asking for a replay is greeted at once",
                  frames and frames[0][0] == "hello", repr(frames))
            check("and told how much a replay can carry",
                  frames and frames[0][1].get("restore_max") == RESTORE_MAX,
                  repr(frames))
            try:
                asked = lookups.get(timeout=TIMEOUT)
            except queue.Empty:
                asked = None
            check("the ask reaches the receive loop's queue", asked is not None)
            check("naming the client, the row to start after and the term",
                  asked is not None and asked[0] == "after" and asked[2] == 7
                  and asked[3] == "53" and asked[4] is None
                  and asked[1] is bus.client(frames[0][1]["client"]),
                  repr(asked))
            client = asked[1] if asked else None
            # Published before the release, so the tab must not be sent it
            # live: the replay is what carries it, and a flow that arrived
            # both ways would be on the page twice.
            bus.flow({"n": 8})
            bus.restore(client, [{"n": 8}])
            bus.release(client)
            bus.flow({"n": 9})
            frames = read_frames(returning, 2)
            check("the replay arrives first and the live flows after it",
                  [(k, p.get("flows", p.get("n"))) for k, p in frames]
                  == [("restore", [{"n": 8}]), ("flow", 9)], repr(frames))

            # -- scrolling up asks the same queue --------------------------
            #
            # Older rows are the other question the store answers, and they
            # go by the same route for the same reason. The route takes the
            # client, the row to look before and the ask's id, and nothing
            # else, and what it puts on the queue names the filter the tab is
            # under, so that the answer obeys the filter the page is showing.
            # The id comes back on the answer: after a filter change the next
            # ask usually names the same row, so the row cannot tell an old
            # answer from the new one.
            tab = client.id
            check("a scroll up is accepted",
                  post("history", {"client": tab, "before": 7, "ask": 3})
                  == 200)
            try:
                asked = lookups.get(timeout=TIMEOUT)
            except queue.Empty:
                asked = None
            check("and reaches the receive loop's queue as a look before",
                  asked == ("before", client, 7, "53", 3), repr(asked))
            bus.history(client, [{"n": 5}, {"n": 6}], asked=3, before=5,
                        more=True)
            frames = read_frames(returning, 1)
            check("the answer comes back on the tab's own stream",
                  frames == [("history", {"flows": [{"n": 5}, {"n": 6}],
                                          "asked": 3, "before": 5,
                                          "more": True, "failed": False})],
                  repr(frames))
            check("and the greeting says how much one answer carries",
                  hello.get("history_rows") == HISTORY_ROWS,
                  repr(hello.get("history_rows")))
            for name, payload, code in (
                ("no client", {"before": 7, "ask": 3}, 400),
                ("no row", {"client": tab, "ask": 3}, 400),
                ("no ask", {"client": tab, "before": 7}, 400),
                ("a row that is not a number",
                 {"client": tab, "before": "7", "ask": 3}, 400),
                ("a bool wearing a number",
                 {"client": tab, "before": True, "ask": 3}, 400),
                ("an ask that is not a number",
                 {"client": tab, "before": 7, "ask": "3"}, 400),
                ("a bool wearing an ask",
                 {"client": tab, "before": 7, "ask": True}, 400),
                ("an ask past what a page can count to",
                 {"client": tab, "before": 7, "ask": 2 ** 53 + 1}, 400),
                ("row zero", {"client": tab, "before": 0, "ask": 3}, 400),
                ("a field it does not know",
                 {"client": tab, "before": 7, "ask": 3, "extra": 1}, 400),
                ("a body that is not an object", [7], 400),
                ("a watcher that is not there",
                 {"client": "nobody", "before": 7, "ask": 3}, 404),
            ):
                got = post("history", payload)
                check("the history route refuses %s" % name, got == code,
                      "got %r" % (got,))
            check("and a foreign origin, as every control route does",
                  post("history", {"client": tab, "before": 7, "ask": 3},
                       origin="http://evil.example.com") == 403)
        finally:
            returning.close()
        # A queue with no room means no replay, and the tab is told so on
        # its own stream before the live flows start, since the greeting
        # still says a replay is on offer and the page would otherwise
        # suppress its own note about the gap.
        while True:
            try:
                lookups.put_nowait(("before", None, 1, "", 1))
            except queue.Full:
                break
        crowded = urllib.request.urlopen(urllib.request.Request(
            "http://%s/t/%s/events?after=7" % (host, site.token),
            headers={"Host": host}), timeout=TIMEOUT)
        try:
            frames = read_frames(crowded, 1)
            told = bus.client(frames[0][1]["client"]) if frames else None
            bus.flow({"n": 10})
            frames = read_frames(crowded, 2)
            check("a tab whose replay could not be queued is told, then goes live",
                  [k for k, _p in frames] == ["prose", "flow"]
                  and "not replayed" in frames[0][1]["text"]
                  and told is not None and told.blocked is False, repr(frames))
        finally:
            crowded.close()
            while True:
                try:
                    lookups.get_nowait()
                except queue.Empty:
                    break
        for bad in ("abc", "-1", "1e3", "9" * 17, "٢"):
            try:
                urllib.request.urlopen(urllib.request.Request(
                    "http://%s/t/%s/events?after=%s" % (
                        host, site.token, urllib.parse.quote(bad)),
                    headers={"Host": host}), timeout=TIMEOUT)
                check("a stream asking to start after %a is refused" % bad,
                      False)
            except urllib.error.HTTPError as exc:
                check("a stream asking to start after %a is refused" % bad,
                      exc.code == 400, str(exc.code))
        # A server stood up with no queue to ask has nothing to replay from,
        # and a tab that asks is put straight on the live feed rather than
        # held for a release nothing would send.
        plain_bus = Feed()
        plain = WebInterface(plain_bus, queue.Queue(), set(), bind="127.0.0.1",
                             port=0)
        plain.start()
        try:
            plain_host = "127.0.0.1:%d" % plain.port
            live = urllib.request.urlopen(urllib.request.Request(
                "http://%s/t/%s/events?after=3" % (plain_host, plain.token),
                headers={"Host": plain_host}), timeout=TIMEOUT)
            try:
                frames = read_frames(live, 1)
                plain_hello = frames[0][1] if frames else {}
                check("a collector with no store offers no replay",
                      plain_hello.get("restore_max") == 0, repr(frames))
                check("and no older rows either",
                      plain_hello.get("history_rows") == 0, repr(frames))
                plain_bus.flow({"n": 1})
                frames = read_frames(live, 1)
                check("and puts the tab straight on the live feed",
                      frames == [("flow", {"n": 1})], repr(frames))
                try:
                    urllib.request.urlopen(urllib.request.Request(
                        "http://%s/t/%s/history" % (plain_host, plain.token),
                        data=json.dumps({"client": plain_hello.get("client"),
                                         "before": 1, "ask": 1}).encode("utf-8"),
                        headers={"Host": plain_host,
                                 "Content-Type": "application/json"},
                        method="POST"), timeout=TIMEOUT)
                    check("and refuses a scroll up outright", False)
                except urllib.error.HTTPError as exc:
                    check("and refuses a scroll up outright",
                          exc.code == 404, str(exc.code))
            finally:
                live.close()
        finally:
            plain.stop()
        # The returning stream's place comes back when the server looks, as
        # above, and the cap is counted below.
        deadline = time.time() + TIMEOUT
        while bus.clients > 1 and time.time() < deadline:
            time.sleep(0.05)

        # -- falling behind ----------------------------------------------
        #
        # A browser that cannot keep up is told how much it missed rather than
        # shown a stream with a hole in it that looks continuous.
        behind = Feed(backlog=2)
        watcher = behind.subscribe()
        for n in range(6):
            behind.flow({"n": n})
        _events, dropped = behind.drain(watcher)
        check("the bus counts what a slow client missed", dropped == 4)

        # -- the cap ------------------------------------------------------

        # One stream is already open above, so the cap is reached partway
        # through this and the refusal is what ends the loop.
        extra = []
        refused = 0
        try:
            for _ in range(MAX_CLIENTS + 2):
                try:
                    extra.append(open_stream(site))
                except urllib.error.HTTPError as exc:
                    refused = exc.code
                    break
            check("past the cap a watcher is turned away", refused == 503,
                  "got %r" % (refused,))
            check("and the cap is where the module says it is",
                  len(extra) + 1 == MAX_CLIENTS,
                  "%d open, cap %d" % (len(extra) + 1, MAX_CLIENTS))
        finally:
            for handle in extra:
                try:
                    handle.close()
                except OSError:
                    pass
    finally:
        stream.close()

    # Closing a stream from this end is noticed on the other when the writer
    # next tries to use the socket, which is not instant. Wait for the places
    # to come free rather than race the next connection against them.
    deadline = time.time() + TIMEOUT
    while bus.clients and time.time() < deadline:
        time.sleep(0.05)
    check("closing the watchers frees their places", bus.clients == 0,
          "%d still attached" % bus.clients)

    # -- a connection aborted mid-handshake must not leak its place --------
    #
    # The header write goes straight at the socket, so a peer that has already
    # gone makes end_headers raise. With the subscription taken outside the
    # try that gives it back, that raise leaked a client the feed went on
    # publishing to and nothing ever drained: four of them and the interface
    # was closed for the rest of the run, having also printed four tracebacks
    # to the terminal on the way.
    request = ("GET /t/%s/events HTTP/1.1\r\nHost: %s\r\n\r\n"
               % (site.token, host)).encode("ascii")
    for _ in range(MAX_CLIENTS + 2):
        aborted = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Linger zero makes close() an immediate reset rather than a polite
        # shutdown, which is what a browser killed mid-load looks like.
        aborted.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                           struct.pack("ii", 1, 0))
        try:
            aborted.connect(("127.0.0.1", site.port))
            aborted.sendall(request)
        finally:
            aborted.close()

    deadline = time.time() + TIMEOUT
    while bus.clients and time.time() < deadline:
        time.sleep(0.05)
    check("an aborted connection leaves no subscription behind",
          bus.clients == 0, "%d leaked" % bus.clients)
    check("and the interface still serves afterwards",
          open_stream(site) is not None)
    deadline = time.time() + TIMEOUT
    while bus.clients and time.time() < deadline:
        time.sleep(0.05)

    # -- a collector on its way down -------------------------------------
    #
    # Between the feed closing and the server stopping, a stream is refused
    # with a 503, and a page that asks why is told the same, so that it waits
    # for the restart rather than reporting a full cap. A server of its own,
    # because closing the feed is the one thing the checks below cannot have
    # done to them early.
    closing_bus = Feed()
    closing = WebInterface(closing_bus, queue.Queue(maxsize=8), set(),
                           bind="127.0.0.1", port=0)
    closing.start()
    try:
        closing_bus.close()
        there = "127.0.0.1:%d" % closing.port
        try:
            urllib.request.urlopen(
                urllib.request.Request(
                    "http://%s/t/%s/ping" % (there, closing.token),
                    headers={"Host": there}), timeout=TIMEOUT)
            check("a ping to a collector closing down says so", False,
                  "it answered as though open")
        except urllib.error.HTTPError as exc:
            check("a ping to a collector closing down says so",
                  exc.code == 503, str(exc.code))
    finally:
        closing.stop(timeout=1.0)

    # -- searching the stored flows ---------------------------------------
    #
    # The one route that answers with its result, since the search page has
    # no stream for one to arrive on. The request thread validates, takes the
    # one search slot, walks the store through a read-only connection of its
    # own and hands the records to the receive thread to draw. A thread in the
    # suite stands in for the receive thread here, and answers with how many
    # records it was handed, which is what lets a check see what the walk
    # found without anything being drawn.

    # The columns a search answer carries are the greeting's, moved into
    # display.py so that two callers share one list. Compared as text rather
    # than as dicts, because dict equality ignores the order of the keys and
    # the greeting has to come out exactly as it did before the move.
    before_move = [{"name": name, "align": align,
                    "wrap": width >= display.ENDPOINT_WIDTH,
                    "width": width or display.FLAGS_WIDTH}
                   for name, width, align, _gap in display.COLUMNS]
    check("web_columns is the list the greeting carried, byte for byte",
          json.dumps(display.web_columns()) == json.dumps(before_move))

    # Without a store there is nothing to search, and the route says so in
    # the words the history route uses.
    code, _headers, raw = post_raw(site, "search", {})
    check("a collector with no store refuses a search",
          code == 404 and b"this collector keeps no flow history" in raw,
          "%r %r" % (code, raw))
    code, _headers, raw = get_raw(site, "search")
    check("and does not serve the search page, in the same words",
          code == 404 and b"this collector keeps no flow history" in raw,
          "%r %r" % (code, raw))
    plain_stream = open_stream(site)
    try:
        frames = read_frames(plain_stream, 1)
        check("and its greeting says there is no search",
              bool(frames) and frames[0][1].get("search") is False,
              repr(frames))
    finally:
        plain_stream.close()
    deadline = time.time() + TIMEOUT
    while bus.clients and time.time() < deadline:
        time.sleep(0.05)

    search_dir = tempfile.mkdtemp(prefix="nettail-web-search-")
    search_path = os.path.join(search_dir, "flows.sqlite3")
    writer = store.FlowStore(search_path, retention_days=7)

    def stored(src, dst, sport, dport, received):
        return writer.write({
            "_received": received, "_timestamp": received,
            "_exporter": "192.0.2.254", "_version": 5, "src_addr": src,
            "dst_addr": dst, "src_port": sport, "dst_port": dport,
            "proto": 6, "octets": 100, "packets": 1})

    stored("192.0.2.1", "198.51.100.1", 40001, 443, 1000.0)
    stored("2001:db8::1", "203.0.113.5", 40002, 53, 1001.0)
    stored("192.0.2.2", "198.51.100.2", 5000, 0, 1002.0)
    stored("192.0.2.3", "198.51.100.3", 40004, 80, 1003.0)
    stored("192.0.2.4", "198.51.100.4", 40005, 443, 1004.0)
    writer.flush()

    # The stand-in for the receive loop. It keeps every job it is handed so
    # that a check can read what the request thread asked for, and answers
    # each the way the brief for the real one says an answer is shaped.
    drained = queue.Queue(maxsize=2)
    taken = []
    # Set to have the next job answered as a draw that failed, which is the
    # one reply the receive loop gives that is not an answer.
    failing = []

    def stand_in():
        while True:
            job = drained.get()
            if job is None:
                return
            taken.append(job)
            if failing:
                failing.pop()
                job.reply.put({"error": web.SEARCH_UNREADABLE})
                continue
            job.reply.put({"rows": [len(job.result.records)], "summary": "s",
                           "button": None, "cursor": None, "countries": False,
                           "credit": None})

    threading.Thread(target=stand_in, daemon=True).start()
    columns = [{"name": "X", "align": "<", "wrap": False, "width": 4}]
    searching = WebInterface(Feed(), queue.Queue(maxsize=8), {"e"},
                             bind="127.0.0.1", port=0, searches=drained,
                             store_path=search_path, columns=columns)
    searching.start()
    unanswered = queue.Queue(maxsize=web.SEARCH_QUEUE_MAX)
    silent = WebInterface(Feed(), queue.Queue(maxsize=8), set(),
                          bind="127.0.0.1", port=0, searches=unanswered,
                          store_path=search_path, columns=columns)
    silent.start()
    watcher_only = WebInterface(Feed(), queue.Queue(maxsize=8), set(),
                                bind="127.0.0.1", port=0, readonly=True,
                                searches=drained, store_path=search_path,
                                columns=columns)
    watcher_only.start()
    try:
        check("a search needs a queue and a store both",
              searching.search_enabled and not WebInterface(
                  Feed(), queue.Queue(), set(), searches=drained).search_enabled
              and not WebInterface(Feed(), queue.Queue(), set(),
                                   store_path=search_path).search_enabled)

        # -- the search page ----------------------------------------------
        #
        # Served beside the live page and held to the same rules: nothing
        # off the wire becomes markup, the policy names exactly what is
        # inline, and the page decides nothing the collector decides. It
        # posts what the reader typed and draws what comes back, so a column
        # name, a sentence or a sum over times written into it is a second
        # copy of something the collector already says.
        code, headers, raw = get_raw(searching, "search")
        sought = raw.decode("utf-8")
        check("the search page is served", code == 200, "%r %r" % (code, raw[:80]))
        check("as html", str(headers.get("Content-Type")).startswith("text/html"))
        policy = str(headers.get("Content-Security-Policy"))
        check("with a policy that forbids everything by default",
              "default-src 'none'" in policy, policy)
        check("not kept", headers.get("Cache-Control") == "no-store")
        check("and sending no referrer",
              headers.get("Referrer-Policy") == "no-referrer")
        for hole in (r"innerHTML\s*=", r"outerHTML\s*=", r"insertAdjacentHTML",
                     r"document\.write", r"\.srcdoc", r"eval\("):
            check("the search page never builds markup: %s" % hole,
                  re.search(hole, sought) is None)
        check("nor a selector out of what it was given",
              re.search(r"querySelector(All)?\s*\([^)]*\+", sought) is None)
        check("the search page has the converter exactly once",
              sought.count("function ansi(") == 1,
              str(sought.count("function ansi(")))
        check("and is the page load_page assembles",
              code == 200 and web.load_page(web.SEARCH_PAGE_FILE) == sought)
        check("the search page puts each marker inside the block it belongs in",
              markers_in_place("search.html"))
        check("and defines BASE before the shared script uses it",
              -1 < sought.find("var BASE =") < sought.find("function wantFlags("))
        check("and takes the search off the end of its own address",
              re.search(r"var BASE = location\.pathname[^;]*/search", sought)
              is not None)
        check("and posts to the route beside it",
              re.search(r'BASE\s*\+\s*"/search"', sought) is not None)
        blocks = re.findall(rb"<(script|style)\b[^>]*>(.*?)</\1>", raw,
                            re.S | re.I)
        check("the search page has its style and its script inline",
              sorted(tag.lower() for tag, _ in blocks) == [b"script", b"style"],
              repr([tag for tag, _ in blocks]))
        for tag, inline in blocks:
            token = "'sha256-%s'" % base64.b64encode(
                hashlib.sha256(inline).digest()).decode("ascii")
            check("its policy names the served %s by its hash" % tag.decode(),
                  "%s-src %s" % (tag.decode().lower(), token) in policy, policy)
        check("and names nothing else",
              policy.count("'sha256-") == len(blocks), policy)
        # The arrow's column has no name, and an empty string is not one.
        quoted = [name for name, _w, _a, _g in display.COLUMNS
                  if name and ('"%s"' % name in sought
                               or "'%s'" % name in sought)]
        check("the search page names no column", code == 200 and not quoted,
              repr(quoted))
        sums = [what for what in ("new Date", "Date.now", "getTimezoneOffset",
                                  "toISOString") if what in sought]
        check("and does no time arithmetic", code == 200 and not sums,
              repr(sums))
        unread = [name for name in ("columns", "rows", "summary", "button",
                                    "cursor", "zone", "credit", "countries")
                  if re.search(r"\.%s\b" % name, sought) is None]
        check("and reads every part of an answer", not unread, repr(unread))
        written = [words for words in ("That is every match", "Keep searching",
                                       "Older", "Newer", "No flows match",
                                       "collector time") if words in sought]
        check("and writes none of the collector's sentences",
              code == 200 and not written, repr(written))
        # A run of digits long enough becomes Infinity as a number, which
        # goes over the wire as null and searched every port. Only five
        # digits or fewer are sent as a number; anything longer goes as its
        # text, for the collector to refuse in its own words.
        porting = re.search(r"function port\(\) \{(.*?)\n  \}", sought, re.S)
        check("the page sends a port of more than five digits as its text",
              porting is not None
              and re.search(r"\.length\s*<=\s*5", porting.group(1)) is not None,
              repr(porting and porting.group(1)))
        # A continue posts what the first page sent, kept in `sent`, and
        # reads no box: a box edited since would change the search halfway
        # through its pages, under a cursor made for the old one.
        carrying = re.search(r"function carryOn\(\) \{(.*?)\n  \}", sought,
                             re.S)
        read = [name for name in ("srcBox", "dstBox", "portBox", "fromBox",
                                  "toBox", "orderBox", "port(", "address(")
                if carrying is not None and name in carrying.group(1)]
        check("a continue reads none of the boxes",
              carrying is not None and not read,
              repr((read, carrying and carrying.group(1))))
        # The boxes are written back from the answer to a new search and
        # never from a continue's, which overwrote a time being typed. Both
        # writes are inside the one block that asks, and there are no others.
        guarded = re.search(r"\n(\s*)if \(fresh\) \{\n(.*?)\n\1\}", sought,
                            re.S)
        writes = re.findall(r"(?:fromBox|toBox)\.value = answer\.", sought)
        check("the boxes are written back on a new search only",
              guarded is not None and len(writes) == 2
              and "fromBox.value = answer.from" in guarded.group(2)
              and "toBox.value = answer.to" in guarded.group(2),
              repr((guarded and guarded.group(2), writes)))

        code, headers, raw = post_raw(searching, "search", {})
        deadline = time.time() + TIMEOUT
        while searching.search_slot.locked() and time.time() < deadline:
            time.sleep(0.01)
        answer = json.loads(raw.decode("utf-8"))
        check("a search is answered in the response", code == 200,
              "%r %r" % (code, raw))
        check("as json that is not kept",
              headers["Content-Type"].startswith("application/json")
              and headers["Cache-Control"] == "no-store", repr(dict(headers)))
        check("carrying what the receive loop drew from every stored flow",
              answer.get("rows") == [5] and answer.get("summary") == "s",
              repr(answer))
        check("and the columns it was given", answer.get("columns") == columns,
              repr(answer.get("columns")))
        check("and the zone the times are in",
              str(answer.get("zone", "")).startswith("collector time, UTC"),
              repr(answer.get("zone")))
        # No To was typed, so none is written back. An empty To is now, and
        # a To filled in from the answer stopped every later search from the
        # boxes at the minute this one ran.
        check("and the timeframe as the boxes write it, from the beginning",
              "from" in answer and answer["from"] is None
              and "to" in answer and answer["to"] is None,
              repr((answer.get("from"), answer.get("to"))))
        job = taken[-1] if taken else None
        check("the receive loop was handed a job with the ask on it",
              isinstance(job, web.SearchJob) and job.ask.after is None
              and job.ask.shown == 0 and job.ask.day is None
              and job.ask.query.newest is True, repr(job and job.ask))

        # Review Focus 2: an address typed in another spelling, with spaces
        # round it from a paste, finds the flow stored in the decoder's.
        code, answer = post_json("search", {"src": " 2001:DB8::0001 "})
        check("an IPv6 address typed another way finds the stored flow",
              code == 200 and answer["rows"] == [1]
              and taken[-1].ask.query.src == "2001:db8::1"
              and taken[-1].result.records[0]["src_addr"] == "2001:db8::1",
              repr(answer))
        # Review Focus 1: port 0 is a port and not the absence of one.
        code, answer = post_json("search", {"port": 0})
        check("port 0 is searched for, not taken as no port",
              code == 200 and answer["rows"] == [1]
              and taken[-1].ask.query.port == 0
              and taken[-1].result.records[0]["dst_port"] == 0, repr(answer))
        # A To box means through the end of its minute, and the answer
        # writes the same minute back into the box, so a page searching
        # again from its boxes asks for what it asked for the first time.
        posted_to = "2026-12-18T11:30"
        code, answer = post_json("search", {"to": posted_to})
        start = datetime.datetime.fromisoformat(posted_to).timestamp()
        check("a posted To is searched through the end of its minute",
              code == 200 and start + 59.999 <= taken[-1].ask.query.hi
              < start + 60.0, repr(taken[-1].ask.query.hi - start))
        check("and the answer writes back the minute that was posted",
              code == 200 and answer.get("to") == posted_to,
              repr(answer.get("to")))
        # A preset and a From with the To left empty both run up to now, and
        # neither writes a To back: the page opens on a preset, so a To
        # written then froze every search from the boxes at that minute.
        code, answer = post_json("search", {"last": 3600})
        check("a preset writes back the From it resolved to",
              code == 200 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d",
                                           str(answer.get("from"))) is not None,
              repr(answer and answer.get("from")))
        check("and no To", code == 200 and "to" in answer
              and answer["to"] is None, repr(answer and answer.get("to")))
        code, answer = post_json("search", {"from": "2026-12-18T11:00",
                                            "to": None})
        check("a From with the To left empty writes back no To either",
              code == 200 and answer.get("from") == "2026-12-18T11:00"
              and "to" in answer and answer["to"] is None,
              repr(answer and (answer.get("from"), answer.get("to"))))
        code, answer = post_json("search", {"order": "oldest",
                                            "dst": "198.51.100.1"})
        check("an order and a destination reach the query",
              code == 200 and answer["rows"] == [1]
              and taken[-1].ask.query.newest is False
              and taken[-1].ask.query.dst == "198.51.100.1", repr(answer))

        # A continue runs over the bounds its first page resolved, so its
        # cursor carries them and they beat anything the clock says now.
        # Both numbers of `at` are integers here, because a browser writes
        # 1004.0 back as 1004.
        cursor = {"at": [1004, 5], "shown": 7, "day": "2026-12-17",
                  "lo": 1001, "hi": 1003}
        code, answer = post_json("search", {"cursor": cursor})
        asked = taken[-1].ask if taken else None
        check("a cursor written back with whole numbers is taken",
              code == 200, "%r %r" % (code, answer))
        check("and the search runs over its bounds, after its position",
              answer is not None and answer.get("rows") == [3]
              and asked.query.lo == 1001.0 and asked.query.hi == 1003.0
              and tuple(asked.after) == (1004.0, 5),
              repr((answer, asked)))
        check("carrying on its count and its day",
              asked.shown == 7 and asked.day == "2026-12-17", repr(asked))
        check("and a continue writes back no To, whatever its bounds",
              answer is not None and "to" in answer and answer["to"] is None,
              repr(answer and answer.get("to")))

        # The last minute a To box takes is local time, so west of UTC it is
        # after the year 3000 has begun there. A first page searched up to it
        # hands back a cursor carrying that bound, and the continue has to be
        # taken, in whatever zone the suite happens to run.
        latest = search.timeframe(None, "2999-12-31T23:59", None, time.time())[1]
        check("the latest To a box takes is a bound a cursor may carry",
              latest <= web.CURSOR_TIME_MAX,
              "%r > %r" % (latest, web.CURSOR_TIME_MAX))
        code, answer = post_json("search", {"cursor": {
            "at": [1004, 5], "shown": 1, "day": None, "lo": 0, "hi": latest}})
        check("and the continue of a search up to it is taken",
              code == 200 and answer["rows"] == [4], "%r %r" % (code, answer))

        # A span longer than the clock has run reaches back past 1970, and
        # is the whole history rather than a time nothing can write down.
        for name, span in (("longer than the clock has run", 4 * 10 ** 9),
                           ("too large for a float", 10 ** 400)):
            code, answer = post_json("search", {"last": span})
            check("a span %s is every stored flow" % name,
                  code == 200 and answer["rows"] == [5]
                  and answer["from"] is None, "%r %r" % (code, answer))

        good = {"at": [1004, 5], "shown": 0, "day": None, "lo": 1001,
                "hi": 1003}

        def bent(**change):
            made = dict(good)
            made.update(change)
            return made

        not_ours = "that is not a cursor this collector gave"
        # Counted rather than read off the queue, which the stand-in empties
        # as fast as anything lands on it, so an empty queue afterwards says
        # nothing about what went through it.
        taken_before = len(taken)
        for name, payload, sentence in (
            ("a field it does not know", {"extra": 1},
             "that is not a search this collector takes"),
            ("a body that is not an object", [1],
             "that is not a search this collector takes"),
            ("a source that is not an address", {"src": "not-an-address"},
             "an address is one IPv4 or IPv6 address"),
            ("an address given as a number", {"dst": 3221225985},
             "an address is one IPv4 or IPv6 address"),
            ("a port that is a bool", {"port": True},
             "a port is a whole number from 0 to 65535"),
            ("a port past 65535", {"port": 70000},
             "a port is a whole number from 0 to 65535"),
            ("a negative port", {"port": -1},
             "a port is a whole number from 0 to 65535"),
            ("a port with a fraction", {"port": 80.5},
             "a port is a whole number from 0 to 65535"),
            ("a From that is not a time", {"from": "yesterday"},
             "a time is written YYYY-MM-DDTHH:MM"),
            ("a span beside a From",
             {"from": "2026-12-17T09:00", "last": 3600},
             "a span and a From or To cannot both be given"),
            ("a From after its To",
             {"from": "2026-12-17T10:00", "to": "2026-12-17T09:00"},
             "From is after To"),
            ("a span of nothing", {"last": 0},
             "a span is a whole number of seconds, at least 1"),
            ("a span that is a bool", {"last": True},
             "a span is a whole number of seconds, at least 1"),
            ("a span with a fraction", {"last": 1.5},
             "a span is a whole number of seconds, at least 1"),
            ("an order that is neither", {"order": "sideways"},
             "an order is newest or oldest"),
            ("a cursor that is a list", {"cursor": [1004, 5]}, not_ours),
            ("a cursor whose position holds a bool",
             {"cursor": bent(at=[True, 5])}, not_ours),
            ("a cursor beside a span", {"cursor": good, "last": 3600}, not_ours),
            ("a cursor beside a From",
             {"cursor": good, "from": "2026-12-17T09:00"}, not_ours),
            ("a cursor missing its day",
             {"cursor": {k: v for k, v in good.items() if k != "day"}},
             not_ours),
            ("a cursor with a field of its own", {"cursor": bent(x=1)},
             not_ours),
            ("a time too large for a float", {"cursor": bent(at=[10 ** 400, 5])},
             not_ours),
            ("a time past the year 3000", {"cursor": bent(at=[1e18, 5])},
             not_ours),
            ("a time before 1970", {"cursor": bent(at=[-1, 5])}, not_ours),
            ("a time that is not a number",
             {"cursor": bent(at=[float("nan"), 5])}, not_ours),
            ("an ingest id SQLite cannot hold",
             {"cursor": bent(at=[1004, 2 ** 63])}, not_ours),
            ("an ingest id with a fraction", {"cursor": bent(at=[1004, 1.5])},
             not_ours),
            ("a position of three numbers", {"cursor": bent(at=[1004, 5, 6])},
             not_ours),
            ("a negative count", {"cursor": bent(shown=-1)}, not_ours),
            ("a lower bound too large for a float",
             {"cursor": bent(lo=10 ** 400)}, not_ours),
            ("a negative upper bound", {"cursor": bent(hi=-5)}, not_ours),
            ("a day no calendar has", {"cursor": bent(day="2026-13-45")},
             not_ours),
            ("a day in words", {"cursor": bent(day="yesterday")}, not_ours),
            ("a day without its dashes", {"cursor": bent(day="20261217")},
             not_ours),
        ):
            code, answer = post_json("search", payload)
            check("a search is refused for %s" % name,
                  code == 400 and answer is not None
                  and answer.get("error") == sentence,
                  "%r %r" % (code, answer))
            check("and the refusal still carries the columns and the zone",
                  answer is not None and answer.get("columns") == columns
                  and str(answer.get("zone", "")).startswith("collector time"),
                  repr(answer))
        code, headers, _raw = post_raw(searching, "search", {"port": -1})
        check("a refusal closes the connection",
              code == 400 and headers["Connection"] == "close",
              repr(dict(headers)))
        check("and nothing refused reached the receive loop",
              len(taken) == taken_before and drained.empty(),
              repr((len(taken) - taken_before, list(drained.queue))))
        code, answer = post_json("search", {"port": 443})
        check("a search after the refusals is answered",
              code == 200 and answer["rows"] == [2], repr(answer))

        # One search at a time, from any browser.
        searching.search_slot.acquire()
        try:
            code, _headers, raw = post_raw(searching, "search", {})
        finally:
            searching.search_slot.release()
        answer = json.loads(raw.decode("utf-8")) if code == 503 else None
        check("a second search while one runs is refused",
              code == 503 and answer is not None and answer.get("error")
              == "Another search is running. Try again in a moment.",
              "%r %r" % (code, raw))
        check("with the columns and the zone, for a page that opened into it",
              answer is not None and answer.get("columns") == columns
              and "zone" in answer, repr(answer))
        code, answer = post_json("search", {})
        check("and the next search after it is answered",
              code == 200 and answer["rows"] == [5], repr(answer))

        # Review Focus 4: a store that cannot be read is a failure with a
        # sentence, never an empty result.
        missing = os.path.join(search_dir, "missing.sqlite3")
        searching.store_path = missing
        try:
            code, answer = post_json("search", {})
        finally:
            searching.store_path = search_path
        check("a store that is not there is a failure, not no rows",
              code == 500 and answer is not None
              and answer.get("error") == "The flow history could not be read."
              and "rows" not in answer, "%r %r" % (code, answer))
        check("with the columns and the zone",
              answer is not None and answer.get("columns") == columns
              and "zone" in answer, repr(answer))
        check("and the search made no file where it looked",
              not os.path.exists(missing))
        check("and gave its slot back", not searching.search_slot.locked())
        code, answer = post_json("search", {})
        check("so the next search is answered",
              code == 200 and answer["rows"] == [5], repr(answer))

        # A row whose record will not parse is a store that cannot be read,
        # not a connection dropped with nothing said.
        damaged = os.path.join(search_dir, "damaged.sqlite3")
        spoilt = store.FlowStore(damaged, retention_days=7)
        spoilt.write({"_received": 1000.0, "_timestamp": 1000.0,
                      "_exporter": "192.0.2.254", "_version": 5,
                      "src_addr": "192.0.2.9", "dst_addr": "198.51.100.9",
                      "src_port": 1, "dst_port": 2, "proto": 6})
        spoilt.close()

        def search_damaged():
            searching.store_path = damaged
            try:
                return post_json("search", {})
            except (OSError, http.client.HTTPException) as exc:
                # A connection dropped with nothing said, which is what an
                # exception escaping the handler looks like from here.
                return None, repr(exc)
            finally:
                searching.store_path = search_path

        # Read whole first, so that the failure below is the record's and
        # not a file the read-only connection could not open.
        code, answer = search_damaged()
        check("the store about to be damaged reads before it is",
              code == 200 and answer["rows"] == [1], "%r %r" % (code, answer))
        # Nested past what the parser will follow, which json refuses with a
        # RecursionError rather than a ValueError. A hundred thousand deep,
        # far past the depth any interpreter this runs on follows.
        nested = "[" * 100000 + "]" * 100000
        for name, spoiling in (("will not parse", "{not json"),
                               ("parses as something that is not a record",
                                "[1]"),
                               ("is nested too deeply to parse", nested)):
            raw_db = sqlite3.connect(damaged)
            raw_db.execute("UPDATE flows SET record_json = ?", (spoiling,))
            raw_db.commit()
            raw_db.close()
            code, answer = search_damaged()
            check("a stored record that %s is a failure too" % name,
                  code == 500 and answer is not None
                  and answer.get("error")
                  == "The flow history could not be read.",
                  "%r %r" % (code, answer))
            check("and the slot is free after it",
                  not searching.search_slot.locked())
            code, answer = post_json("search", {})
            check("after which the next search is answered",
                  code == 200 and answer["rows"] == [5], repr(answer))

        # A receive loop that could not draw what it was handed says so, and
        # the reader is told the history could not be read rather than shown
        # an answer that is only a sentence with no rows.
        failing.append(True)
        code, answer = post_json("search", {})
        check("a search the receive loop could not draw is a failure",
              code == 500 and answer is not None
              and answer.get("error") == "The flow history could not be read."
              and "rows" not in answer and "from" not in answer,
              "%r %r" % (code, answer))
        check("with the columns and the zone, as every answer has",
              answer is not None and answer.get("columns") == columns
              and "zone" in answer, repr(answer))
        check("and the slot is given back", not searching.search_slot.locked())
        code, answer = post_json("search", {})
        check("so the search after it is answered",
              code == 200 and answer["rows"] == [5], repr(answer))

        # A receive loop that never comes round: a collector on its way down.
        # The job is marked as given up on, so that a loop arriving late
        # skips it rather than drawing rows nobody will read.
        waited = web.SEARCH_WAIT
        web.SEARCH_WAIT = 0.2
        try:
            code, answer = post_json("search", {}, to=silent)
        finally:
            web.SEARCH_WAIT = waited
        check("a search nobody draws is answered in time anyway",
              code == 503 and answer is not None and answer.get("error")
              == "The collector did not answer in time.",
              "%r %r" % (code, answer))
        try:
            left = unanswered.get_nowait()
        except queue.Empty:
            left = None
        check("and the job it left behind is marked as given up on",
              left is not None and left.abandoned.is_set())
        check("and the slot is free again", not silent.search_slot.locked())
        # A queue the loop is not draining is refused rather than waited on.
        while not unanswered.full():
            unanswered.put_nowait(None)
        code, answer = post_json("search", {}, to=silent)
        check("a full hand-over queue is the busy refusal",
              code == 503 and answer is not None and answer.get("error")
              == "Another search is running. Try again in a moment.",
              "%r %r" % (code, answer))
        check("and gives the slot back too", not silent.search_slot.locked())

        # Reading changes nothing the collector is doing.
        code, answer = post_json("search", {}, to=watcher_only)
        check("a display-only collector still answers a search",
              code == 200 and answer["rows"] == [5], "%r %r" % (code, answer))

        code, answer = post_json("search", {}, origin="http://evil.example.com")
        check("a foreign origin is refused, as on every control route",
              code == 403, repr(code))

        search_stream = open_stream(searching)
        try:
            frames = read_frames(search_stream, 1)
            check("a collector with a store greets with a search on offer",
                  bool(frames) and frames[0][1].get("search") is True,
                  repr(frames))
        finally:
            search_stream.close()
    finally:
        drained.put(None, timeout=TIMEOUT)
        searching.stop(timeout=1.0)
        silent.stop(timeout=1.0)
        watcher_only.stop(timeout=1.0)
        writer.close()

    # -- shutting down ----------------------------------------------------
    #
    # The claim being pinned is that a browser open at the moment the collector
    # exits still receives the summary. Daemon threads alone would not give
    # that: server_close joins nothing, so the interpreter could exit with a
    # writer halfway through the frame it was just handed.
    last = open_stream(site)
    try:
        read_frames(last, 1)                      # the greeting
        bus.prose("summary", "Traffic summary")
        site.stop(timeout=3.0)
        frames = read_frames(last, 5)
        texts = [payload.get("text", "") for name, payload in frames
                 if name == "prose"]
        check("the summary published before the close still arrives",
              any("Traffic summary" in text for text in texts),
              repr(frames))
    finally:
        last.close()

    check("and the stream is finished afterwards", bus.subscribe() is None)
finally:
    site.stop(timeout=1.0)

finish("web server")
