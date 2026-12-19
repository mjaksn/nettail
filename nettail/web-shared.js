  // What the live page and the search page both draw with: the font loader,
  // the ANSI converter and the country credit. Spliced into each page's
  // inline script when the page is loaded, before the content security
  // policy is hashed, and written to sit inside that page's own function
  // scope rather than to stand alone. It reads the BASE the page defines,
  // so a page defines that first and this comes after it.

  // The flags font, asked for only by a page that has flags to draw, and then
  // only once. `wantFlags` is called when the collector says it is marking
  // countries, from the status handler on the live page and from a search's
  // answer on the search page. That is a fact about how it was started and
  // about the g key rather than anything a page can work out for itself: a
  // run without --country never shows a flag, and 78 KB it will never draw a
  // character with is 78 KB not worth sending.
  //
  // Fetched rather than declared in an @font-face, because that rule would
  // resolve its url against the page's own address, and that address is
  // whichever of the two forms the reader arrived by: the printed URL ends in
  // a slash and the same page answers without one. "flags.woff2" beside it
  // would therefore mean either the font or /t/flags.woff2, which is nothing,
  // depending on a trailing character nobody should have to keep. The stream
  // and the key route have the same problem and solve it the same way, with
  // BASE, and CSS has no way to say BASE. A <base> tag would, and the content
  // security policy refuses one on purpose. Declaring it would also hand the
  // decision above to the browser, which fetches an unicode-range face when a
  // character in the range is laid out: that is close to the right answer and
  // is not this one, since it would fetch on the first flag rather than not
  // at all.
  //
  // unicodeRange keeps the face to the one job even once it is here: it is
  // consulted for the regional indicator letters and nothing else, so a
  // machine that already draws flags goes on using its own font for every
  // other character on the page.
  //
  // Everything about it is allowed to fail. A build with no font in it answers
  // 404, and the emoji families in the stylesheet are what the page had before
  // the font was shipped.
  var askedForFlags = false;
  function wantFlags() {
    if (askedForFlags || !window.FontFace || !document.fonts) { return; }
    askedForFlags = true;
    try {
      var face = new FontFace(
        "Country Flags", 'url("' + BASE + '/flags.woff2") format("woff2")',
        { unicodeRange: "U+1F1E6-1F1FF" });
      face.load().then(function (loaded) { document.fonts.add(loaded); },
                       function () { /* no font, and the fallbacks stand */ });
    } catch (e) { /* the same */ }
  }

  // ---- text off the wire is text, never markup -------------------------
  //
  // Hostnames come from reverse DNS, mDNS and NetBIOS. All three are things a
  // machine on this network can answer, which makes every one of them a string
  // somebody else chose. They arrive inside flow cells and inside the captured
  // prose, so nothing here ever assigns to innerHTML: every character reaches
  // the page through textContent, and the converter below builds spans and puts
  // text in them rather than assembling any markup at all.

  var SGR = /\x1b\[([0-9;]*)m/g;

  function cube(n) {
    // The 256 colour cube and its grey tail, which is what the size ramp uses.
    if (n < 16) { return null; }
    if (n < 232) {
      var i = n - 16;
      var f = [0, 95, 135, 175, 215, 255];
      return "rgb(" + f[Math.floor(i / 36) % 6] + "," +
             f[Math.floor(i / 6) % 6] + "," + f[i % 6] + ")";
    }
    var g = 8 + (n - 232) * 10;
    return "rgb(" + g + "," + g + "," + g + ")";
  }

  function ansi(text) {
    // A fragment of spans carrying the same colours the terminal was sent.
    var frag = document.createDocumentFragment();
    var classes = [];
    var colour = null;
    var at = 0;
    var match;
    SGR.lastIndex = 0;
    function emit(chunk) {
      if (!chunk) { return; }
      if (!classes.length && !colour) {
        frag.appendChild(document.createTextNode(chunk));
        return;
      }
      var span = document.createElement("span");
      if (classes.length) { span.className = classes.join(" "); }
      if (colour) { span.style.color = colour; }
      span.textContent = chunk;
      frag.appendChild(span);
    }
    while ((match = SGR.exec(text)) !== null) {
      emit(text.slice(at, match.index));
      at = match.index + match[0].length;
      var codes = match[1].split(";");
      for (var i = 0; i < codes.length; i++) {
        var code = parseInt(codes[i] || "0", 10);
        if (code === 38 && codes[i + 1] === "5") {
          colour = cube(parseInt(codes[i + 2], 10));
          i += 2;
        } else if (code === 0) {
          classes = [];
          colour = null;
        } else if (code === 39) {
          colour = null;
        } else if (code === 22) {
          classes = classes.filter(function (c) { return c !== "a1" && c !== "a2"; });
        } else if ((code >= 30 && code <= 37) || code === 90 ||
                   code === 1 || code === 2) {
          if (code >= 30) {
            classes = classes.filter(function (c) { return !/^a(3[0-7]|90)$/.test(c); });
          }
          classes.push("a" + code);
        }
      }
    }
    emit(text.slice(at));
    return frag;
  }

  // The credit a country database's licence asks for, as a link at the end of
  // the footer. Both the words and the address come from the collector, which
  // reads them off the file it opened: a page that wrote either down would be
  // crediting DB-IP for a database somebody else published the moment
  // --country-db pointed somewhere else. Built through textContent and
  // setAttribute for the reason everything here is, and pointed away with
  // noreferrer so that following it says nothing about where this page was.
  function creditLink(owed) {
    var a = document.createElement("a");
    a.textContent = owed.text;
    a.setAttribute("href", owed.url);
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noreferrer noopener");
    var span = document.createElement("span");
    span.className = "credit";
    span.appendChild(a);
    return span;
  }
