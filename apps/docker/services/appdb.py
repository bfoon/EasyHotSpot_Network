"""A web app's own database as a small REST API: rows of the tables its owner chose, nothing else.

Only PostgreSQL (the part of the app that runs a postgres image). The box connects straight to that container, with the
app's own settings. Names are checked against the database's catalogue and quoted by the driver; values always travel as
parameters. Columns that look like passwords, tokens or codes are never shown, searched or written."""
import datetime
import decimal
import re
import uuid

from .engine import DockerError, call

IMAGES = re.compile(r"(^|/)(postgres|postgis|timescaledb|pgvector|supabase/postgres)\b", re.I)
SECRET = re.compile(r"pass(word|wd|code)?|secret|token|api_?key|private|hash$|session_?(key|data)|otp|cvv|\bpin\b|_pin$", re.I)
LOCKED = re.compile(r"^(is_superuser|is_staff|user_permissions)$", re.I)           # readable, never written: no new admins
NEVER = re.compile(r"^(django_session|django_migrations|authtoken_token|.*_token|sessions?|migrations)$", re.I)
OPS = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "like": "ILIKE"}


class DataError(DockerError):
    pass


def part(app):
    """(part's name, its settings) of the app's PostgreSQL, or (None, None)."""
    for name, s in (app.spec.get("services") or {}).items():
        if name != app.main and IMAGES.search(str(s.get("image", "")).split("@")[0]):
            return name, s
    return None, None


def connect(app):
    import psycopg
    name, s = part(app)
    if not name:
        raise DataError("This app has no PostgreSQL database part, so there is no data API for it.")
    ip = call("docker_ip", name=f"ehs-{app.name}-{name}", timeout=20).get("ip")
    if not ip:
        raise DataError("The app's database is not running.")
    env = s.get("env") or {}
    user = env.get("POSTGRES_USER") or "postgres"
    try:
        return psycopg.connect(host=ip, port=5432, user=user, password=env.get("POSTGRES_PASSWORD") or "",
                               dbname=env.get("POSTGRES_DB") or user, connect_timeout=5, autocommit=True,
                               options="-c statement_timeout=10000")
    except psycopg.Error as e:
        raise DataError(f"The app's database did not answer: {str(e).strip()[:160]}") from None


def schema(conn):
    """{table: {"columns": {name: type}, "key": primary key or "", "rows": about}} of the public schema."""
    out = {}
    for t, rows in conn.execute("SELECT c.relname, GREATEST(c.reltuples, 0)::bigint FROM pg_class c JOIN pg_namespace n "
                                "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m') "
                                "ORDER BY 1"):
        if not NEVER.match(t):
            out[t] = {"columns": {}, "key": "", "rows": rows}
    for t, c, typ in conn.execute("SELECT table_name, column_name, data_type FROM information_schema.columns "
                                  "WHERE table_schema = 'public' ORDER BY ordinal_position"):
        if t in out and not SECRET.search(c):
            out[t]["columns"][c] = typ
    for t, c in conn.execute("SELECT tc.table_name, kc.column_name FROM information_schema.table_constraints tc JOIN "
                             "information_schema.key_column_usage kc USING (constraint_schema, constraint_name) "
                             "WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = 'public'"):
        if t in out and c in out[t]["columns"]:
            out[t]["key"] = c
    return out


def tables(app):
    """Every table the owner can choose from (the settings page)."""
    with connect(app) as conn:
        return schema(conn)


def _table(conn, table, allowed):
    if table not in (allowed or []):
        raise DataError(f"This access may not see “{str(table)[:60]}”. Allowed: {', '.join(allowed or []) or 'no table yet'}.")
    t = schema(conn).get(table)
    if t is None:
        raise DataError(f"There is no table “{str(table)[:60]}”.")
    return t


def _col(t, name):
    if name not in t["columns"]:
        raise DataError(f"There is no column “{str(name)[:60]}” to use here. Columns: {', '.join(t['columns'])}.")
    from psycopg import sql
    return sql.Identifier(name)


