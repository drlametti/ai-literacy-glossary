#!/usr/bin/env python3
"""Convert the glossary between its Markdown source and data/glossary.json.

    python3 tools/glossary.py to-json      # glossary.md -> data/glossary.json
    python3 tools/glossary.py to-markdown  # data/glossary.json -> glossary.md
    python3 tools/glossary.py check        # report differences, write nothing

glossary.md is the file to edit by hand. data/glossary.json is what the site
loads; it is generated, so edits made there directly will be overwritten the
next time the Markdown is converted.
"""

import collections
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MD_PATH = ROOT / "glossary.md"
JSON_PATH = ROOT / "data" / "glossary.json"
INDEX_PATH = ROOT / "index.html"

# Where the site is published. Used for the JSON-LD identifiers; change it here
# if the map ever moves to another address.
SITE_URL = "https://drlametti.github.io/ai-literacy-glossary/"

PREAMBLE = """# Critical AI Literacy — Glossary source

Edit this file, then ask Claude to push it. Everything the terminology map
shows comes from here.

**Adding a term:** copy an existing block and change the parts you need.

- `id` is the permanent address of the term. It appears in deep links such as
  `...ai-literacy-glossary/#hallucination`, so once a term is published, do not
  change its id — any links you gave students would break. Renaming the term's
  heading is fine; the id can stay as it is.
- `group` must be one of the keys in the Groups table below.
- `connects` lists the other terms it links to, by id, separated by commas.
  Listing a connection on either term is enough — the two directions are the
  same line on the map.
- The definition is everything after the bulleted fields, and is used exactly
  as written. You can wrap it over several lines; they are joined back into one
  paragraph.

Mentions of other glossary terms inside a definition become clickable
automatically, so there is no need to mark them up. "AI" on its own is
deliberately never linked.
"""


def clean(value):
    """Strip whitespace and any surrounding backticks from a field value."""
    return value.strip().strip("`").strip()


def slug_ok(value):
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", value))


# --------------------------------------------------------------------------
# Markdown -> data
# --------------------------------------------------------------------------

def parse_markdown(text):
    groups = collections.OrderedDict()
    terms = []
    pairs = set()

    # Groups table: | key | label | colour |
    in_groups = False
    for line in text.splitlines():
        if re.match(r"^##\s+Groups\s*$", line):
            in_groups = True
            continue
        if in_groups:
            if line.startswith("##"):
                break
            if not line.strip().startswith("|"):
                continue
            cells = [clean(c) for c in line.strip().strip("|").split("|")]
            if len(cells) < 3:
                continue
            if cells[0].lower() in ("key", "") or set(cells[0]) <= {"-", ":"}:
                continue
            groups[cells[0]] = {"label": cells[1], "color": cells[2]}

    # Term blocks: "### Name" followed by bulleted fields then the definition.
    blocks = re.split(r"^###\s+", text, flags=re.M)[1:]
    for block in blocks:
        lines = block.splitlines()
        name = lines[0].strip()
        fields = {}
        body = []
        reading_fields = True
        for line in lines[1:]:
            match = re.match(r"^\s*[-*]\s*(id|group|connects|source)\s*:(.*)$", line, re.I)
            if reading_fields and match:
                fields[match.group(1).lower()] = match.group(2)
                continue
            if reading_fields and not line.strip():
                continue
            reading_fields = False
            body.append(line)

        # Join wrapped lines into paragraphs; a blank line starts a new one.
        paragraphs, current = [], []
        for line in body:
            if line.strip():
                current.append(line.strip())
            elif current:
                paragraphs.append(" ".join(current)); current = []
        if current:
            paragraphs.append(" ".join(current))
        definition = "\n\n".join(re.sub(r"\s{2,}", " ", p).strip()
                                  for p in paragraphs).strip()

        term_id = clean(fields.get("id", ""))
        term = collections.OrderedDict([
            ("id", term_id),
            ("name", name),
            ("group", clean(fields.get("group", ""))),
            ("definition", definition),
        ])

        # - source: [Title](url) — Publisher     (publisher optional)
        raw_source = fields.get("source", "").strip()
        if raw_source:
            m = re.match(r"^\[(.+?)\]\((\S+?)\)\s*(?:[\u2014-]\s*(.*))?$", raw_source)
            if m:
                src = collections.OrderedDict([("title", m.group(1).strip()),
                                               ("url", m.group(2).strip())])
                if m.group(3) and m.group(3).strip():
                    src["publisher"] = m.group(3).strip()
                term["source"] = src
            else:
                term["source"] = {"_malformed": raw_source}
        terms.append(term)

        for other in fields.get("connects", "").split(","):
            other = clean(other)
            if other:
                pairs.add(tuple(sorted((term_id, other))))

    links = [list(p) for p in sorted(pairs)]
    terms.sort(key=lambda t: t["id"])
    return collections.OrderedDict(
        [("groups", groups), ("terms", terms), ("links", links)]
    )


