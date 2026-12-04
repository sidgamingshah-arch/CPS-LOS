#!/usr/bin/env python3
"""
Shared helpers for the two Flyway lines every data service carries (G1, PostgreSQL profile):

  <service>/src/main/resources/db/migration/            the SQLite line (the default store)
  <service>/src/main/resources/db/migration-postgres/   the PostgreSQL twin line

Used by scripts/pg_twin_baseline.py (generates a Postgres baseline from the fully-migrated SQLite schema),
scripts/check_migration_parity.py (the static twin rule) and scripts/e2e_postgres_profile.py (the live
schema-equivalence check). Pure standard library; importing it starts nothing.

THE TWIN RULE (docs/DEPLOYMENT-HA-DR.md §3):
  * the Postgres line STARTS with one baseline, V<b>__postgres_baseline.sql, whose version b is the SQLite
    line's highest version at the moment it was generated: it holds the END SHAPE of SQLite V1..b (the SQLite-only
    table rebuilds need no Postgres counterpart — Postgres starts at the shape they arrive at);
  * every SQLite migration ABOVE b has a Postgres migration with the IDENTICAL version (and description), and
    every Postgres migration other than the baseline has a SQLite twin;
  * both lines therefore share one version floor per service, so the numbering rule in CLAUDE.md (strictly
    above the service's highest) applies to the pair.
"""
import os
import re
import sqlite3

# HELIX_PARITY_ROOT points the static checks at another tree (the suite plants a one-line-only migration in a copy).
ROOT = os.environ.get("HELIX_PARITY_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DATA_SERVICES = ["config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limit",
                 "workflow"]

# One Postgres schema per service (docs/DEPLOYMENT-HA-DR.md §2): the service's short name — except limit-service,
# whose schema is `limits` (LIMIT is a reserved word in PostgreSQL).
SCHEMA = {s: ("limits" if s == "limit" else s) for s in DATA_SERVICES}

MIGRATION_RE = re.compile(r"^V([0-9]+(?:[._][0-9]+)*)__(.+)\.sql$")
BASELINE_DESC = "postgres_baseline"


def sqlite_dir(svc):
    return os.path.join(ROOT, f"{svc}-service", "src", "main", "resources", "db", "migration")


def postgres_dir(svc):
    return os.path.join(ROOT, f"{svc}-service", "src", "main", "resources", "db", "migration-postgres")


def version_key(v):
    """Flyway orders versions numerically part by part ('1.5' < '1.13' < '2')."""
    return tuple(int(p) for p in re.split(r"[._]", v))


def migrations(directory):
    """[(version, description, filename)] in Flyway order."""
    out = []
    if not os.path.isdir(directory):
        return out
    for f in os.listdir(directory):
        m = MIGRATION_RE.match(f)
        if m:
            out.append((m.group(1), m.group(2), f))
    out.sort(key=lambda t: version_key(t[0]))
    return out


def build_sqlite(svc, upto=None, path=":memory:"):
    """Apply the service's SQLite line (V1.. upto, inclusive) to a fresh database; return the connection."""
    con = sqlite3.connect(path)
    for v, _desc, f in migrations(sqlite_dir(svc)):
        if upto is not None and version_key(v) > version_key(upto):
            break
        with open(os.path.join(sqlite_dir(svc), f), encoding="utf-8") as fh:
            con.executescript(fh.read())
    con.commit()
    return con


# ------------------------------------------------------------------ SQLite schema introspection