def _where(t, where):
    """{"status": "paid", "total": {"gt": 100}, "id": {"in": [1, 2]}, "note": null} → SQL and its values."""
    from psycopg import sql
    parts, vals = [], []
    for name, cond in (where or {}).items():
        col = _col(t, name)
        for op, v in (cond.items() if isinstance(cond, dict) else [("eq", cond)]):
            if v is None and op in ("eq", "ne"):
                parts.append(sql.SQL("{} IS " + ("" if op == "eq" else "NOT ") + "NULL").format(col))
            elif op == "in" and isinstance(v, list) and len(v) <= 500:
                parts.append(sql.SQL("{}::text = ANY(%s)").format(col))
                vals.append([str(x) for x in v])
            elif op == "like":
                parts.append(sql.SQL("{}::text ILIKE %s").format(col))
                vals.append(str(v))
            elif op in OPS:
                parts.append(sql.SQL("{} " + OPS[op] + " %s").format(col))
                vals.append(v)
            else:
                raise DataError(f"“{str(op)[:20]}” is not a comparison: use eq, ne, lt, lte, gt, gte, like or in.")
    return (sql.SQL(" WHERE ") + sql.SQL(" AND ").join(parts) if parts else sql.SQL("")), vals


def _plain(v):
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, memoryview)):
        return f"({len(v)} bytes)"
    if isinstance(v, (datetime.timedelta,)):
        return str(v)
    return v


def _run(conn, q, vals):
    import psycopg
    try:
        cur = conn.execute(q, vals)
        if cur.description is None:
            return []
        names = [d.name for d in cur.description]
        return [{n: _plain(v) for n, v in zip(names, row)} for row in cur.fetchall()]
    except psycopg.Error as e:
        raise DataError(f"The database refused: {str(e).strip().splitlines()[0][:200]}") from None


def rows(app, allowed, table, where=None, columns=None, order="", limit=50, offset=0):
    from psycopg import sql
    limit, offset = max(1, min(int(limit or 50), 500)), max(0, int(offset or 0))
    with connect(app) as conn:
        t = _table(conn, table, allowed)
        cols = [_col(t, c) for c in (columns or t["columns"])]
        w, vals = _where(t, where)
        q = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(cols), sql.Identifier(table)) + w
        by = (order or t["key"] or "").strip()
        if by:
            q += sql.SQL(" ORDER BY {}" + (" DESC" if by.startswith("-") else "")).format(_col(t, by.lstrip("-")))
        got = _run(conn, q + sql.SQL(" LIMIT %s OFFSET %s"), [*vals, limit + 1, offset])
    return {"table": table, "rows": got[:limit], "more": len(got) > limit, "next_offset": offset + limit if len(got) > limit else None}


def _values(t, values):
    if not isinstance(values, dict) or not values:
        raise DataError("Give the values as {column: value}.")
    for c in values:
        if LOCKED.match(c):
            raise DataError(f"“{c}” can't be changed through the API.")
    from psycopg.types.json import Json
    return [(_col(t, c), Json(v) if isinstance(v, dict) or t["columns"][c] in ("json", "jsonb") else v) for c, v in values.items()]


def _shown(t):
    from psycopg import sql
    return sql.SQL(", ").join(sql.Identifier(c) for c in t["columns"])


def add(app, allowed, table, values):
    from psycopg import sql
    with connect(app) as conn:
        t = _table(conn, table, allowed)
        vs = _values(t, values)
        q = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING {}").format(
            sql.Identifier(table), sql.SQL(", ").join(c for c, _ in vs), sql.SQL(", ").join([sql.Placeholder()] * len(vs)), _shown(t))
        return {"added": _run(conn, q, [v for _, v in vs])[0]}


def _one(t, table, id):
    from psycopg import sql
    if not t["key"]:
        raise DataError(f"“{table}” has no single primary key, so its rows can't be changed one by one.")
    return sql.SQL(" WHERE {}::text = %s").format(sql.Identifier(t["key"])), [str(id)]


def change(app, allowed, table, id, values):
    from psycopg import sql
    with connect(app) as conn:
        t = _table(conn, table, allowed)
        vs = _values(t, values)
        w, key = _one(t, table, id)
        q = sql.SQL("UPDATE {} SET {}").format(sql.Identifier(table), sql.SQL(", ").join(sql.SQL("{} = %s").format(c) for c, _ in vs)) \
            + w + sql.SQL(" RETURNING {}").format(_shown(t))
        got = _run(conn, q, [v for _, v in vs] + key)
    if not got:
        raise DataError(f"There is no row {str(id)[:40]} in “{table}”.")
    return {"changed": got[0]}


def delete(app, allowed, table, id):
    from psycopg import sql
    with connect(app) as conn:
        t = _table(conn, table, allowed)
        w, key = _one(t, table, id)
        got = _run(conn, sql.SQL("DELETE FROM {}").format(sql.Identifier(table)) + w + sql.SQL(" RETURNING {}").format(sql.Identifier(t["key"])), key)
    if not got:
        raise DataError(f"There is no row {str(id)[:40]} in “{table}”.")
    return {"deleted": id}
