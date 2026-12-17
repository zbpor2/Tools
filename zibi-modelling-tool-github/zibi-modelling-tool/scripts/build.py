#!/usr/bin/env python3
"""Zibi Modelling Tool: build documentation and the shareable HTML from the model file.

Reads   model/model.json
Writes  docs/MODEL.md          diagram (Mermaid ER) + one table per data object + open issues
        docs/mapping.csv       the attribute-to-DWH mapping, one row per attribute
        docs/model.dbml        tables, columns and refs for dbdiagram.io
        dist/zibi_modelling_tool.html   the editor with this model inside, to share as a single file

Usage:  python scripts/build.py            build everything
        python scripts/build.py --strict   also exit with code 1 when there are open issues
Only the Python standard library is used.
"""
import csv
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = ROOT / "model" / "model.json"
APP_NAME = "Zibi Modelling Tool"
EDITOR = ROOT / "editor" / "index.html"
DOCS = ROOT / "docs"
DIST = ROOT / "dist"

STATUS = {"available": "Available", "logic": "Needs logic", "nodata": "No data", "clarify": "To clarify", "unassessed": "Not assessed"}
MARK = {"available": "✅", "logic": "🔧", "nodata": "❌", "clarify": "❓", "unassessed": "⬜"}
KIND = {"key": "Key", "attribute": "Attribute", "measure": "Measure"}
EKIND = {"fact": "Fact", "dimension": "Dimension", "undecided": "Undecided"}
KIND_ORDER = {"key": 0, "attribute": 1, "measure": 2}
MERMAID_CARD = {"1:N": "||--o{", "1:1": "||--||", "N:M": "}o--o{"}