def validate(data):
    errors, warnings = [], []
    seen = set()
    for term in data["terms"]:
        where = term["id"] or term["name"]
        if not term["id"]:
            errors.append('Term "%s" has no id.' % term["name"])
        elif not slug_ok(term["id"]):
            errors.append('Term "%s": id must be lowercase letters, numbers and '
                          "hyphens." % where)
        elif term["id"] in seen:
            errors.append('Duplicate id "%s".' % term["id"])
        seen.add(term["id"])

        if not term["name"]:
            errors.append('Term "%s" has no name.' % where)
        if not term["definition"]:
            errors.append('Term "%s" has no definition.' % where)
        src = term.get("source")
        if src is not None:
            if "_malformed" in src:
                errors.append('Term "%s": source must look like '
                              "[Title](https://example.com) - Publisher, got: %s"
                              % (where, src["_malformed"]))
            elif not src["url"].startswith(("http://", "https://")):
                errors.append('Term "%s": source url must start with http:// or '
                              "https://" % where)
        if term["group"] not in data["groups"]:
            errors.append('Term "%s" has group "%s", which is not in the Groups '
                          "table." % (where, term["group"]))

    degree = {t["id"]: 0 for t in data["terms"]}
    for a, b in data["links"]:
        for end in (a, b):
            if end not in seen:
                errors.append('Connection ["%s", "%s"] refers to unknown id "%s".'
                              % (a, b, end))
        if a == b:
            errors.append('Term "%s" is connected to itself.' % a)
        if a in degree:
            degree[a] += 1
        if b in degree:
            degree[b] += 1

    for term_id, count in degree.items():
        if count == 0:
            warnings.append('Term "%s" has no connections, so it will float '
                            "alone on the map." % term_id)
    return errors, warnings


# --------------------------------------------------------------------------
# data -> files
# --------------------------------------------------------------------------

def dump_json(data):
    out = json.dumps(data, indent=2, ensure_ascii=False)
    # Keep the hand-written formatting: one line per link pair and per group.
    out = re.sub(r'\[\s+"([a-z0-9-]+)",\s+"([a-z0-9-]+)"\s+\]', r'["\1", "\2"]', out)
    out = re.sub(r'\{\s+"label": ("(?:[^"\\]|\\.)*"),\s+"color": ("(?:[^"\\]|\\.)*")\s+\}',
                 r'{ "label": \1, "color": \2 }', out)
    return out + "\n"


def dump_markdown(data):
    neighbours = collections.defaultdict(set)
    for a, b in data["links"]:
        neighbours[a].add(b)
        neighbours[b].add(a)

    parts = [PREAMBLE, "\n## Groups\n\n",
             "| Key | Label | Colour |\n| --- | --- | --- |\n"]
    for key, group in data["groups"].items():
        parts.append("| `%s` | %s | `%s` |\n" % (key, group["label"], group["color"]))

    parts.append("\n## Terms\n")
    for term in sorted(data["terms"], key=lambda t: t["id"]):
        connects = ", ".join("`%s`" % n for n in sorted(neighbours[term["id"]]))
        parts.append("\n### %s\n\n" % term["name"])
        parts.append("- id: `%s`\n" % term["id"])
        parts.append("- group: `%s`\n" % term["group"])
        parts.append("- connects: %s\n" % (connects or "_none_"))
        src = term.get("source")
        if src and "url" in src:
            line = "[%s](%s)" % (src["title"], src["url"])
            if src.get("publisher"):
                line += " \u2014 " + src["publisher"]
            parts.append("- source: %s\n" % line)
        parts.append("\n%s\n" % term["definition"])   # blank lines survive as-is
    return "".join(parts)


# --------------------------------------------------------------------------
# data -> index.html
# --------------------------------------------------------------------------
# The page builds its term list in JavaScript, which means a crawler that does
# not run scripts sees an empty document. These two blocks put the same content
# in the HTML itself, so the glossary is readable without JavaScript and
# legible to search engines. The JS still rebuilds the list at runtime from the
# JSON, so the JSON remains the source of truth for the live page.

