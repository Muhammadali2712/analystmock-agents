import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from analystmock.models import Feedback, Question, Quiz, ReviewOutcome
from analystmock.roles import DEFAULT_ROLE, RoleId


@dataclass
class Session:
    id: int
    user_id: int
    label: str
    quiz: Quiz
    position: int
    awaiting_next: bool
    status: str
    role: RoleId = DEFAULT_ROLE

    @property
    def question(self):
        return self.quiz.questions[self.position]


@dataclass(frozen=True)
class Answer:
    id: int
    question: Question
    text: str
    feedback: Feedback
    flagged: bool
    role: RoleId = DEFAULT_ROLE
    position: int = 0


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.executescript(f"""
            CREATE TABLE IF NOT EXISTS dialogs (
                user_id INTEGER PRIMARY KEY,
                awaiting_vacancy INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                quiz TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                awaiting_next INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                role TEXT NOT NULL DEFAULT '{DEFAULT_ROLE}'
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_session
                ON sessions(user_id) WHERE status = 'active';
            CREATE TABLE IF NOT EXISTS answers (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                topic TEXT NOT NULL,
                answer TEXT NOT NULL,
                feedback TEXT NOT NULL,
                score INTEGER NOT NULL,
                uncertain INTEGER NOT NULL,
                flagged INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(session_id, position),
                UNIQUE(user_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS answer_reviews (
                answer_id INTEGER PRIMARY KEY REFERENCES answers(id) ON DELETE CASCADE,
                outcome TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS requests (
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                count INTEGER NOT NULL,
                PRIMARY KEY(user_id, day)
            );
            CREATE TABLE IF NOT EXISTS user_roles (
                user_id INTEGER PRIMARY KEY,
                role TEXT NOT NULL
            );
        """)
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            columns = self.connection.execute("PRAGMA table_info(sessions)").fetchall()
            if not any(column["name"] == "role" for column in columns):
                self.connection.execute(
                    f"ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT '{DEFAULT_ROLE}'"
                )
            self.connection.execute(
                "CREATE INDEX IF NOT EXISTS sessions_by_role ON sessions(user_id, role, id)"
            )

    def close(self) -> None:
        self.connection.close()

    def reserve_request(self, user_id: int, limit: int) -> bool:
        day = datetime.now(timezone.utc).date().isoformat()
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO requests(user_id, day, count) VALUES (?, ?, 1)
                   ON CONFLICT(user_id, day) DO UPDATE SET count = count + 1
                   WHERE count < ?""",
                (user_id, day, limit),
            )
        return cursor.rowcount == 1

    def waiting_for_vacancy(self, user_id: int) -> bool:
        row = self.connection.execute(
            "SELECT awaiting_vacancy FROM dialogs WHERE user_id = ?", (user_id,)
        ).fetchone()
        return bool(row and row[0])

    def set_vacancy_mode(self, user_id: int, value: bool) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT INTO dialogs(user_id, awaiting_vacancy) VALUES (?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET awaiting_vacancy = excluded.awaiting_vacancy""",
                (user_id, int(value)),
            )

    def selected_role(self, user_id: int) -> RoleId:
        row = self.connection.execute("SELECT role FROM user_roles WHERE user_id = ?", (user_id,)).fetchone()
        return row["role"] if row else DEFAULT_ROLE

    def set_role(self, user_id: int, role: RoleId) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT INTO user_roles(user_id, role) VALUES (?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET role = excluded.role""",
                (user_id, role),
            )
            self.connection.execute("DELETE FROM dialogs WHERE user_id = ?", (user_id,))

    def _session(self, row) -> Session | None:
        if row is None:
            return None
        return Session(
            id=row["id"], user_id=row["user_id"], label=row["label"],
            quiz=Quiz.model_validate_json(row["quiz"]), position=row["position"],
            awaiting_next=bool(row["awaiting_next"]), status=row["status"], role=row["role"],
        )

    def active(self, user_id: int) -> Session | None:
        return self._session(self.connection.execute(
            "SELECT * FROM sessions WHERE user_id = ? AND status = 'active'", (user_id,)
        ).fetchone())

    def create(self, user_id: int, label: str, quiz: Quiz, *, role: RoleId | None = None) -> Session:
        role = role if role is not None else self.selected_role(user_id)
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO sessions(user_id, label, quiz, role) VALUES (?, ?, ?, ?)",
                (user_id, label, quiz.model_dump_json(), role),
            )
            self.connection.execute("DELETE FROM dialogs WHERE user_id = ?", (user_id,))
        return Session(cursor.lastrowid, user_id, label, quiz, 0, False, "active", role)

    def cancel(self, user_id: int) -> None:
        with self.connection:
            self.connection.execute(
                "UPDATE sessions SET status = 'cancelled' WHERE user_id = ? AND status = 'active'",
                (user_id,),
            )
            self.connection.execute("DELETE FROM dialogs WHERE user_id = ?", (user_id,))

    def processed(self, user_id: int, message_id: int) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM answers WHERE user_id = ? AND message_id = ?", (user_id, message_id)
        ).fetchone() is not None

    def save_answer(self, session: Session, message_id: int | None, answer: str, feedback: Feedback) -> None:
        finished = session.position == len(session.quiz.questions) - 1
        with self.connection:
            # Веб-ответы получают отрицательный ID при записи, а Telegram передаёт свой ID сообщения.
            self.connection.execute(
                """INSERT INTO answers
                   (session_id, user_id, position, message_id, topic, answer, feedback, score, uncertain)
                   VALUES (?, ?, ?, COALESCE(?, (
                       SELECT COALESCE(MIN(message_id), 0) - 1
                       FROM answers WHERE user_id = ? AND message_id < 0
                   )), ?, ?, ?, ?, ?)""",
                (session.id, session.user_id, session.position, message_id, session.user_id, session.question.topic,
                 answer, feedback.model_dump_json(), feedback.score, int(feedback.uncertain)),
            )
            self.connection.execute(
                "UPDATE sessions SET awaiting_next = 1, status = ? WHERE id = ? AND user_id = ?",
                ("completed" if finished else "active", session.id, session.user_id),
            )

    def next_question(self, user_id: int) -> Session | None:
        with self.connection:
            self.connection.execute(
                """UPDATE sessions SET position = position + 1, awaiting_next = 0
                   WHERE user_id = ? AND status = 'active' AND awaiting_next = 1""",
                (user_id,),
            )
        return self.active(user_id)

    def latest_feedback(self, user_id: int) -> Feedback | None:
        answer = self.latest_answer(user_id)
        return answer.feedback if answer else None

    @staticmethod
    def _answer(row: sqlite3.Row, quiz: Quiz, role: RoleId) -> Answer:
        return Answer(
            id=row["id"], question=quiz.questions[row["position"]], text=row["answer"],
            feedback=Feedback.model_validate_json(row["feedback"]), flagged=bool(row["flagged"]),
            role=role, position=row["position"],
        )

    def latest_answer(self, user_id: int) -> Answer | None:
        row = self.connection.execute(
            """SELECT a.id, a.position, a.answer, a.feedback, a.flagged, s.quiz, s.role
               FROM answers a JOIN sessions s ON a.session_id = s.id
               WHERE a.user_id = ? AND s.role = ? ORDER BY a.id DESC LIMIT 1""",
            (user_id, self.selected_role(user_id)),
        ).fetchone()
        if row is None:
            return None
        return self._answer(row, Quiz.model_validate_json(row["quiz"]), row["role"])

    def latest_completed(self, user_id: int) -> tuple[Session, list[Answer]] | None:
        row = self.connection.execute(
            """SELECT * FROM sessions WHERE user_id = ? AND role = ? AND status = 'completed'
               ORDER BY id DESC LIMIT 1""",
            (user_id, self.selected_role(user_id)),
        ).fetchone()
        session = self._session(row)
        if session is None:
            return None
        rows = self.connection.execute(
            """SELECT id, position, answer, feedback, flagged FROM answers
               WHERE session_id = ? AND user_id = ? ORDER BY position""",
            (session.id, user_id),
        ).fetchall()
        return session, [self._answer(answer, session.quiz, session.role) for answer in rows]

    def flag_answer(self, user_id: int, answer_id: int) -> None:
        with self.connection:
            self.connection.execute(
                """UPDATE answers SET flagged = 1 WHERE id = ? AND user_id = ?
                   AND NOT EXISTS (SELECT 1 FROM answer_reviews WHERE answer_id = answers.id)""",
                (answer_id, user_id),
            )

    def flag_latest(self, user_id: int) -> bool:
        with self.connection:
            cursor = self.connection.execute(
                """UPDATE answers SET flagged = 1 WHERE id =
                   (SELECT a.id FROM answers a JOIN sessions s ON a.session_id = s.id
                    WHERE a.user_id = ? AND s.role = ? ORDER BY a.id DESC LIMIT 1)""",
                (user_id, self.selected_role(user_id)),
            )
        return cursor.rowcount == 1

    def answer_review(self, user_id: int, answer_id: int) -> ReviewOutcome | None:
        row = self.connection.execute(
            """SELECT r.outcome FROM answer_reviews r JOIN answers a ON a.id = r.answer_id
               WHERE a.user_id = ? AND a.id = ?""", (user_id, answer_id),
        ).fetchone()
        return ReviewOutcome.model_validate_json(row[0]) if row else None

    def save_review(self, user_id: int, answer_id: int, outcome: ReviewOutcome) -> ReviewOutcome:
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO answer_reviews(answer_id, outcome)
                   SELECT id, ? FROM answers WHERE id = ? AND user_id = ?
                   ON CONFLICT(answer_id) DO NOTHING""",
                (outcome.model_dump_json(), answer_id, user_id),
            )
            if cursor.rowcount == 0:
                saved = self.answer_review(user_id, answer_id)
                if saved is None:
                    raise LookupError("Ответ для перепроверки не найден.")
                return saved
            if outcome.accepted is not None:
                feedback = outcome.accepted
                self.connection.execute(
                    """UPDATE answers SET feedback = ?, score = ?, uncertain = ?, flagged = 0
                       WHERE id = ? AND user_id = ?""",
                    (feedback.model_dump_json(), feedback.score, int(feedback.uncertain), answer_id, user_id),
                )
        return outcome

    def recent_questions(self, user_id: int) -> list[str]:
        rows = self.connection.execute(
            "SELECT quiz FROM sessions WHERE user_id = ? AND role = ? ORDER BY id DESC LIMIT 3",
            (user_id, self.selected_role(user_id)),
        ).fetchall()
        return [question.prompt for row in rows for question in Quiz.model_validate_json(row[0]).questions]

    def history(self, user_id: int) -> list[dict]:
        rows = self.connection.execute(
            """SELECT s.id, s.label, s.status, s.created_at, COUNT(a.id) AS answered,
                      json_array_length(s.quiz, '$.questions') AS total,
                      AVG(CASE WHEN a.uncertain = 0 AND a.flagged = 0 THEN a.score END) AS average
               FROM sessions s LEFT JOIN answers a ON a.session_id = s.id
               WHERE s.user_id = ? AND s.role = ? GROUP BY s.id ORDER BY s.id DESC LIMIT 5""",
            (user_id, self.selected_role(user_id)),
        ).fetchall()
        return [dict(row) for row in rows]

    def statistics(self, user_id: int) -> dict:
        scope = (user_id, self.selected_role(user_id))
        counts = self.connection.execute(
            """SELECT COUNT(*) AS answers, COALESCE(SUM(a.uncertain), 0) AS uncertain,
                      COALESCE(SUM(a.flagged), 0) AS flagged
               FROM answers a JOIN sessions s ON a.session_id = s.id
               WHERE a.user_id = ? AND s.role = ?""", scope,
        ).fetchone()
        completed = self.connection.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = ? AND role = ? AND status = 'completed'", scope,
        ).fetchone()[0]
        topics = self.connection.execute(
            """SELECT a.topic, COUNT(*) AS count, AVG(a.score) AS average
               FROM answers a JOIN sessions s ON a.session_id = s.id
               WHERE a.user_id = ? AND s.role = ? AND a.uncertain = 0 AND a.flagged = 0
               GROUP BY a.topic ORDER BY average ASC""", scope,
        ).fetchall()
        scores = self.connection.execute(
            """SELECT a.score FROM answers a JOIN sessions s ON a.session_id = s.id
               WHERE a.user_id = ? AND s.role = ? AND a.uncertain = 0 AND a.flagged = 0
               ORDER BY a.id DESC LIMIT 10""", scope,
        ).fetchall()
        return {**dict(counts), "completed": completed,
                "topics": [dict(row) for row in topics], "scores": [row[0] for row in scores]}