def snake(text):
    """Same rule as the editor: strip accents, lowercase, anything else becomes _."""
    text = "".join(ch for ch in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_") or "col"


def load():
    model = json.loads(MODEL.read_text(encoding="utf-8"))
    ents = []
    for e in sorted(model.get("entities", []), key=lambda e: (e.get("order", 0), e.get("name", ""))):
        e = dict(e)
        e["source"] = str(e.get("source") or "").strip()
        e["filters"] = [str(f).strip() for f in (e.get("filters") or []) if str(f).strip()]
        ents.append(e)
    ids = {e["id"] for e in ents}
    src = {e["id"]: e["source"] for e in ents}
    attrs = []
    for a in model.get("attributes", []):
        a = dict(a)
        a["entityId"] = a.get("entityId") if a.get("entityId") in ids else ""
        a["kind"] = a.get("kind") if a.get("kind") in KIND else "attribute"
        a["status"] = a.get("status") if a.get("status") in STATUS else "unassessed"
        for f in ("dwh", "logic", "notes", "requestedBy", "priority"):
            a[f] = str(a.get(f) or "")
        source = src.get(a["entityId"], "")
        a["implied"] = not a["dwh"].strip() and bool(source and a["name"].strip())
        a["dwh_eff"] = a["dwh"].strip() or (f"{source}.{a['name'].strip()}" if a["implied"] else "")
        attrs.append(a)
    owner = {a["id"]: a["entityId"] for a in attrs}
    rels = []
    for r in model.get("relations", []):
        if r.get("from") not in ids or r.get("to") not in ids or r["from"] == r["to"]:
            continue
        r = dict(r)
        keys = []
        for k in r.get("keys") or []:
            if not isinstance(k, dict):
                continue
            f = k.get("from") if owner.get(k.get("from")) == r["from"] else ""
            t = k.get("to") if owner.get(k.get("to")) == r["to"] else ""
            if f or t:
                keys.append({"from": f, "to": t})
        r["keys"] = keys
        rels.append(r)
    return model, model.get("name") or "Untitled model", ents, rels, attrs


def attrs_of(attrs, eid):
    return sorted((a for a in attrs if a["entityId"] == eid), key=lambda a: (KIND_ORDER[a["kind"]], a.get("order", 0), a["id"]))


def column_names(ents, attrs):
    """Unique snake_case column name per attribute within its table."""
    cols = {}
    for e in ents:
        used = set()
        for a in attrs_of(attrs, e["id"]):
            base = snake(a["name"])
            c, n = base, 2
            while c in used:
                c, n = f"{base}_{n}", n + 1
            used.add(c)
            cols[a["id"]] = c
    return cols


def shared_pairs(attrs, parent, child):
    """Same-named columns in both tables (both keys if possible), as the editor guesses them."""
    t = {a["name"].strip().lower(): a for a in attrs_of(attrs, child)}
    shared = [a for a in attrs_of(attrs, parent) if a["name"].strip() and a["name"].strip().lower() in t]
    keys = [a for a in shared if a["kind"] == "key" and t[a["name"].strip().lower()]["kind"] == "key"]
    return [(a, t[a["name"].strip().lower()]) for a in (keys or shared[:1])]


def rel_pairs(attrs, r):
    """Join columns of a relation as (from attribute, to attribute); guessed by name only when none are set."""
    by_id = {a["id"]: a for a in attrs}
    pairs = [(by_id[k["from"]], by_id[k["to"]]) for k in r["keys"] if k["from"] and k["to"]]
    if not pairs and not r["keys"]:
        pairs = shared_pairs(attrs, r["from"], r["to"])
    return pairs


def rel_cols_text(attrs, r):
    by_id = {a["id"]: a for a in attrs}
    out = []
    for k in r["keys"]:
        a = by_id[k["from"]]["name"] if k["from"] else "?"
        b = by_id[k["to"]]["name"] if k["to"] else "?"
        out.append(a if a.strip().lower() == b.strip().lower() else f"{a} → {b}")
    return ", ".join(out)


def md_cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def mermaid(ents, rels, attrs, cols):
    names = {e["id"]: snake(e["name"]).upper() for e in ents}
    role = {}
    for r in rels:
        for fa, ta in rel_pairs(attrs, r):
            role.setdefault(fa["id"], set()).add("FK" if r["card"] == "N:M" else "PK")
            role.setdefault(ta["id"], set()).add("FK")
    out = ["erDiagram"]
    for r in rels:
        label = " - ".join(x for x in [(r.get("label") or "").strip(), rel_cols_text(attrs, r)] if x) or "relates to"
        out.append(f'    {names[r["from"]]} {MERMAID_CARD.get(r["card"], "||--o{")} {names[r["to"]]} : "{label.replace(chr(34), chr(39))}"')
    for e in ents:
        rows = attrs_of(attrs, e["id"])
        if not rows:
            out.append(f"    {names[e['id']]} {{\n        string tbd\n    }}")
            continue
        out.append(f"    {names[e['id']]} {{")
        for a in rows:
            typ = "decimal" if a["kind"] == "measure" else "string"
            r_ = role.get(a["id"])
            key = (" " + ", ".join(sorted(r_, key=lambda x: x != "PK"))) if r_ else (" PK" if a["kind"] == "key" else "")
            note = STATUS[a["status"]] + (f" - {a['dwh_eff']}" if a["dwh_eff"] else "")
            col = cols[a["id"]] if cols[a["id"]][0].isalpha() else "c_" + cols[a["id"]]
            out.append(f'        {typ} {col}{key} "{note.replace(chr(34), chr(39))}"')
        out.append("    }")
    return "\n".join(out)


def issues(ents, rels, attrs):
    found = []
    for e in ents:
        if not str(e.get("grain") or "").strip():
            found.append(f"**{e['name']}**: grain not defined")
    names = {e["id"]: e["name"] for e in ents}
    for a in attrs:
        where = names.get(a["entityId"], "Unassigned")
        if a["status"] == "available" and not a["dwh_eff"]:
            found.append(f"**{a['name']}** ({where}): marked Available but no DWH column")
        if a["status"] == "logic" and not a["logic"].strip():
            found.append(f"**{a['name']}** ({where}): needs logic but the logic is not written down")
    for r in rels:
        title = f"**{names[r['from']]} → {names[r['to']]}**"
        if not r["keys"]:
            if not shared_pairs(attrs, r["from"], r["to"]):
                found.append(f"{title}: relation has no join columns")
        elif any(not k["from"] or not k["to"] for k in r["keys"]):
            found.append(f"{title}: a join column is missing on one side")
    unassigned = sum(1 for a in attrs if not a["entityId"])
    if unassigned:
        found.append(f"{unassigned} attribute{'s' if unassigned != 1 else ''} not assigned to a table")
    return found


def counts(attrs):
    c = {k: 0 for k in STATUS}
    for a in attrs:
        c[a["status"]] += 1
    return c


def build_markdown(name, ents, rels, attrs, cols):
    c = counts(attrs)
    avail = [a for a in attrs if a["status"] == "available"]
    mapped = sum(1 for a in avail if a["dwh_eff"])
    lines = [
        f"# {name}",
        "",
        f"_Generated by {APP_NAME} from `model/model.json` (`scripts/build.py`). Edit the model in the editor, not this file._",
        "",
        f"**{len(attrs)} attributes** · " + " · ".join(f"{MARK[k]} {STATUS[k]} {c[k]}" for k in STATUS),
        "",
        f"{mapped} of {len(avail)} available attributes are mapped to a DWH column.",
        "",
        "## Diagram",
        "",
    ] + (["```mermaid", mermaid(ents, rels, attrs, cols), "```"] if ents else ["_No tables yet. Add them in the editor, then run the build again._"]) + [
        "",
        "## Data objects",
    ]
    groups = [(e, attrs_of(attrs, e["id"])) for e in ents]
    unassigned = sorted((a for a in attrs if not a["entityId"]), key=lambda a: (a.get("order", 0), a["id"]))
    for e, rows in groups:
        lines += ["", f"### {e['name']} · {EKIND.get(e.get('kind'), 'Undecided')}", ""]
        lines.append(f"Grain: {e['grain']}" if str(e.get("grain") or "").strip() else "Grain: _not defined yet_")
        if e["source"]:
            lines += ["", f"Source: `{md_cell(e['source'])}`"]
        if e["filters"]:
            lines += ["", "Filters: " + " AND ".join(f"`{md_cell(f)}`" for f in e["filters"])]
        if str(e.get("description") or "").strip():
            lines += ["", md_cell(e["description"])]
        lines += [""] + table(rows, cols)
    if unassigned:
        lines += ["", "### Unassigned", ""] + table(unassigned, cols)
    if rels:
        names = {e["id"]: e["name"] for e in ents}
        lines += ["", "## Relations", "", "| From | | To | Join columns | Label |", "|---|---|---|---|---|"]
        for r in rels:
            cols_txt = rel_cols_text(attrs, r) or ", ".join(f"{a['name']} (by name)" for a, _ in shared_pairs(attrs, r["from"], r["to"])) or "_not set_"
            lines.append(f"| {md_cell(names[r['from']])} | {r['card']} | {md_cell(names[r['to']])} | {md_cell(cols_txt)} | {md_cell(r.get('label') or '')} |")
    found = issues(ents, rels, attrs)
    lines += ["", "## Open issues", ""] + ([f"- {i}" for i in found] if found else ["None."])
    return "\n".join(lines) + "\n", found


def table(rows, cols):
    if not rows:
        return ["_No attributes yet._"]
    out = ["| Status | Attribute | Type | DWH source | Logic | Notes |", "|---|---|---|---|---|---|"]
    for a in rows:
        dwh = (f"`{md_cell(a['dwh_eff'])}`" + (" _(from table source)_" if a["implied"] else "")) if a["dwh_eff"] else ""
        out.append(f"| {MARK[a['status']]} {STATUS[a['status']]} | {md_cell(a['name'])} | {KIND[a['kind']]} | {dwh} | {md_cell(a['logic'])} | {md_cell(a['notes'])} |")
    return out


def build_csv(ents, attrs):
    names = {e["id"]: e["name"] for e in ents}
    order = {e["id"]: i for i, e in enumerate(ents)}
    rows = sorted(attrs, key=lambda a: (order.get(a["entityId"], -1), KIND_ORDER[a["kind"]], a.get("order", 0), a["id"]))
    path = DOCS / "mapping.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Table", "Attribute", "Type", "Status", "DWH source", "Logic", "Notes", "Requested by", "Priority"])
        for a in rows:
            w.writerow([names.get(a["entityId"], ""), a["name"], KIND[a["kind"]], STATUS[a["status"]], a["dwh_eff"], a["logic"], a["notes"], a["requestedBy"], a["priority"]])
    return path


