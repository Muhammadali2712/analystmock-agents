from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from analystmock.bot import answer_report
from analystmock.models import SHORT_QUESTION_COUNT, SKILL_QUESTION_COUNT, QuestionCount
from analystmock.roles import ROLES, RoleId
from analystmock.service import TrainingService, UserNotice
from analystmock.training_summary import latest_training_summary
from analystmock.vacancies import HeadHunter


class TrainingAction(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    action: Literal["select_role", "start", "start_vacancy", "answer", "next", "cancel", "review"]
    role: RoleId | None = None
    topic: str = Field(default="", max_length=64)
    question_count: QuestionCount = SHORT_QUESTION_COUNT
    text: str = Field(default="", max_length=4000)
    vacancy_id: str = Field(default="", max_length=20)
    session_id: int | None = Field(default=None, ge=1)
    position: int | None = Field(default=None, ge=0, le=SKILL_QUESTION_COUNT - 1)
    answer_id: int | None = Field(default=None, ge=1)


class TrainingConflict(UserNotice):
    pass


def training_state(service: TrainingService, user_id: int, role: RoleId) -> dict:
    store = service.store
    session = store.active(user_id)
    active = None
    if session is not None:
        active = {
            "id": session.id,
            "label": session.label,
            "position": session.position,
            "total": len(session.quiz.questions),
            "awaiting_next": session.awaiting_next,
            "topic": session.question.topic,
            "prompt": session.question.prompt,
        }

    answer = store.latest_answer(user_id)
    report = None
    if answer is not None:
        review = store.answer_review(user_id, answer.id)
        report = {
            "id": answer.id,
            "topic": answer.question.topic,
            "question": answer.question.prompt,
            "answer": answer.text,
            "body": answer_report(answer, review),
            "can_review": answer.feedback.mode != "self_check" and review is None,
        }

    modes = [*ROLES[role].topics, "Смешанная тренировка", "По вакансии"]
    if service.available_topics is not None:
        modes = [mode for mode in modes if mode in service.available_topics]
    return {"active": active, "report": report, "modes": modes, "summary": latest_training_summary(store, user_id)}


async def apply_training_action(
    service: TrainingService, headhunter: HeadHunter | None, user_id: int, command: TrainingAction,
) -> None:
    store = service.store

    if command.action == "select_role":
        if command.role is None:
            raise UserNotice("Выбери направление.")
        service.select_role(user_id, command.role)
        return

    if command.action in {"start", "start_vacancy"}:
        if store.active(user_id) is not None:
            raise TrainingConflict("У тебя уже есть активная тренировка.")
        role = store.selected_role(user_id)
        if command.role is not None and command.role != role:
            raise TrainingConflict("Направление изменилось. Проверь обновлённый экран.")
        if command.action == "start_vacancy":
            if headhunter is None:
                raise UserNotice("Подбор вакансий hh.ru пока недоступен.")
            vacancy = await headhunter.vacancy(command.vacancy_id, role=role)
            if vacancy is None:
                raise UserNotice("Вакансия закрыта или недоступна. Обнови подборку.")
            await service.start(user_id, "По вакансии", vacancy.training_text, question_count=command.question_count)
        else:
            await service.start(user_id, command.topic, command.text.strip(), question_count=command.question_count)
        return

    if command.action == "review":
        answer = store.latest_answer(user_id)
        if answer is None or answer.id != command.answer_id:
            raise TrainingConflict("Последний разбор изменился. Проверь обновлённый экран.")
        await service.review_latest(user_id)
        return

    session = store.active(user_id)
    if session is None or (session.id, session.position) != (command.session_id, command.position):
        raise TrainingConflict("Тренировка изменилась. Проверь обновлённый экран.")

    match command.action:
        case "answer":
            if session.awaiting_next:
                raise TrainingConflict("Ответ на этот вопрос уже сохранён.")
            await service.answer(user_id, None, command.text)
        case "next":
            if not session.awaiting_next:
                raise TrainingConflict("Сначала отправь ответ на текущий вопрос.")
            store.next_question(user_id)
        case "cancel":
            store.cancel(user_id)
