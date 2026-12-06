import logging
from asyncio import Lock
from weakref import WeakValueDictionary

from analystmock.agents import Evaluator, Interviewer, Reviewer
from analystmock.ai import AIUnavailable
from analystmock.db import Answer, Store
from analystmock.models import (
    SHORT_QUESTION_COUNT,
    SKILL_QUESTION_COUNT,
    Feedback,
    QuestionCount,
    ReviewOutcome,
    ReviewTrigger,
)
from analystmock.roles import DEFAULT_ROLE, ROLES, RoleId
from analystmock.sql_verification import SQLVerification, verify_sql

logger = logging.getLogger(__name__)


class UserNotice(Exception):
    pass


class TrainingService:
    def __init__(self, store: Store, trainer, daily_limit: int = 40, question_banks=None,
                 self_check_topics: frozenset[str] = frozenset(),
                 available_topics: frozenset[str] | None = None):
        self.store = store
        self.trainer = trainer
        self.daily_limit = daily_limit
        self.question_banks = question_banks or {}
        self.interviewer = Interviewer(trainer, self.question_banks)
        self.evaluator = Evaluator(trainer)
        self.reviewer = Reviewer(trainer)
        self.self_check_topics = self_check_topics
        self.available_topics = available_topics
        self._user_locks: WeakValueDictionary[int, Lock] = WeakValueDictionary()

    def user_lock(self, user_id: int) -> Lock:
        return self._user_locks.setdefault(user_id, Lock())

    @property
    def available_roles(self) -> tuple[RoleId, ...]:
        return tuple(ROLES) if self.available_topics is None else (DEFAULT_ROLE,)

    def select_role(self, user_id: int, role: RoleId) -> None:
        if role not in self.available_roles:
            raise UserNotice("Это направление сейчас недоступно.")
        if role == self.store.selected_role(user_id):
            return
        if self.store.active(user_id):
            raise UserNotice("Заверши текущую тренировку, чтобы сменить направление.")
        self.store.set_role(user_id, role)

    def _reserve(self, user_id: int) -> None:
        if self.trainer is None:
            raise UserNotice("AI пока не подключён. Проверь настройки AI_PROVIDER и перезапусти бота.")
        if not self.store.reserve_request(user_id, self.daily_limit):
            raise UserNotice("На сегодня лимит AI-запросов исчерпан. Он обновится в 03:00 по Москве.")

    async def start(
        self, user_id: int, topic: str, vacancy: str = "", *, question_count: QuestionCount = SHORT_QUESTION_COUNT,
    ):
        if self.store.active(user_id):
            raise UserNotice("У тебя уже есть тренировка. Продолжи её или заверши командой /cancel.")
        role = self.store.selected_role(user_id)
        role_topics = ROLES[role].topics
        if topic not in (*role_topics, "Смешанная тренировка", "По вакансии"):
            raise UserNotice("Выбери тему для своего направления.")
        if question_count == SKILL_QUESTION_COUNT and topic not in role_topics:
            raise UserNotice("Для полной тренировки выбери конкретный навык.")
        if self.available_topics is not None and topic not in self.available_topics:
            raise UserNotice("Сейчас доступна тренировка по SQL с самопроверкой. Выбери SQL в меню.")
        if topic == "По вакансии":
            text = vacancy.strip()
            if len(text) < 60 or len(text) > 4000 or (text.startswith(("http://", "https://")) and " " not in text):
                raise UserNotice("Пришли текст требований и обязанностей из вакансии, от 60 до 4000 символов.")
        focus_topics = ()
        if topic in {"Смешанная тренировка", "По вакансии"}:
            topics = self.store.statistics(user_id)["topics"]
            focus_topics = tuple(row["topic"] for row in topics if row["average"] < 8)
        quiz = await self.interviewer.prepare(
            topic, vacancy, self.store.recent_questions(user_id), focus_topics, role=role,
            question_count=question_count, reserve_generation=lambda: self._reserve(user_id),
        )
        if any(question.topic not in role_topics for question in quiz.questions) or (
            topic in role_topics and any(question.topic != topic for question in quiz.questions)
        ):
            raise AIUnavailable("AI выбрал другую тему. Попробуй запустить тренировку ещё раз.")
        return self.store.create(user_id, topic, quiz, role=role)

    async def answer(self, user_id: int, message_id: int | None, text: str):
        if message_id is not None and self.store.processed(user_id, message_id):
            raise UserNotice("Этот ответ уже сохранён. Нажми /start, чтобы продолжить.")
        session = self.store.active(user_id)
        if session is None:
            raise UserNotice("Сначала выбери тренировку в меню.")
        if session.awaiting_next:
            raise UserNotice("Ответ уже разобран. Нажми «Следующий вопрос».")
        if not 1 <= len(text.strip()) <= 4000:
            raise UserNotice("Пришли ответ текстом, от 1 до 4000 символов.")
        check = None
        if session.label in self.self_check_topics:
            question = session.question
            feedback = Feedback(
                correctness=0,
                completeness=0,
                clarity=0,
                strengths=[],
                errors=[],
                improvement="\n".join("• " + criterion for criterion in question.criteria),
                sample_answer=question.reference_answer,
                uncertain=True,
                uncertainty_reason="Сверь ответ с критериями и примером самостоятельно.",
                mode="self_check",
            )
        else:
            self._reserve(user_id)
            feedback, check = await self.evaluator.assess(session.question, text.strip(), role=session.role)
        self.store.save_answer(session, message_id, text.strip(), feedback)
        if (
            feedback.mode != "self_check" and self.reviewer.available
            and self.evaluator.needs_review(feedback, check)
        ):
            answer = self.store.latest_answer(user_id)
            try:
                outcome = await self._request_review(user_id, answer, check, "automatic")
            except (AIUnavailable, UserNotice) as exc:
                logger.info("Automatic review unavailable: %s", type(exc).__name__)
                feedback = feedback.model_copy(update={
                    "uncertain": True, "uncertainty_reason": "Перепроверку можно повторить.",
                })
            else:
                feedback = outcome.accepted or feedback.model_copy(update={
                    "uncertain": True, "uncertainty_reason": outcome.reason,
                })
        return feedback, self.store.active(user_id)

    async def _request_review(
        self, user_id: int, answer: Answer, check: SQLVerification | None, trigger: ReviewTrigger,
    ) -> ReviewOutcome:
        existing = self.store.answer_review(user_id, answer.id)
        if existing is not None:
            return existing
        self.store.flag_answer(user_id, answer.id)
        if not self.reviewer.available:
            raise UserNotice("Оценка отмечена как спорная. Ревьюер сейчас недоступен.")
        self._reserve(user_id)
        outcome = await self.reviewer.reassess(
            answer.question, answer.text, answer.feedback, check, trigger, role=answer.role,
        )
        return self.store.save_review(user_id, answer.id, outcome)

    async def review_latest(self, user_id: int) -> ReviewOutcome:
        answer = self.store.latest_answer(user_id)
        if answer is None:
            raise UserNotice("Пока нет ответа для перепроверки.")
        if answer.feedback.mode == "self_check":
            raise UserNotice("Этот ответ сохранён в режиме самопроверки.")
        check = verify_sql(answer.question, answer.text) if answer.question.topic == "SQL" else None
        try:
            return await self._request_review(user_id, answer, check, "user")
        except AIUnavailable as exc:
            raise UserNotice(f"Оценка отмечена как спорная. {exc} Можно повторить перепроверку.") from None