def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_terms_html(data):
    out = ["\n"]
    for term in sorted(data["terms"], key=lambda t: t["name"].lower()):
        group = data["groups"].get(term["group"], {})
        # No colour chip here: an inline style attribute is blocked by the
        # page's Content-Security-Policy. The chip is decorative and
        # aria-hidden anyway, the group is named in text beside it, and the
        # script adds the coloured chip at runtime via the CSSOM, which the
        # policy does allow.
        out.append(
            '      <dt id="term-%s"><span>%s</span>'
            '<span class="group-name">(%s)</span></dt>\n'
            % (esc(term["id"]), esc(term["name"]),
               esc(group.get("label", term["group"])))
        )
        body = "".join("<p>%s</p>" % esc(par)
                       for par in term["definition"].split("\n\n"))
        src = term.get("source")
        if src and "url" in src:
            body += ('<p class="source">Key source: <a href="%s" target="_blank" '
                     'rel="noopener">%s</a>%s</p>'
                     % (esc(src["url"]), esc(src["title"]),
                        (". " + esc(src["publisher"])) if src.get("publisher") else ""))
        out.append("      <dd>%s</dd>\n" % body)
    out.append("    ")
    return "".join(out)


def render_jsonld(data):
    terms = []
    for term in sorted(data["terms"], key=lambda t: t["name"].lower()):
        terms.append(collections.OrderedDict([
            ("@type", "DefinedTerm"),
            ("@id", SITE_URL + "#" + term["id"]),
            ("name", term["name"]),
            ("description", term["definition"].replace("\n\n", " ")),
            ("termCode", term["id"]),
            ("inDefinedTermSet", SITE_URL + "#glossary"),
        ]))
    doc = collections.OrderedDict([
        ("@context", "https://schema.org"),
        ("@type", "DefinedTermSet"),
        ("@id", SITE_URL + "#glossary"),
        ("name", "Critical AI Literacy: Terminology Map"),
        ("description", "A glossary of key terms from AI for Everyone: "
                        "Critical AI Literacy, Acadia University."),
        ("url", SITE_URL),
        ("inLanguage", "en"),
        ("hasDefinedTerm", terms),
    ])
    body = json.dumps(doc, indent=2, ensure_ascii=False)
    # "</" inside a script element would end it early; nothing in the glossary
    # contains one today, but escaping it costs nothing.
    body = body.replace("</", "<\\/")
    return ('\n<script type="application/ld+json">\n%s\n</script>\n' % body)


def fill_block(html, name, content):
    start, end = "<!-- generated:%s -->" % name, "<!-- /generated:%s -->" % name
    i, j = html.find(start), html.find(end)
    if i < 0 or j < 0:
        raise SystemExit("index.html is missing the %s markers" % name)
    return html[:i + len(start)] + content + html[j:]


def build_index(data):
    html = INDEX_PATH.read_text()
    html = fill_block(html, "terms", render_terms_html(data))
    html = fill_block(html, "jsonld", render_jsonld(data))
    return html


def load_json():
    return json.loads(JSON_PATH.read_text(), object_pairs_hook=collections.OrderedDict)


def report(errors, warnings):
    for w in warnings:
        print("  warning: %s" % w)
    for e in errors:
        print("  ERROR:   %s" % e)
    return not errors


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "to-json"

    if command == "to-markdown":
        MD_PATH.write_text(dump_markdown(load_json()))
        print("Wrote %s" % MD_PATH.name)
        return 0

    data = parse_markdown(MD_PATH.read_text())
    errors, warnings = validate(data)
    ok = report(errors, warnings)
    if not ok:
        print("\nNothing written. Fix the errors above and run again.")
        return 1

    new = dump_json(data)

    index_html = build_index(data)

    if command == "check":
        stale = []
        if new != JSON_PATH.read_text():
            stale.append("data/glossary.json")
        if index_html != INDEX_PATH.read_text():
            stale.append("index.html (pre-rendered terms / JSON-LD)")
        if stale:
            print("Out of date with glossary.md: " + ", ".join(stale))
            return 1
        print("glossary.md, data/glossary.json and index.html agree "
              "(%d terms, %d connections)."
              % (len(data["terms"]), len(data["links"])))
        return 0

    JSON_PATH.write_text(new)
    INDEX_PATH.write_text(index_html)
    print("Wrote %s and index.html — %d terms, %d connections."
          % (JSON_PATH.relative_to(ROOT), len(data["terms"]), len(data["links"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
