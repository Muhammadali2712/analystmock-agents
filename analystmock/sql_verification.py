import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from time import monotonic

from sqlglot import ErrorLevel, exp, parse
from sqlglot.errors import SqlglotError

from analystmock.models import Question
from analystmock.sql_bank import SQL_QUESTIONS

QUERY_QUESTIONS = {question.prompt: question for question in SQL_QUESTIONS[1:]}
EXPLANATION_QUESTION = SQL_QUESTIONS[3].prompt
CODE_BLOCK = re.compile(r"```(?:sql|postgresql)?[^\S\n]*\n(.*?)```", re.DOTALL | re.IGNORECASE)
SELECT_START = re.compile(r"(?:SELECT|WITH)\b", re.IGNORECASE)

FIXTURES = (
    (
        (11, 12, 13, 14, 15, 16),
        (
            (98, 11, "2026-08-31 23:59:59", 600, "paid"),
            (81, 11, "2026-09-01 00:00:00", 500, "paid"),
            (82, 11, "2026-09-01 00:00:00", 0, "paid"),
            (83, 12, "2026-09-30 23:59:59", 1000, "paid"),
            (84, 12, "2026-10-01 00:00:00", 160, "new"),
            (85, 13, "2026-09-15 12:00:00", 1100, "new"),
            (86, 15, "2026-10-01 00:00:00", 1001, "paid"),
            (87, 16, "2026-09-16 14:00:00", 450, "paid"),
            (88, 16, "2026-09-17 15:00:00", 550, "paid"),
        ),
    ),
    (
        (31, 40, 42, 50, 51),
        (
            (3, 31, "2026-09-29 09:00:00", 600, "paid"),
            (7, 31, "2026-09-29 09:00:00", 401, "paid"),
            (12, 31, "2026-09-01 09:00:00", 65, "new"),
            (17, 40, "2026-08-29 09:00:00", 51, "paid"),
            (29, 42, "2026-09-30 01:00:00", 1000, "paid"),
            (23, 42, "2026-09-30 21:00:00", 600, "new"),
            (28, 50, "2026-10-01 00:00:00", 999, "paid"),
        ),
    ),
)

FUNCTIONS = frozenset({
    "abs", "avg", "coalesce", "count", "date", "datetime", "dense_rank", "ifnull",
    "lag", "lead", "lower", "max", "min", "nullif", "rank", "row_number", "strftime",
    "substr", "substring", "sum", "total", "trim", "upper",
})


@dataclass(frozen=True)
class SQLVerification:
    matches: bool
    fixture_count: int
    query_is_full_answer: bool


def authorize_sql(operation, first, second, database, _source):
    if operation == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if operation == sqlite3.SQLITE_READ and database in (None, "main") and first in {"users", "orders"}:
        return sqlite3.SQLITE_OK
    if operation == sqlite3.SQLITE_FUNCTION and second in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def sqlite_query(text: str) -> str | None:
    statements = parse(text, read="postgres")
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
        return None
    return statements[0].sql(dialect="sqlite", unsupported_level=ErrorLevel.RAISE, comments=False)


def compare_on_fixture(candidate: str, reference: str, users: tuple, orders: tuple) -> bool:
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY);
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL, amount NUMERIC NOT NULL, status TEXT NOT NULL
            );
        """)
        connection.executemany("INSERT INTO users VALUES (?)", ((user,) for user in users))
        connection.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)
        connection.execute("PRAGMA query_only = ON")
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65_536)
        connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 16_384)
        connection.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 60)
        connection.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
        connection.setlimit(sqlite3.SQLITE_LIMIT_VDBE_OP, 50_000)
        connection.set_authorizer(authorize_sql)
        deadline = monotonic() + 0.15
        connection.set_progress_handler(lambda: int(monotonic() > deadline), 500)
        expected = connection.execute(reference).fetchall()
        actual = connection.execute(candidate).fetchmany(len(expected) + 1)
    return Counter(actual) == Counter(expected)


def verify_sql(question: Question, answer: str) -> SQLVerification | None:
    bank_question = QUERY_QUESTIONS.get(question.prompt)
    if bank_question is None:
        return None
    blocks = CODE_BLOCK.findall(answer)
    candidate = (blocks[0] if len(blocks) == 1 else answer).strip()
    if len(candidate) > 4000 or not SELECT_START.match(candidate):
        return None
    try:
        query = sqlite_query(candidate)
        if query is None:
            return None
        reference = "SELECT " + bank_question.reference_answer.split("SELECT ", 1)[1].split(";", 1)[0]
        results = [compare_on_fixture(query, reference, users, orders) for users, orders in FIXTURES]
    except (SqlglotError, sqlite3.Error, MemoryError, RecursionError):
        return None
    return SQLVerification(all(results), len(results), question.prompt != EXPLANATION_QUESTION)
