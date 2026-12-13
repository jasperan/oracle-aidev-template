"""Project conventions, checked mechanically.

The database-backed tests skip themselves when Oracle is unreachable, so nothing else would
notice a statement Oracle rejects, a bypassed connection pool, code that names a column the
schema does not have, or a published credential. These checks read the source instead of
running it.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_FILES = sorted((ROOT / "app").glob("*.py"))
SCRIPTS = ROOT / "scripts"
SQL_FILES = sorted(SCRIPTS.glob("*.sql"))

# Column names the project avoids: reserved words or keywords in Oracle SQL.
RESERVED_COLUMN_NAMES = set("mode level comment value date type status user role size".split())

# Constructs from other dialects that Oracle rejects (checked with bind names removed).
NOT_ORACLE_SQL = {
    r"\bROWNUM\b": "use FETCH FIRST :n ROWS ONLY instead of ROWNUM",
    r"\bLIMIT\b": "Oracle has no LIMIT; use FETCH FIRST :n ROWS ONLY",
    r"\bNOW\s*\(": "Oracle has no NOW(); use CURRENT_TIMESTAMP",
    r"\bRETURNING\s+\*": "use RETURNING col INTO :bind, with the bind made by cursor.var()",
    r"\bAUTO_INCREMENT\b|\bSERIAL\b|\bNEXTVAL\b|\bCREATE\s+SEQUENCE\b": (
        "use NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
    ),
}


# --- helpers ---------------------------------------------------------------------------


class _ExecuteCalls(ast.NodeVisitor):
    """Every ``<cursor>.execute(...)`` / ``executemany(...)`` call with its enclosing function."""

    def __init__(self) -> None:
        self.found: list[tuple[ast.Call, ast.AST | None]] = []
        self._functions: list[ast.AST] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._functions.append(node)
        self.generic_visit(node)
        self._functions.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in {"execute", "executemany"}:
            self.found.append((node, self._functions[-1] if self._functions else None))
        self.generic_visit(node)


def _execute_calls() -> Iterator[tuple[Path, ast.Call, ast.AST | None]]:
    for path in APP_FILES:
        visitor = _ExecuteCalls()
        visitor.visit(ast.parse(path.read_text(), filename=str(path)))
        for call, function in visitor.found:
            yield path, call, function


def _literal(call: ast.Call) -> str | None:
    first = call.args[0] if call.args else None
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return None


def _app_sql() -> list[tuple[str, ast.Call, ast.AST | None, str]]:
    """(location, call, enclosing function, statement text) for every literal statement."""
    statements = []
    for path, call, function in _execute_calls():
        sql = _literal(call)
        if sql is not None:
            statements.append((f"{path.name}:{call.lineno}", call, function, sql))
    return statements


def _without_binds(sql: str) -> str:
    return re.sub(r":\w+", ":", sql)


def _strip_comments(text: str) -> str:
    return re.sub(r"--[^\n]*", "", text)


def _balanced(text: str, open_at: int) -> str:
    """Text inside the parenthesis that opens at ``open_at``."""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_at + 1 : i]
    return text[open_at + 1 :]


def _column_definitions(body: str) -> list[tuple[str, str]]:
    """(name, rest of definition) for each column in a CREATE TABLE / ADD ( ... ) body."""
    items: list[str] = []
    depth, current = 0, []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            items.append("".join(current))
            current = []
        else:
            current.append(ch)
    items.append("".join(current))
    constraint_words = {"CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK"}
    columns = []
    for item in items:
        words = item.split()
        if words and words[0].upper() not in constraint_words:
            columns.append((words[0], " ".join(words[1:])))
    return columns


def _ddl() -> list[tuple[str, str, str]]:
    """(table, column, definition) for every column the scripts create or add."""
    columns = []
    for path in SQL_FILES:
        text = _strip_comments(path.read_text())
        for match in re.finditer(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\(", text, re.IGNORECASE
        ):
            body = _balanced(text, match.end() - 1)
            columns += [(match[1], n, d) for n, d in _column_definitions(body)]
        for match in re.finditer(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s*(\()?", text, re.IGNORECASE):
            if match[2]:
                body = _balanced(text, match.end() - 1)
            else:
                body = re.sub(r"^COLUMN\s+", "", text[match.end() :].split(";", 1)[0], flags=re.I)
            columns += [(match[1], n, d) for n, d in _column_definitions(body)]
    return columns


def _fresh_schema_text() -> dict[str, str]:
    """table -> DDL in scripts/init-schema.sql that creates or alters it (lower-cased).

    Only that file counts: it is the schema a fresh database gets.
    """
    schema: dict[str, str] = {}
    text = _strip_comments((SCRIPTS / "init-schema.sql").read_text())
    for match in re.finditer(
        r"(?:CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?|ALTER\s+TABLE\s+)(\w+)", text, re.IGNORECASE
    ):
        statement = text[match.start() :].split(";", 1)[0]
        schema[match[1].lower()] = schema.get(match[1].lower(), "") + statement.lower()
    return schema


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text))


# --- Python side ------------------------------------------------------------------------


def test_sql_is_a_literal_with_bind_variables():
    """User input reaches SQL only through :bind parameters."""
    calls = list(_execute_calls())
    assert calls, "no cursor.execute() calls found: the scan is not looking at the right files"
    offenders = [f"{p.name}:{c.lineno}" for p, c, _ in calls if _literal(c) is None]
    assert not offenders, f"SQL must be a plain string literal, not built at runtime: {offenders}"


def test_connections_come_only_from_the_pool():
    """app.db owns the pool; everything else uses get_connection()."""
    standalone = {"connect", "connect_async", "create_pool", "create_pool_async"}
    offenders = []
    for path in APP_FILES:
        if path.name == "db.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                if node.func.attr in standalone and getattr(owner, "id", None) == "oracledb":
                    offenders.append(f"{path.name}:{node.lineno} oracledb.{node.func.attr}()")
                named_pool = str(getattr(owner, "id", "")).endswith("pool")
                if node.func.attr == "acquire" and (named_pool or isinstance(owner, ast.Call)):
                    offenders.append(f"{path.name}:{node.lineno} .acquire() on a pool")
            if isinstance(node, ast.ImportFrom) and node.module == "oracledb":
                names = {a.name for a in node.names} & standalone
                offenders += [f"{path.name}:{node.lineno} from oracledb import {n}" for n in names]
    assert not offenders, f"open connections through app.db.get_connection(): {offenders}"


def test_statements_use_oracle_dialect():
    statements = _app_sql()
    assert statements, "no literal SQL found"
    problems = []
    for where, _, _, sql in statements:
        plain = _without_binds(sql)
        for pattern, advice in NOT_ORACLE_SQL.items():
            if re.search(pattern, plain, re.IGNORECASE):
                problems.append(f"{where}: {advice}")
    assert not problems, "\n".join(problems)


def test_vector_distance_uses_cosine_with_a_bound_vector_and_a_row_limit():
    """Queries must match the COSINE vector indexes and must not sort the whole table."""
    problems = []
    for where, _, _, sql in _app_sql():
        for match in re.finditer(r"VECTOR_DISTANCE\s*\(([^)]*)\)", sql, re.IGNORECASE):
            args = [a.strip() for a in match[1].split(",")]
            if len(args) != 3 or not args[1].startswith(":") or args[2].upper() != "COSINE":
                problems.append(f"{where}: VECTOR_DISTANCE(col, :vec, COSINE) expected, got {args}")
        if re.search(r"ORDER\s+BY\s+VECTOR_DISTANCE", sql, re.IGNORECASE) and not re.search(
            r"FETCH\s+FIRST\s+(\d+|:\w+)\s+ROWS?\s+ONLY", sql, re.IGNORECASE
        ):
            problems.append(f"{where}: nearest-neighbour ORDER BY needs FETCH FIRST n ROWS ONLY")
    assert not problems, "\n".join(problems)


def test_returning_into_uses_a_cursor_var():
    """Oracle returns generated ids through an output bind created with cursor.var()."""
    problems = []
    for where, _, function, sql in _app_sql():
        if not re.search(r"\bRETURNING\b", sql, re.IGNORECASE):
            continue
        if not re.search(r"RETURNING\s+\w+(\s*,\s*\w+)*\s+INTO\s+:\w+", sql, re.IGNORECASE):
            problems.append(f"{where}: RETURNING must be RETURNING col INTO :bind")
        makes_var = function is not None and any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "var"
            for n in ast.walk(function)
        )
        if not makes_var:
            problems.append(f"{where}: the INTO bind must be created with cursor.var(...)")
    assert not problems, "\n".join(problems)


# --- SQL scripts and their agreement with the code ---------------------------------------


def test_ddl_follows_oracle_conventions():
    columns = _ddl()
    assert columns, "no columns parsed from scripts/*.sql"
    problems = []
    for table, name, definition in columns:
        where = f"{table}.{name}"
        if name.lower() in RESERVED_COLUMN_NAMES:
            problems.append(f"{where}: reserved word as a column name")
        if name.lower() == "id" and not re.fullmatch(
            r"NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY", definition, re.IGNORECASE
        ):
            problems.append(f"{where}: id must be NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY")
        if re.match(r"VECTOR\s*\(", definition, re.IGNORECASE):
            problems.append(f"{where}: declare VECTOR without a dimension")
        varchar = re.match(r"VARCHAR2\s*\(\s*(\d+)", definition, re.IGNORECASE)
        if varchar and int(varchar[1]) > 4000:
            problems.append(f"{where}: text longer than 4000 bytes belongs in a CLOB")
        if re.match(r"TIMESTAMP", definition, re.IGNORECASE) and re.search(
            r"\bDEFAULT\b(?!\s+CURRENT_TIMESTAMP\b)", definition, re.IGNORECASE
        ):
            problems.append(f"{where}: timestamps default to CURRENT_TIMESTAMP")
    for path in SQL_FILES:
        text = _strip_comments(path.read_text())
        for pattern, advice in NOT_ORACLE_SQL.items():
            if re.search(pattern, text, re.IGNORECASE):
                problems.append(f"{path.name}: {advice}")
        for statement in re.findall(r"CREATE\s+VECTOR\s+INDEX[^;]*", text, re.IGNORECASE):
            if not re.search(r"WITH\s+DISTANCE\s+COSINE", statement, re.IGNORECASE):
                problems.append(f"{path.name}: vector indexes must be WITH DISTANCE COSINE")
    assert not problems, "\n".join(problems)


def test_app_sql_names_only_tables_and_columns_init_schema_defines():
    """A column added in code but not in scripts/init-schema.sql breaks fresh databases."""
    schema = _fresh_schema_text()
    problems = []
    for where, _, _, sql in _app_sql():
        table = re.search(r"\b(?:FROM|INTO|UPDATE)\s+(\w+)", sql, re.IGNORECASE)
        if table is None or table[1].upper() == "DUAL":
            continue
        name = table[1].lower()
        if name not in schema:
            problems.append(f"{where}: table {name} is not created by scripts/init-schema.sql")
            continue
        known = _words(schema[name])
        named: set[str] = set()
        insert = re.search(r"INSERT\s+INTO\s+\w+\s*\(([^)]*)\)", sql, re.IGNORECASE)
        if insert:
            named |= {c.strip() for c in insert[1].split(",")}
        update = re.search(r"\bSET\b(.*?)(?:\bWHERE\b|$)", sql, re.IGNORECASE | re.DOTALL)
        if re.match(r"\s*UPDATE\b", sql, re.IGNORECASE) and update:
            named |= set(re.findall(r"(\w+)\s*=", update[1]))
        named |= set(re.findall(r"(?<![\w:.])(\w+)\s*(?:=|<>|!=|<=|>=|<|>)\s*:\w+", sql))
        named |= set(re.findall(r"VECTOR_DISTANCE\s*\(\s*(\w+)\s*,", sql, re.IGNORECASE))
        select = re.match(r"\s*SELECT\b(.*?)\bFROM\b", sql, re.IGNORECASE | re.DOTALL)
        if select:
            named |= {
                item.strip()
                for item in select[1].split(",")
                if re.fullmatch(r"\s*\w+\s*", item) and item.strip().upper() != "DISTINCT"
            }
        missing = sorted(c for c in named if c.lower() not in known)
        if missing:
            problems.append(f"{where}: {name} has no column {missing} in scripts/init-schema.sql")
    assert not problems, "\n".join(problems)


# --- deployment config -------------------------------------------------------------------


def test_compose_and_env_example_ship_no_credential_and_bind_loopback():
    compose = (ROOT / "docker-compose.yml").read_text().splitlines()
    password_lines = [line for line in compose if "ORACLE_PWD=" in line]
    assert password_lines, "docker-compose.yml no longer passes ORACLE_PWD to a service"
    for line in password_lines:
        assert "${ORACLE_PWD:?" in line, f"ORACLE_PWD must be required, not defaulted: {line!r}"

    entries, in_ports, indent = [], False, 0
    for line in compose:
        stripped = line.strip()
        if stripped == "ports:":
            in_ports, indent = True, len(line) - len(line.lstrip())
        elif in_ports and stripped.startswith("- "):
            entries.append(stripped[2:].strip("\"'"))
        elif in_ports and stripped and len(line) - len(line.lstrip()) <= indent:
            in_ports = False
    assert entries, "no published ports found in docker-compose.yml"
    for entry in entries:
        assert re.match(r"(\$\{\w+_BIND:-127\.0\.0\.1\}|127\.0\.0\.1|\[::1\]):", entry), (
            f"published port {entry!r} must default to a loopback bind address"
        )

    env = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        key, equals, value = line.partition("=")
        if equals and not key.startswith("#"):
            env[key.strip()] = value.strip()
    assert env["ORACLE_PWD"] == "", ".env.example must not carry a working password"
    for name in ("APP_BIND", "DEV_BIND", "ORACLE_BIND"):
        assert env[name] == "127.0.0.1"


# --- the root agent file -------------------------------------------------------------------


@pytest.mark.skipif(not (ROOT / "CLAUDE.md").exists(), reason="no root agent file")
def test_root_agent_file_names_only_paths_that_exist():
    text = (ROOT / "CLAUDE.md").read_text()
    stale = []
    for token in re.findall(r"`([^`\s]+)`", text):
        looks_like_path = "/" in token and not token.startswith(("/", "http", "-"))
        if looks_like_path and not re.search(r"[*<>]|NNN", token):
            if not (ROOT / token.split("::")[0].rstrip("/")).exists():
                stale.append(token)
    assert not stale, f"CLAUDE.md mentions paths that do not exist: {stale}"