def split_top(s, sep=","):
    """Split s on sep at parenthesis depth 0, outside quotes."""
    parts, buf, depth, quote = [], [], 0, None
    for ch in s:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"`[":
            quote = "]" if ch == "[" else ch
            buf.append(ch)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def tokens(s):
    """Tokenise a column definition: words, quoted strings and balanced (...) groups stay whole."""
    out, i, n = [], 0, len(s)
    while i < n:
        ch = s[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "'\"`":
            j = i + 1
            while j < n:
                if s[j] == ch:
                    if j + 1 < n and s[j + 1] == ch:   # doubled quote inside a literal
                        j += 2
                        continue
                    break
                j += 1
            out.append(s[i:j + 1])
            i = j + 1
            continue
        if ch == "(":
            depth, j = 0, i
            quote = None
            while j < n:
                c = s[j]
                if quote:
                    if c == quote:
                        quote = None
                elif c in "'\"":
                    quote = c
                elif c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out.append(s[i:j + 1])
            i = j + 1
            continue
        j = i
        while j < n and not s[j].isspace() and s[j] not in "(":
            j += 1
        out.append(s[i:j])
        i = j
    return out


def unquote(name):
    name = name.strip()
    if len(name) >= 2 and name[0] in "\"`[" and name[-1] in "\"`]":
        return name[1:-1]
    return name


TABLE_CONSTRAINT_HEADS = ("primary", "unique", "check", "foreign", "constraint")


def strip_comments(sql):
    """Remove -- and /* */ comments outside quoted literals (rebuilt tables keep their migration's comments)."""
    out, i, n, quote = [], 0, len(sql), None
    while i < n:
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_table(sql):
    """CREATE TABLE text (as sqlite_master keeps it) -> (columns, table_constraints).

    columns: [{name, type, notnull, default, pk, unique, check}] ; table_constraints: [raw text]."""
    sql = strip_comments(sql)
    body = sql[sql.index("(") + 1: sql.rindex(")")]
    cols, cons = [], []
    for part in split_top(body):
        head = part.split(None, 1)[0].lower().strip("\"`[]")
        if head in TABLE_CONSTRAINT_HEADS and not part.strip().startswith(('"', "`", "[")):
            # a column literally named 'primary'/'unique'/... would be quoted (SQL reserved words): see CLAUDE.md
            cons.append(part)
            continue
        toks = tokens(part)
        name = unquote(toks[0])
        typ, k = [], 1
        while k < len(toks) and toks[k].lower() not in ("not", "null", "primary", "unique", "default", "check",
                                                         "references", "collate", "constraint", "generated",
                                                         "as"):
            typ.append(toks[k])
            k += 1
        col = {"name": name, "type": " ".join(typ).lower().replace(" (", "("), "notnull": False, "default": None,
               "pk": False, "unique": False, "check": []}
        while k < len(toks):
            t = toks[k].lower()
            if t == "not" and k + 1 < len(toks) and toks[k + 1].lower() == "null":
                col["notnull"] = True
                k += 2
            elif t == "null":
                k += 1
            elif t == "primary":
                col["pk"] = True
                k += 2
                while k < len(toks) and toks[k].lower() in ("asc", "desc", "autoincrement"):
                    k += 1
            elif t == "unique":
                col["unique"] = True
                k += 1
            elif t == "default":
                col["default"] = toks[k + 1]
                k += 2
            elif t == "check":
                col["check"].append(toks[k + 1])
                k += 2
            elif t == "constraint":
                k += 2
            elif t == "collate":
                k += 2
            elif t == "references":
                k += 2
                while k < len(toks) and toks[k].lower() not in ("not", "null", "primary", "unique", "default",
                                                                 "check", "constraint"):
                    k += 1
            else:
                raise ValueError(f"unparsed column token {toks[k]!r} in {part!r}")
        cols.append(col)
    return cols, cons


def sqlite_schema(con):
    """{table: {"columns": [...], "constraints": [...], "indexes": [{name, unique, sql}]}} of a live SQLite db."""
    out = {}
    for name, sql in con.execute("select name, sql from sqlite_master where type='table' "
                                 "and name not like 'sqlite_%' and name <> 'flyway_schema_history' order by name"):
        cols, cons = parse_table(sql)
        out[name] = {"columns": cols, "constraints": cons, "indexes": []}
    for name, tbl, sql in con.execute("select name, tbl_name, sql from sqlite_master where type='index' "
                                      "and sql is not null order by name"):
        if tbl in out:
            out[tbl]["indexes"].append({"name": name, "unique": sql.lower().startswith("create unique"),
                                        "sql": sql})
    others = [r for r in con.execute("select type, name from sqlite_master where type in ('view','trigger')")]
    if others:
        raise ValueError(f"views / triggers are not translated by the twin generator: {others}")
    return out


# ------------------------------------------------------------------ type families (shared by generator + checks)

def sqlite_family(decl):
    """The type family a SQLite declared type stands for in this platform's schema."""
    d = (decl or "").lower()
    base = re.sub(r"\(.*", "", d).strip()
    if base in ("integer", "int", "bigint", "smallint", "tinyint", "int8", "int4", "int2"):
        return "integer"
    if base in ("float", "double", "double precision", "real"):
        return "float"
    if base in ("boolean", "bool"):
        return "boolean"
    if base in ("timestamp", "datetime"):
        return "timestamp"
    if base == "date":
        return "date"
    if base == "time":
        return "time"
    if base in ("numeric", "decimal"):
        return "numeric"
    if base in ("blob", "varbinary", "binary", "bytea"):
        return "binary"
    return "text"   # varchar(n), char(n), clob, text, nvarchar, '' (untyped)


def postgres_family(data_type):
    """The family of an information_schema.columns.data_type value."""
    d = (data_type or "").lower()
    if d in ("integer", "bigint", "smallint"):
        return "integer"
    if d in ("double precision", "real"):
        return "float"
    if d == "boolean":
        return "boolean"
    if d.startswith("timestamp"):
        return "timestamp"
    if d == "date":
        return "date"
    if d.startswith("time"):
        return "time"
    if d == "numeric":
        return "numeric"
    if d == "bytea":
        return "binary"
    if d in ("text", "character varying", "character"):
        return "text"
    return "other:" + d