def build_dbml(name, ents, rels, attrs, cols):
    def q(s):
        return s if re.fullmatch(r"[a-z_][a-z0-9_]*", s) else '"' + s.replace('"', "") + '"'

    def note(s):
        return re.sub(r"[\r\n]+", " ", s).replace(" | ", " / ").replace("\\", "\\\\").replace("'", "\\'")

    tables = {e["id"]: snake(e["name"]) for e in ents}
    out = [f"// {name}", f"// Generated by {APP_NAME} (scripts/build.py)"]
    for e in ents:
        out += ["", f"Table {q(tables[e['id']])} {{"]
        for a in attrs_of(attrs, e["id"]):
            typ = "decimal" if a["kind"] == "measure" else "varchar"
            bits = ["key" if a["kind"] == "key" else "", STATUS[a["status"]], a["dwh"] and "DWH: " + a["dwh"], a["logic"] and "Logic: " + a["logic"]]
            out.append(f"  {q(cols[a['id']])} {typ} [note: '{' | '.join(note(b) for b in bits if b)}']")
        tbits = [EKIND.get(e.get("kind"), "Undecided"), e.get("grain") and "Grain: " + e["grain"], e["source"] and "Source: " + e["source"]]
        tnote = " | ".join(note(b) for b in tbits + ["Filter: " + f for f in e["filters"]] if b)
        out += [f"  Note: '{tnote}'", "}"]
    refs, loose, ref_names = [], [], set()

    def ref_name(label):
        if not str(label or "").strip():
            return ""
        base = snake(label)
        n, k = base, 2
        while n in ref_names:
            n, k = f"{base}_{k}", k + 1
        ref_names.add(n)
        return " " + n

    op_of = {"1:N": "<", "1:1": "-", "N:M": "<>"}

    def ep(eid, ids_):
        if len(ids_) == 1:
            return f"{q(tables[eid])}.{q(cols[ids_[0]])}"
        return f"{q(tables[eid])}.(" + ", ".join(q(cols[x]) for x in ids_) + ")"

    for r in rels:
        pairs = rel_pairs(attrs, r)
        if pairs:
            refs.append(f"Ref{ref_name(r.get('label'))}: {ep(r['from'], [a['id'] for a, _ in pairs])} {op_of[r['card']]} {ep(r['to'], [b['id'] for _, b in pairs])}")
        else:
            loose.append(f"// {tables[r['from']]} {r['card']} {tables[r['to']]}: no join columns yet")
    if refs:
        out += [""] + refs
    if loose:
        out += [""] + loose
    path = DOCS / "model.dbml"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def build_html(model, name):
    """Editor with the model embedded, so the single file opens anywhere."""
    html = EDITOR.read_text(encoding="utf-8")
    data = json.dumps(model, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    pattern = r'(<script type="application/json" id="embedded-model">)[\s\S]*?(</script>)'
    if not re.search(pattern, html):
        sys.exit("editor/index.html has no embedded-model block")
    html = re.sub(pattern, lambda m: m.group(1) + data + m.group(2), html, count=1)
    safe = f"{name} · {APP_NAME}".replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    html = re.sub(r"<title>[\s\S]*?</title>", lambda m: f"<title>{safe}</title>", html, count=1)
    path = DIST / "zibi_modelling_tool.html"
    path.write_text(html, encoding="utf-8")
    return path


def main():
    model, name, ents, rels, attrs = load()
    DOCS.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    cols = column_names(ents, attrs)
    md, found = build_markdown(name, ents, rels, attrs, cols)
    (DOCS / "MODEL.md").write_text(md, encoding="utf-8")
    written = [DOCS / "MODEL.md", build_csv(ents, attrs), build_dbml(name, ents, rels, attrs, cols), build_html(model, name)]
    c = counts(attrs)
    print(f"{name}: {len(ents)} tables, {len(attrs)} attributes (" + ", ".join(f"{STATUS[k]} {c[k]}" for k in STATUS) + ")")
    for p in written:
        print("  wrote", p.relative_to(ROOT) if p.is_relative_to(ROOT) else p)
    if found:
        print(f"{len(found)} open issue{'s' if len(found) != 1 else ''}:")
        for i in found:
            print("  -", i.replace("**", ""))
    if "--strict" in sys.argv and found:
        sys.exit(1)


if __name__ == "__main__":
    main()
