#!/usr/bin/env python3
"""Convert DBML into the editor's model file (JSON, nicknamed ZBML).

Tables become data objects, columns become attributes, Refs (and inline ref: settings) become relations.
Notes written by the editor's own DBML export ("Fact | Grain: …" on tables, "key | Available | DWH: … | Logic: …"
on columns) are read back, so editor → DBML → editor keeps type, status, DWH source, logic and grain.

Usage
  python scripts/dbml_to_zbml.py schema.dbml                         writes schema.json next to the input
  python scripts/dbml_to_zbml.py schema.dbml -o model/other.json     writes where you say
  python scripts/dbml_to_zbml.py schema.dbml --merge-into model/model.json
        adds new tables, columns and relations to an existing model (nothing is removed or overwritten)
Options
  --raw-names   keep names as written (default: customer_id → "Customer ID")
  --dwh         the DBML describes DWH tables: mark columns Available, DWH source = table.column
  --name NAME   model name (default: the DBML Project name, or "Imported model")
Same rules as Import DBML in the editor. Python standard library only.
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

UPPER = {"id", "sap", "kpi", "dwh", "uom", "wbs", "utc", "sla", "url", "api", "etl", "erp", "crm", "sku"}
STATUS_BY_LABEL = {"available": "available", "needs logic": "logic", "no data": "nodata", "to clarify": "clarify", "not assessed": "unassessed"}
KIND_BY_LABEL = {"fact": "fact", "dimension": "dimension", "undecided": "undecided"}
MEASURE_TYPE = re.compile(r"^(decimal|numeric|number|float|double|real|money|smallmoney)\b", re.I)
SYMBOLS = set("{}[]():,.<>-~#@;=*+/!?&|%^")
ID_RE = re.compile(r"[\w$]+")
REF_OPS = {"<", ">", "-", "<>"}


def snake_id(s):
    s = "".join(ch for ch in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "x"


def humanize(s, title):
    words = [w.lower() for w in re.split(r"[_\-\s]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(s))) if w]
    if not words:
        return str(s)
    return " ".join(w.upper() if w in UPPER else (w[0].upper() + w[1:] if (title or i == 0) else w) for i, w in enumerate(words))


def human_label(s):
    return " ".join(w for w in re.split(r"[_\-\s]+", str(s)) if w).lower()


def dedent(text):
    text = re.sub(r"^\r?\n", "", text)
    text = re.sub(r"\r?\n[ \t]*$", "", text)
    lines = re.split(r"\r?\n", text)
    indents = [len(re.match(r"^[ \t]*", l).group(0)) for l in lines if l.strip()]
    ind = min(indents) if indents else 0
    return "\n".join(l[ind:] for l in lines)


class Tok:
    __slots__ = ("t", "v", "line")

    def __init__(self, t, v, line):
        self.t, self.v, self.line = t, v, line


def lex(src):
    toks, i, line, n = [], 0, 1, len(src)

    def push(t, v):
        toks.append(Tok(t, v, line))

    while i < n:
        c = src[i]
        if c == "\n":
            push("nl", "\n"); line += 1; i += 1; continue
        if c in " \t\r\f\v":
            i += 1; continue
        if c == "/" and src[i + 1:i + 2] == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c == "/" and src[i + 1:i + 2] == "*":
            j = src.find("*/", i + 2)
            end = n if j < 0 else j + 2
            line += src.count("\n", i, end)
            i = end; continue
        if src.startswith("'''", i):
            j = src.find("'''", i + 3)
            end = n if j < 0 else j
            v = src[i + 3:end]
            push("str", dedent(v)); line += v.count("\n")
            i = n if j < 0 else j + 3; continue
        if c in "'\"`":
            j, v = i + 1, []
            while j < n and src[j] != c:
                if src[j] == "\\" and j + 1 < n:
                    v.append(src[j + 1]); j += 2; continue
                if src[j] == "\n":
                    line += 1
                v.append(src[j]); j += 1
            push("str" if c == "'" else "qid" if c == '"' else "expr", "".join(v))
            i = j + 1; continue
        if src.startswith("<>", i):
            push("sym", "<>"); i += 2; continue
        if c in SYMBOLS:
            push("sym", c); i += 1; continue
        m = ID_RE.match(src, i)
        if m:
            push("num" if m.group(0)[0].isdigit() else "id", m.group(0)); i = m.end(); continue
        i += 1
    push("eof", "")
    return toks


def parse(src):
    T = lex(src)
    st = {"p": 0}
    tables, refs, warnings = [], [], []
    project = ""

    def cur():
        return T[st["p"]]

    def at(k=0):
        return T[min(st["p"] + k, len(T) - 1)]

    def is_sym(v):
        return cur().t == "sym" and cur().v == v

    def is_id(v):
        return cur().t == "id" and cur().v.lower() == v

    def eat():
        t = cur()
        if t.t != "eof":
            st["p"] += 1
        return t

    def skip_nl():
        while cur().t == "nl":
            st["p"] += 1

    def next_non_nl():
        q = st["p"] + 1
        while T[q].t == "nl":
            q += 1
        return T[q]

    def skip_balanced(open_, close):
        d = 0
        while True:
            t = eat()
            if t.t == "eof":
                return
            if t.t == "sym" and t.v == open_:
                d += 1
            elif t.t == "sym" and t.v == close:
                d -= 1
            if d <= 0:
                return

    def skip_to_block():
        while cur().t != "eof" and not is_sym("{"):
            st["p"] += 1
        if is_sym("{"):
            skip_balanced("{", "}")

    def name():
        t = cur()
        if t.t in ("id", "qid", "num"):
            st["p"] += 1
            return t.v
        return None

    def qualified():
        a = name()
        if a is None:
            return None
        parts = [a]
        while is_sym(".") and at(1).t in ("id", "qid", "num"):
            st["p"] += 1
            parts.append(name())
        return parts

    def endpoint():
        a = name()
        if a is None:
            return None
        parts = [a]
        while is_sym("."):
            st["p"] += 1
            if is_sym("("):
                st["p"] += 1
                cols = []
                while cur().t != "eof" and not is_sym(")"):
                    c = name()
                    if c is not None:
                        cols.append(c)
                    else:
                        st["p"] += 1
                if is_sym(")"):
                    st["p"] += 1
                return {"table": ".".join(parts), "cols": cols}
            b = name()
            if b is None:
                break
            parts.append(b)
        if len(parts) < 2:
            return None
        return {"table": ".".join(parts[:-1]), "cols": [parts[-1]]}

    def settings():
        groups, g, depth = [], [], 0
        st["p"] += 1
        while cur().t != "eof":
            t = cur()
            if t.t == "nl":
                st["p"] += 1; continue
            if t.t == "sym" and t.v in ("[", "("):
                depth += 1
            if t.t == "sym" and t.v in ("]", ")"):
                if depth == 0:
                    st["p"] += 1
                    break
                depth -= 1
            if t.t == "sym" and t.v == "," and depth == 0:
                groups.append(g); g = []; st["p"] += 1; continue
            g.append(t); st["p"] += 1
        if g:
            groups.append(g)
        return groups

    def col_settings(groups):
        s = {"pk": False, "note": "", "refs": []}
        for g in groups:
            if not g or g[0].t != "id":
                continue
            k = g[0].v.lower()
            if k == "pk" or (k == "primary" and len(g) > 1 and g[1].t == "id" and g[1].v.lower() == "key"):
                s["pk"] = True
            elif k == "note" and len(g) > 1 and g[1].v == ":":
                s["note"] = " ".join(t.v for t in g[2:] if t.t == "str")
            elif k == "ref" and len(g) > 2 and g[1].v == ":" and g[2].t == "sym" and g[2].v in REF_OPS:
                names = [t.v for t in g[3:] if t.t in ("id", "qid", "num")]
                if len(names) >= 2:
                    s["refs"].append({"op": g[2].v, "ep": {"table": ".".join(names[:-1]), "cols": [names[-1]]}})
        return s

    def join_type(toks):
        out, prev_word = "", False
        for t in toks:
            word = t.t in ("id", "num", "qid")
            if word and prev_word:
                out += " "
            out += t.v
            prev_word = word
        return out

    def table():
        line = cur().line
        st["p"] += 1
        qn = qualified()
        if not qn:
            warnings.append(f"Line {line}: table without a name")
            return None
        alias = None
        if is_id("as"):
            st["p"] += 1
            alias = name()
        if is_sym("["):
            settings()
        skip_nl()
        if not is_sym("{"):
            warnings.append(f"Line {line}: table {'.'.join(qn)} has no {{ … }} block")
            return None
        st["p"] += 1
        t = {"name": qn[-1], "full": ".".join(qn), "alias": alias, "note": "", "cols": []}
        while cur().t != "eof":
            skip_nl()
            if is_sym("}"):
                st["p"] += 1
                break
            if cur().t == "eof":
                break
            if is_id("note") and at(1).t == "sym" and at(1).v == ":":
                st["p"] += 2
                skip_nl()
                if cur().t == "str":
                    t["note"] = eat().v
                continue
            if is_id("note") and next_non_nl().t == "sym" and next_non_nl().v == "{":
                st["p"] += 1; skip_nl(); st["p"] += 1; skip_nl()
                if cur().t == "str":
                    t["note"] = eat().v
                while cur().t != "eof" and not is_sym("}"):
                    st["p"] += 1
                if is_sym("}"):
                    st["p"] += 1
                continue
            if (is_id("indexes") or is_id("checks")) and next_non_nl().t == "sym" and next_non_nl().v == "{":
                st["p"] += 1; skip_nl(); skip_balanced("{", "}")
                continue
            if is_sym("~"):
                st["p"] += 1; name()
                continue
            cname = name()
            if cname is None:
                st["p"] += 1
                continue
            type_toks = []
            while cur().t not in ("nl", "eof") and not is_sym("}"):
                if is_sym("["):
                    if at(1).t == "sym" and at(1).v == "]":
                        type_toks.append(Tok("sym", "[]", 0)); st["p"] += 2
                        continue
                    break
                type_toks.append(eat())
            s = col_settings(settings()) if is_sym("[") else {"pk": False, "note": "", "refs": []}
            t["cols"].append({"name": cname, "type": join_type(type_toks), "pk": s["pk"], "note": s["note"], "refs": s["refs"]})
        return t

    def one_ref():
        a = endpoint()
        if not a:
            return None
        if not (cur().t == "sym" and cur().v in REF_OPS):
            return None
        op = eat().v
        b = endpoint()
        if not b:
            return None
        if is_sym("["):
            settings()
        return {"a": a, "op": op, "b": b}

    def ref():
        line = cur().line
        st["p"] += 1
        rname = ""
        nn = next_non_nl()
        if cur().t in ("id", "qid") and nn.t == "sym" and nn.v in (":", "{"):
            rname = eat().v
        skip_nl()
        out = []
        if is_sym(":"):
            st["p"] += 1; skip_nl()
            r = one_ref()
            if r:
                out.append(r)
        elif is_sym("{"):
            st["p"] += 1
            while cur().t != "eof":
                skip_nl()
                if is_sym("}"):
                    st["p"] += 1
                    break
                r = one_ref()
                if r:
                    out.append(r)
                else:
                    while cur().t not in ("nl", "eof") and not is_sym("}"):
                        st["p"] += 1
        if not out:
            warnings.append(f"Line {line}: could not read this Ref")
        for r in out:
            r["name"] = rname
        return out

    while cur().t != "eof":
        skip_nl()
        t = cur()
        if t.t == "eof":
            break
        if t.t == "id":
            k = t.v.lower()
            if k == "table":
                tb = table()
                if tb:
                    tables.append(tb)
                continue
            if k == "ref":
                refs.extend(ref())
                continue
            if k == "project":
                st["p"] += 1
                nm = name()
                if nm:
                    project = nm
                skip_to_block()
                continue
            if k in ("enum", "tablegroup", "tablepartial", "note", "records", "diagramview"):
                st["p"] += 1
                skip_to_block()
                continue
        st["p"] += 1
    return {"project": project, "tables": tables, "refs": refs, "warnings": warnings}


def table_note(note):
    r = {"kind": "undecided", "grain": "", "source": "", "filters": [], "description": ""}
    if not note:
        return r
    rest = []
    for part in note.split(" | "):
        t = part.strip()
        low = t.lower()
        if low in KIND_BY_LABEL and r["kind"] == "undecided":
            r["kind"] = KIND_BY_LABEL[low]
        elif re.match(r"^grain:\s*", t, re.I):
            r["grain"] = re.sub(r"^grain:\s*", "", t, flags=re.I)
        elif re.match(r"^source:\s*", t, re.I):
            r["source"] = re.sub(r"^source:\s*", "", t, flags=re.I)
        elif re.match(r"^filter:\s*", t, re.I):
            r["filters"].append(re.sub(r"^filter:\s*", "", t, flags=re.I))
        else:
            rest.append(part)
    r["description"] = " | ".join(rest).strip()
    return r


def col_note(note):
    r = {"key": False, "kind": "", "status": "", "dwh": "", "logic": "", "notes": ""}
    if not note:
        return r
    rest = []
    for part in note.split(" | "):
        s = part.strip()
        low = s.lower()
        if low == "key":
            r["key"] = True
        elif low in ("measure", "attribute"):
            r["kind"] = low
        elif low in STATUS_BY_LABEL and not r["status"]:
            r["status"] = STATUS_BY_LABEL[low]
        elif re.match(r"^dwh:\s*", s, re.I):
            r["dwh"] = re.sub(r"^dwh:\s*", "", s, flags=re.I)
        elif re.match(r"^logic:\s*", s, re.I):
            r["logic"] = re.sub(r"^logic:\s*", "", s, flags=re.I)
        else:
            rest.append(part)
    r["notes"] = " | ".join(rest).strip()
    return r


def layout(ents, rels, attrs):
    idx = {e["id"]: i for i, e in enumerate(ents)}
    level = [0] * len(ents)
    for _ in range(len(ents)):
        changed = False
        for r in rels:
            if r["card"] == "N:M":
                continue
            a, b = idx[r["from"]], idx[r["to"]]
            if level[a] + 1 < len(ents) and level[b] < level[a] + 1:
                level[b] = level[a] + 1
                changed = True
        if not changed:
            break
    count = {}
    for a in attrs:
        count[a["entityId"]] = count.get(a["entityId"], 0) + 1
    col_y = {}
    for i, e in enumerate(ents):
        lv = level[i]
        y = col_y.get(lv, 60)
        e["x"], e["y"] = 60 + lv * 420, y
        col_y[lv] = y + 190 + 30 * count.get(e["id"], 0)


def to_model(parsed, readable=True, as_dwh=False, name=None):
    lookup = {}
    for i, t in enumerate(parsed["tables"]):
        for k in (t["full"], t["name"], t["alias"]):
            if k and k.lower() not in lookup:
                lookup[k.lower()] = i

    def find(n):
        return lookup.get(str(n).lower())

    rels = list(parsed["refs"])
    for t in parsed["tables"]:
        for c in t["cols"]:
            for x in c["refs"]:
                rels.append({"a": {"table": t["full"], "cols": [c["name"]]}, "op": x["op"], "b": x["ep"], "name": ""})
    key_cols = set()
    for r in rels:
        for ep in (r["a"], r["b"]):
            ti = find(ep["table"])
            if ti is not None:
                for c in ep["cols"]:
                    key_cols.add(f"{ti}|{c.lower()}")
    bare = {}
    for t in parsed["tables"]:
        bare[t["name"].lower()] = bare.get(t["name"].lower(), 0) + 1
    ids = set()

    def uniq(base):
        i, k = base, 2
        while i in ids:
            i = f"{base}_{k}"
            k += 1
        ids.add(i)
        return i

    ents = []
    for i, t in enumerate(parsed["tables"]):
        nm = t["full"] if bare[t["name"].lower()] > 1 else t["name"]
        meta = table_note(t["note"])
        ents.append({"id": uniq("e_" + snake_id(nm)), "name": humanize(nm, True) if readable else nm, "kind": meta["kind"],
                     "grain": meta["grain"], "source": meta["source"], "filters": meta["filters"], "description": meta["description"],
                     "x": 0, "y": 0, "order": i + 1})
    attrs, col_id = [], {}
    for i, t in enumerate(parsed["tables"]):
        for j, c in enumerate(t["cols"]):
            meta = col_note(c["note"])
            is_key = meta["key"] or c["pk"] or f"{i}|{c['name'].lower()}" in key_cols
            kind = "key" if is_key else (meta["kind"] or ("measure" if MEASURE_TYPE.match(c["type"]) else "attribute"))
            a = {"id": uniq("a_" + snake_id(t["name"]) + "_" + snake_id(c["name"])), "entityId": ents[i]["id"],
                 "name": humanize(c["name"], False) if readable else c["name"], "kind": kind,
                 "status": meta["status"] or ("available" if as_dwh else "unassessed")}
            dwh = meta["dwh"] or (f"{t['full']}.{c['name']}" if as_dwh else "")
            if dwh:
                a["dwh"] = dwh
            if meta["logic"]:
                a["logic"] = meta["logic"]
            if meta["notes"]:
                a["notes"] = meta["notes"]
            a["order"] = j + 1
            attrs.append(a)
            col_id.setdefault(f"{i}|{c['name'].lower()}", a["id"])
    relations, seen = [], set()
    ref_names = {r["name"] for r in rels if r["name"]}

    def label_of(n):
        m = re.match(r"^(.*)_(\d+)$", n)
        return human_label(m.group(1) if m and m.group(1) in ref_names else n)

    for r in rels:
        ia, ib = find(r["a"]["table"]), find(r["b"]["table"])
        if ia is None or ib is None or ia == ib:
            continue
        if r["op"] == ">":
            frm, to, card, fc, tc = ib, ia, "1:N", r["b"]["cols"], r["a"]["cols"]
        elif r["op"] == "<":
            frm, to, card, fc, tc = ia, ib, "1:N", r["a"]["cols"], r["b"]["cols"]
        elif r["op"] == "-":
            frm, to, card, fc, tc = ia, ib, "1:1", r["a"]["cols"], r["b"]["cols"]
        else:
            frm, to, card, fc, tc = ia, ib, "N:M", r["a"]["cols"], r["b"]["cols"]
        key = "|".join(sorted([str(frm), str(to)]))
        if key in seen:
            continue
        seen.add(key)
        keys = []
        for j in range(max(len(fc), len(tc))):
            kf = col_id.get(f"{frm}|{fc[j].lower()}", "") if j < len(fc) else ""
            kt = col_id.get(f"{to}|{tc[j].lower()}", "") if j < len(tc) else ""
            if kf or kt:
                keys.append({"from": kf, "to": kt})
        relations.append({"id": uniq("r_" + snake_id(parsed["tables"][frm]["name"]) + "_" + snake_id(parsed["tables"][to]["name"])),
                          "from": ents[frm]["id"], "to": ents[to]["id"], "card": card,
                          "label": label_of(r["name"]) if r["name"] else "", "keys": keys})
    layout(ents, relations, attrs)
    relations.sort(key=lambda r: r["id"])
    model_name = name or (humanize(parsed["project"], True) if parsed["project"] else "Imported model")
    return {"format": "zbml/2", "name": model_name, "entities": ents, "relations": relations, "attributes": attrs}


def merge(base, imp):
    out = json.loads(json.dumps(base))
    ids = {x["id"] for x in out["entities"] + out["attributes"] + out["relations"]}

    def uniq(b):
        i, k = b, 2
        while i in ids:
            i = f"{b}_{k}"
            k += 1
        ids.add(i)
        return i

    by_name = {e["name"].strip().lower(): e for e in out["entities"]}
    mapping, added = {}, {"entities": 0, "attributes": 0, "relations": 0}
    offset = (max([0] + [e.get("x", 0) for e in out["entities"]]) + 420) if out["entities"] else 0
    max_eo = max([0] + [e.get("order", 0) for e in out["entities"]])
    for e in imp["entities"]:
        ex = by_name.get(e["name"].strip().lower())
        if ex:
            mapping[e["id"]] = ex["id"]
            continue
        max_eo += 1
        ne = dict(e, id=uniq(e["id"]), x=e["x"] + offset, order=max_eo)
        out["entities"].append(ne)
        by_name[ne["name"].strip().lower()] = ne
        mapping[e["id"]] = ne["id"]
        added["entities"] += 1
    have = {(a.get("entityId") or "") + "|" + a["name"].strip().lower(): a["id"] for a in out["attributes"]}
    attr_map = {}
    max_ao = max([0] + [a.get("order", 0) for a in out["attributes"]])
    for a in imp["attributes"]:
        eid = mapping.get(a["entityId"], "")
        k = eid + "|" + a["name"].strip().lower()
        if k in have:
            attr_map[a["id"]] = have[k]
            continue
        nid = uniq(a["id"])
        have[k] = nid
        attr_map[a["id"]] = nid
        max_ao += 1
        out["attributes"].append(dict(a, id=nid, entityId=eid, order=max_ao))
        added["attributes"] += 1
    rel_keys = {"|".join(sorted([r["from"], r["to"]])) for r in out["relations"]}
    for r in imp["relations"]:
        f, t = mapping.get(r["from"]), mapping.get(r["to"])
        if not f or not t or f == t:
            continue
        k = "|".join(sorted([f, t]))
        if k in rel_keys:
            continue
        rel_keys.add(k)
        keys = [{"from": attr_map.get(x["from"], ""), "to": attr_map.get(x["to"], "")} for x in r.get("keys", [])]
        out["relations"].append(dict(r, id=uniq(r["id"]), **{"from": f, "to": t}, keys=[x for x in keys if x["from"] or x["to"]]))
        added["relations"] += 1
    return out, added


def main(argv=None):
    ap = argparse.ArgumentParser(description="Convert DBML into the editor's model JSON (ZBML).")
    ap.add_argument("input", help="DBML file")
    ap.add_argument("-o", "--output", help="output JSON file (default: input name with .json)")
    ap.add_argument("--merge-into", help="existing model JSON to add the DBML to")
    ap.add_argument("--raw-names", action="store_true", help="keep table and column names exactly as written")
    ap.add_argument("--dwh", action="store_true", help="columns exist in the DWH: mark Available and fill DWH source")
    ap.add_argument("--name", help="model name")
    args = ap.parse_args(argv)

    src = Path(args.input).read_text(encoding="utf-8")
    parsed = parse(src)
    imported = to_model(parsed, readable=not args.raw_names, as_dwh=args.dwh, name=args.name)
    if args.merge_into:
        base = json.loads(Path(args.merge_into).read_text(encoding="utf-8"))
        result, added = merge(base, imported)
        out = Path(args.output or args.merge_into)
        summary = f"added {added['entities']} tables, {added['attributes']} attributes, {added['relations']} relations"
    else:
        result = imported
        out = Path(args.output) if args.output else Path(args.input).with_suffix(".json")
        summary = f"{len(result['entities'])} tables, {len(result['attributes'])} attributes, {len(result['relations'])} relations"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{out}: {summary}")
    for w in parsed["warnings"]:
        print("  skipped:", w)
    if not imported["entities"]:
        print("No tables found. Is this DBML?", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
