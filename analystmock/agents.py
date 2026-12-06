from collections.abc import Callable

from analystmock.ai import AIUnavailable
from analystmock.models import SHORT_QUESTION_COUNT, Feedback, Question, QuestionCount, Quiz, ReviewOutcome, ReviewTrigger
from analystmock.roles import DEFAULT_ROLE, RoleId
from analystmock.sql_verification import SQLVerification, verify_sql


class Interviewer:
    def __init__(self, trainer, question_banks):
        self.trainer = trainer
        self.question_banks = question_banks

    async def prepare(
        self, topic: str, vacancy: str, recent: list[str], focus_topics: tuple[str, ...], *,
        role: RoleId, question_count: QuestionCount, reserve_generation: Callable[[], None],
    ) -> Quiz:
        if topic in self.question_banks:
            quiz = self.question_banks[topic](recent, question_count=question_count)
        else:
            questions = []
            seen = [prompt[:400] for prompt in recent[:SHORT_QUESTION_COUNT]]
            for _ in range(question_count // SHORT_QUESTION_COUNT):
                reserve_generation()
                batch = await self.trainer.generate(topic, vacancy, seen, focus_topics=focus_topics, role=role)
                if len(batch.questions) != SHORT_QUESTION_COUNT:
                    raise AIUnavailable("Получено неверное число вопросов. Попробуй запустить тренировку ещё раз.")
                questions.extend(batch.questions)
                seen = [*seen, *(question.prompt[:400] for question in batch.questions)]
            quiz = Quiz(questions=questions)
        if len(quiz.questions) != question_count:
            raise AIUnavailable("Получено неверное число вопросов. Попробуй запустить тренировку ещё раз.")
        prompts = {question.prompt.strip().casefold() for question in quiz.questions}
        if len(prompts) != len(quiz.questions):
            raise AIUnavailable("AI повторил вопросы. Попробуй запустить тренировку ещё раз.")
        return quiz


class Evaluator:
    def __init__(self, trainer):
        self.trainer = trainer

    async def assess(
        self, question: Question, answer: str, *, role: RoleId = DEFAULT_ROLE,
    ) -> tuple[Feedback, SQLVerification | None]:
        feedback = await self.trainer.grade(question, answer, role=role)
        check = verify_sql(question, answer) if question.topic == "SQL" else None
        return feedback, check

    @staticmethod
    def needs_review(feedback: Feedback, check: SQLVerification | None) -> bool:
        if feedback.uncertain:
            return True
        if check is None:
            return False
        if check.matches:
            return feedback.correctness < 5 or (check.query_is_full_answer and feedback.score < 10)
        return feedback.correctness > 2


class Reviewer:
    def __init__(self, trainer):
        self.trainer = trainer

    @property
    def available(self) -> bool:
        return callable(getattr(self.trainer, "review", None))

    async def reassess(
        self, question: Question, answer: str, original: Feedback,
        check: SQLVerification | None, trigger: ReviewTrigger, *, role: RoleId = DEFAULT_ROLE,
    ) -> ReviewOutcome:
        independent = await self.trainer.review(question, answer, role=role)
        accepted = None
        if check is not None and check.matches and check.query_is_full_answer:
            reason = f"Запрос дал тот же результат, что и эталон, на {check.fixture_count} тестовых наборах."
            accepted = Feedback(
                correctness=5, completeness=3, clarity=2,
                strengths=[reason], errors=[],
                improvement="Попробуй решить эту задачу другим способом.",
                sample_answer=question.reference_answer, uncertain=False, uncertainty_reason="",
            )
        elif (
            check is not None
            and ((not check.matches and independent.correctness > 2)
                 or (check.matches and independent.correctness < 5))
        ):
            reason = "Заключение ревьюера расходится с результатом SQL-проверки."
        elif independent.uncertain:
            reason = independent.uncertainty_reason or "Ревьюеру не удалось уверенно проверить ответ."
        elif (
            independent.correctness, independent.completeness, independent.clarity
        ) == (original.correctness, original.completeness, original.clarity):
            accepted = Feedback.model_validate(independent.model_dump(exclude={"reason"}))
            reason = independent.reason
        else:
            reason = "Оценки расходятся. " + independent.reason
        return ReviewOutcome(
            original=original, independent=independent, accepted=accepted, reason=reason, trigger=trigger,
        )
