import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup
from aiogram.utils.chat_action import ChatActionSender

from analystmock.ai import AIUnavailable
from analystmock.db import Answer, Store
from analystmock.models import Feedback, ReviewOutcome
from analystmock.roles import DEFAULT_ROLE, ROLES
from analystmock.service import TrainingService, UserNotice
from analystmock.training_summary import latest_training_summary
from analystmock.vacancies import (
    MIN_ANSWERS,
    SEARCH_LOCATIONS,
    HeadHunter,
    Recommendation,
    VacancyUnavailable,
    rank_vacancies,
)

logger = logging.getLogger(__name__)


def keyboard(rows: list[list[str]]) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=text) for text in row] for row in rows],
        resize_keyboard=True,
    )


MAIN = keyboard([
    ["Быстрая тренировка", "По теме"],
    ["По вакансии", "Мой прогресс"],
    ["История", "Последний разбор"],
    ["Подобрать вакансии", "Направление"],
])
SQL_MAIN = keyboard([["SQL", "Мой прогресс"], ["История", "Последний разбор"]])
SQL_NEXT_MENU = keyboard([["Следующий вопрос"], ["Последний разбор"], ["Завершить тренировку"]])
ANSWER_MENU = keyboard([["Мой прогресс", "История"], ["Завершить тренировку"]])
NEXT_MENU = keyboard([["Следующий вопрос"], ["Ошибка в разборе", "Последний разбор"], ["Завершить тренировку"]])
VACANCY_FILTERS = {
    "Вакансии в Москве": SEARCH_LOCATIONS["moscow"],
    "Удалённые вакансии": SEARCH_LOCATIONS["remote"],
    "Вакансии в любом городе": SEARCH_LOCATIONS["all"],
}
VACANCY_MENU = keyboard([list(VACANCY_FILTERS)[:2], ["Вакансии в любом городе"], ["Назад"]])

HELP = (
    "AnalystMock помогает готовиться к собеседованиям.\n\n"
    "Выбери направление кнопкой «Направление» или командой /role. "
    "Выбери тему, смешанную тренировку или пришли текст вакансии. "
    "В чате можно начать тренировку из пяти вопросов. "
    "В Mini App из раздела «Навыки» можно запустить десять вопросов по одной теме. "
    "Отвечай одним текстовым сообщением.\n\n"
    "Оценка: правильность 0-5, полнота 0-3, понятность 0-2. "
    "AI может ошибаться. Если сомневаешься в разборе, нажми «Ошибка в разборе» "
    "или /flag. Ревьюер сверит твой ответ с критериями. Спорные оценки не входят в средние баллы.\n\n"
    "/start - меню или продолжение\n"
    "/next - следующий вопрос\n"
    "/progress - результаты\n"
    "/history - последние тренировки\n"
    "/review - последний разбор\n"
    "/flag - перепроверить последний ответ\n"
    "/vacancies - подобрать вакансии по результатам тренировок\n"
    "/cancel - завершить текущую тренировку\n"
    "/me - твой Telegram ID\n\n"
    "Провайдер AI выбирается в .env. В режиме Ollama ответы обрабатываются локально "
    "на компьютере, где запущен бот. В режиме OpenAI данные отправляются в OpenAI. "
    "Не присылай пароли и конфиденциальные рабочие данные."
)


def split_text(text: str) -> list[str]:
    parts = []
    while len(text) > 1600:
        position = text.rfind("\n", 0, 1600)
        if position < 800:
            position = 1600
        parts.append(text[:position])
        text = text[position:].lstrip("\n")
    if text:
        parts.append(text)
    return parts


async def send(message: Message, text: str, markup=None) -> None:
    parts = split_text(text)
    for index, part in enumerate(parts):
        await message.answer(part, reply_markup=markup if index == len(parts) - 1 else None)


def feedback_text(feedback: Feedback) -> str:
    if feedback.mode == "self_check":
        return (
            "Самопроверка: баллы не начисляются. Сверь свой ответ с критериями.\n\n"
            "Критерии:\n" + feedback.improvement + "\n\n"
            "Пример ответа:\n" + feedback.sample_answer
        )
    if feedback.uncertain:
        heading = "Разбор требует проверки. В статистику оценка не включена."
    else:
        heading = (
            f"Оценка AI: {feedback.score}/10\n"
            f"Правильность: {feedback.correctness}/5 · Полнота: {feedback.completeness}/3 · "
            f"Понятность: {feedback.clarity}/2"
        )
    sections = [heading]
    if feedback.strengths:
        sections.append("Что получилось:\n" + "\n".join(f"• {item}" for item in feedback.strengths))
    if feedback.errors:
        sections.append("Что исправить:\n" + "\n".join(f"• {item}" for item in feedback.errors))
    if feedback.uncertain:
        sections.append("Причина сомнения: " + feedback.uncertainty_reason)
    sections.append("Что повторить:\n" + feedback.improvement)
    sections.append("Пример ответа:\n" + feedback.sample_answer)
    return "\n\n".join(sections)


def review_text(outcome: ReviewOutcome) -> str:
    original = f"Первая оценка: {outcome.original.score}/10"
    independent = f"Оценка ревьюера: {outcome.independent.score}/10"
    lines = ["Перепроверка ответа", original, independent, outcome.reason]
    if outcome.accepted is None:
        lines.append("Оценка пока спорная. В прогрессе она не учитывается.")
    else:
        lines.append(feedback_text(outcome.accepted).replace("Оценка AI:", "Итоговая оценка:", 1))
    return "\n\n".join(lines)


def answer_report(answer: Answer, review: ReviewOutcome | None) -> str:
    if review is not None:
        return review_text(review)
    if answer.flagged:
        return feedback_text(answer.feedback.model_copy(update={
            "uncertain": True, "uncertainty_reason": "Перепроверку можно повторить.",
        }))
    return feedback_text(answer.feedback)


def latest_report(store: Store, user_id: int) -> str:
    answer = store.latest_answer(user_id)
    if answer is None:
        return "Разборов пока нет."
    return answer_report(answer, store.answer_review(user_id, answer.id))


def current_menu(service: TrainingService, user_id: int):
    session = service.store.active(user_id)
    if session:
        if session.awaiting_next and session.label in service.self_check_topics:
            return SQL_NEXT_MENU
        return NEXT_MENU if session.awaiting_next else ANSWER_MENU
    if service.store.waiting_for_vacancy(user_id):
        return keyboard([["Назад"]])
    return SQL_MAIN if service.available_topics == frozenset({"SQL"}) else MAIN


class AccessMiddleware(BaseMiddleware):
    def __init__(self, allowed: frozenset[int], service: TrainingService, *, public_access: bool = False):
        self.allowed = allowed
        self.service = service
        self.public_access = public_access

    async def __call__(self, handler, event: Message | CallbackQuery, data):
        is_callback = isinstance(event, CallbackQuery)
        message = event.message if is_callback else event
        if not isinstance(message, Message) or message.chat.type != ChatType.PRIVATE or event.from_user is None:
            return
        user_id = event.from_user.id
        command = (message.text or "").split(maxsplit=1)
        if not is_callback and command and command[0].split("@")[0] == "/me":
            await event.answer(f"Твой Telegram ID: {user_id}")
            return
        if not self.public_access and user_id not in self.allowed:
            if is_callback:
                await event.answer("Бот доступен участникам закрытого теста.")
                return
            await event.answer(
                "Сейчас бот доступен только участникам закрытого теста.\n"
                f"Твой Telegram ID: {user_id}. Передай его создателю бота для настройки доступа."
            )
            return
        if is_callback:
            if message.chat.id != user_id:
                return
            await event.answer()
        async with self.service.user_lock(user_id):
            try:
                return await handler(event, data)
            except (UserNotice, AIUnavailable, VacancyUnavailable) as exc:
                await send(message, str(exc), current_menu(self.service, user_id))
            except TelegramAPIError as exc:
                logger.warning("Telegram delivery failed: %s", type(exc).__name__)
            except Exception as exc:
                logger.error("Handler failed: %s", type(exc).__name__)
                await message.answer("Не получилось обработать сообщение. Нажми /start, чтобы продолжить.")


async def show_question(message: Message, session) -> None:
    await send(
        message,
        f"Вопрос {session.position + 1}/{len(session.quiz.questions)} · {session.question.topic}\n\n"
        f"{session.question.prompt}\n\nОтправь ответ одним сообщением.",
        ANSWER_MENU,
    )


async def show_progress(message: Message, service: TrainingService, user_id: int) -> None:
    stats = service.store.statistics(user_id)
    role = ROLES[service.store.selected_role(user_id)]
    lines = [
        f"Твой прогресс · {role.label}",
        f"Завершено тренировок: {stats['completed']}",
        f"Разобрано ответов: {stats['answers']}",
        f"Ответов без автоматической оценки: {stats['uncertain']}",
        f"Спорных оценок: {stats['flagged']}",
    ]
    if stats["topics"]:
        lines.append("\nСредний балл по темам:")
        for row in stats["topics"]:
            lines.append(f"{row['topic']}: {row['average']:.1f}/10 ({row['count']} ответов)")
        weakest = stats["topics"][0]
        lines.append(f"\nСамый низкий средний балл пока по теме «{weakest['topic']}». Её можно повторить в меню.")
    if len(stats["scores"]) == 10:
        scores = stats["scores"]
        lines.append(
            f"\nПоследние 5 ответов: {sum(scores[:5]) / 5:.1f}/10. "
            f"Предыдущие 5: {sum(scores[5:]) / 5:.1f}/10."
        )
    if stats["topics"]:
        lines.append("\nЭто оценки AI на разных заданиях, а не объективная оценка готовности к интервью.")
    elif service.self_check_topics:
        lines.append("\nОтветы с самопроверкой сохраняются без баллов.")
    await send(message, "\n".join(lines), current_menu(service, user_id))


def vacancy_text(recommendation: Recommendation) -> str:
    vacancy = recommendation.vacancy
    lines = [vacancy.title, " · ".join(item for item in (vacancy.employer, vacancy.city) if item)]
    for priority, title in (
        ("required", "Обязательные навыки из описания"),
        ("preferred", "Будет плюсом"),
        ("unspecified", "Обязательность не определена"),
    ):
        matches = [match for match in recommendation.matches if match.priority == priority]
        if not matches:
            continue
        lines.extend(("", title))
        for match in matches:
            if match.state == "unmeasured":
                details = f"мало данных, ответов {match.answer_count} из {MIN_ANSWERS}"
            else:
                state = "подтверждено тренировками" if match.state == "confirmed" else "стоит подтянуть"
                details = f"{state}, {match.average:.1f}/10, ответов {match.answer_count}"
            lines.append(f"• {match.name} - {details}")
    if not recommendation.matches:
        lines.append("Сравни требования напрямую по ссылке.")
    return "\n".join(lines)


def create_router(settings, service: TrainingService, headhunter: HeadHunter | None = None) -> Router:
    router = Router()
    access = AccessMiddleware(settings.allowed_user_ids, service, public_access=settings.public_access)
    router.message.outer_middleware(access)
    router.callback_query.outer_middleware(access)

    async def start_vacancy(message: Message, user_id: int, vacancy_id: str, expected_role: str = DEFAULT_ROLE):
        if service.store.active(user_id):
            raise UserNotice("Заверши текущую тренировку перед запуском новой.")
        if headhunter is None:
            raise UserNotice("Для подбора вакансий подключи API hh.ru.")
        role = service.store.selected_role(user_id)
        if expected_role != role:
            raise UserNotice("Направление изменилось. Обнови подборку вакансий.")
        vacancy = await headhunter.vacancy(vacancy_id, role=role)
        if vacancy is None:
            raise UserNotice("Вакансия закрыта или недоступна. Попробуй обновить подборку.")
        await message.answer("Готовлю вопросы по вакансии…")
        async with ChatActionSender(bot=message.bot, chat_id=message.chat.id, action=ChatAction.TYPING):
            session = await service.start(user_id, "По вакансии", vacancy.training_text)
        await show_question(message, session)

    @router.callback_query(F.data.startswith("practice:"))
    async def practice_vacancy(callback: CallbackQuery):
        role, separator, vacancy_id = callback.data.removeprefix("practice:").partition(":")
        if not separator:
            vacancy_id, role = role, DEFAULT_ROLE
        await start_vacancy(callback.message, callback.from_user.id, vacancy_id, role)

    @router.callback_query(F.data.startswith("role:"))
    async def choose_role(callback: CallbackQuery):
        user_id = callback.from_user.id
        role = callback.data.removeprefix("role:")
        service.select_role(user_id, role)
        await send(callback.message, f"Направление · {ROLES[role].label}", current_menu(service, user_id))

    @router.message()
    async def handle(message: Message):
        user_id = message.from_user.id
        text = (message.text or "").strip()
        parts = text.split(maxsplit=1)
        command = parts[0].split("@")[0] if parts else ""
        store = service.store
        role = store.selected_role(user_id)
        config = ROLES[role]

        if command == "/start" and len(parts) == 2:
            payload = parts[1]
            if payload.startswith("job_"):
                await start_vacancy(message, user_id, payload.removeprefix("job_"))
                return
            if payload == "train" and store.active(user_id) is None:
                text, command = "Быстрая тренировка", ""

        if not text:
            await message.answer("Пока принимаю только текст. Пришли ответ одним сообщением.")
            return

        if command == "/start" or text == "Назад":
            session = store.active(user_id)
            if session and session.awaiting_next:
                await send(message, latest_report(store, user_id), current_menu(service, user_id))
            elif session:
                await show_question(message, session)
            else:
                store.set_vacancy_mode(user_id, False)
                intro = (
                    "Привет! Я AnalystMock. Задам 5 вопросов по SQL, а после каждого ответа "
                    "покажу критерии и пример решения. Выбери SQL, чтобы начать. Правила: /help."
                    if service.available_topics == frozenset({"SQL"})
                    else "Привет! Я AnalystMock. Помогу потренироваться перед собеседованием "
                         f"по направлению «{config.label}». Задам 5 вопросов и разберу твои ответы.\n\n"
                         "Выбери, с чего начнём. Правила и информация об обработке ответов: /help."
                )
                await send(message, intro, current_menu(service, user_id))
            return

        if command == "/help":
            if service.available_topics == frozenset({"SQL"}):
                help_text = (
                    "Сейчас доступны пять SQL-вопросов за тренировку. Ответь одним сообщением, "
                    "затем сравни ответ с критериями и примером. Автоматических баллов нет.\n\n"
                    "/start - меню, /next - следующий вопрос, /progress - прогресс, "
                    "/history - история, /review - последний разбор, "
                    "/cancel - остановить тренировку, /me - твой Telegram ID."
                )
            else:
                help_text = HELP
            await send(message, help_text, current_menu(service, user_id))
            return

        if command == "/cancel" or text == "Завершить тренировку":
            store.cancel(user_id)
            await send(message, "Тренировка остановлена. Ответы сохранены.", current_menu(service, user_id))
            return

        if command == "/role" or text == "Направление":
            if store.active(user_id):
                raise UserNotice("Заверши текущую тренировку, чтобы сменить направление.")
            if len(service.available_roles) == 1:
                await send(message, f"Направление · {config.label}", current_menu(service, user_id))
                return
            actions = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=ROLES[option].label, callback_data=f"role:{option}"),
            ] for option in service.available_roles])
            await send(message, f"Сейчас выбрано «{config.label}». Выбери направление.", actions)
            return

        if command == "/progress" or text == "Мой прогресс":
            await show_progress(message, service, user_id)
            return

        if command == "/vacancies" or text == "Подобрать вакансии" or text in VACANCY_FILTERS:
            if store.active(user_id):
                raise UserNotice("Заверши текущую тренировку перед подбором вакансий.")
            if headhunter is None:
                raise UserNotice("Для подбора вакансий подключи API hh.ru.")
            store.set_vacancy_mode(user_id, False)
            if text not in VACANCY_FILTERS:
                await send(message, "Где искать вакансии?", VACANCY_MENU)
                return
            area, remote = VACANCY_FILTERS[text]
            async with ChatActionSender(bot=message.bot, chat_id=message.chat.id, action=ChatAction.TYPING):
                vacancies = await headhunter.search(area, remote, role=role)
            recommendations = rank_vacancies(vacancies, store.statistics(user_id)["topics"])[:5]
            if not recommendations:
                await send(message, "По этим фильтрам свежих вакансий пока нет.", VACANCY_MENU)
                return
            intro = f"Свежие вакансии · {config.label}"
            if not any(match.state != "unmeasured" for item in recommendations for match in item.matches):
                intro += "\nПока мало данных для сравнения, поэтому показываю по свежести."
            await send(message, intro, VACANCY_MENU)
            for recommendation in recommendations:
                vacancy = recommendation.vacancy
                actions = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="На hh.ru", url=vacancy.url),
                    InlineKeyboardButton(text="Потренироваться", callback_data=f"practice:{role}:{vacancy.id}"),
                ]])
                await send(message, vacancy_text(recommendation), actions)
            return

        if command == "/history" or text == "История":
            rows = store.history(user_id)
            labels = {"active": "в процессе", "completed": "завершена", "cancelled": "остановлена"}
            lines = ["Последние тренировки (время UTC):"]
            for row in rows:
                score = f"{row['average']:.1f}/10" if row["average"] is not None else "нет оценки"
                lines.append(
                    f"{row['created_at']} · {row['label']}\n"
                    f"{labels[row['status']]} · ответов {row['answered']}/{row['total']} · {score}"
                )
            await send(message, "\n\n".join(lines) if rows else "Тренировок пока нет.", current_menu(service, user_id))
            return

        if command == "/review" or text == "Последний разбор":
            await send(message, latest_report(store, user_id), current_menu(service, user_id))
            return

        if command == "/flag" or text == "Ошибка в разборе":
            async with ChatActionSender(bot=message.bot, chat_id=message.chat.id, action=ChatAction.TYPING):
                outcome = await service.review_latest(user_id)
            await send(message, review_text(outcome), current_menu(service, user_id))
            return

        if command == "/next" or text == "Следующий вопрос":
            session = store.next_question(user_id)
            if session:
                await show_question(message, session)
            else:
                await send(message, "Выбери новую тренировку.", current_menu(service, user_id))
            return

        if text.startswith("/"):
            await message.answer("Не знаю эту команду. Список команд: /help.")
            return

        if store.active(user_id):
            if text in ("По теме", "По вакансии", "Быстрая тренировка"):
                raise UserNotice("Сначала закончи текущую тренировку или нажми /cancel.")
            if store.active(user_id).label not in service.self_check_topics:
                await message.answer("Разбираю ответ…")
            async with ChatActionSender(bot=message.bot, chat_id=message.chat.id, action=ChatAction.TYPING):
                feedback, active = await service.answer(user_id, message.message_id, text)
            await send(message, latest_report(store, user_id), current_menu(service, user_id))
            if active is None:
                summary = latest_training_summary(store, user_id)
                lines = ["Тренировка завершена."]
                if summary and summary["average"] is not None:
                    lines.append(
                        f"Средний балл {summary['average']:.1f}/10. "
                        f"Оценено {summary['graded']} из {summary['answered']} ответов."
                    )
                if summary and summary["next_topic"]:
                    lines.append(f"Стоит повторить тему «{summary['next_topic']['name']}».")
                if feedback.mode == "self_check":
                    lines.append("Результаты самопроверки сохранены в истории.")
                else:
                    lines.append("Чтобы перепроверить последний ответ, нажми /flag.")
                await send(message, "\n".join(lines), current_menu(service, user_id))
            return

        if text == "По теме":
            store.set_vacancy_mode(user_id, False)
            topics = [topic for topic in config.topics
                      if service.available_topics is None or topic in service.available_topics]
            menu = keyboard([topics[index:index + 2] for index in range(0, len(topics), 2)] + [["Назад"]])
            await send(message, "Выбери тему:", menu)
            return

        if text == "По вакансии":
            if service.available_topics == frozenset({"SQL"}):
                raise UserNotice("Сейчас доступна только тренировка по SQL. Выбери SQL в меню.")
            store.set_vacancy_mode(user_id, True)
            await send(
                message,
                "Пришли одним сообщением текст обязанностей и требований из вакансии, "
                "от 60 до 4000 символов. Если у тебя ссылка, скопируй текст со страницы. "
                "Чтобы вернуться, нажми «Назад».",
                keyboard([["Назад"]]),
            )
            return

        vacancy = ""
        if text in config.topics:
            topic = text
        elif text == "Быстрая тренировка":
            topic = "Смешанная тренировка"
        elif store.waiting_for_vacancy(user_id):
            topic, vacancy = "По вакансии", text
        else:
            await send(message, "Выбери тренировку в меню.", current_menu(service, user_id))
            return

        if service.available_topics is not None and topic not in service.available_topics:
            raise UserNotice("Сейчас доступна тренировка по SQL с самопроверкой. Выбери SQL в меню.")
        await message.answer("Готовлю вопросы…")
        async with ChatActionSender(bot=message.bot, chat_id=message.chat.id, action=ChatAction.TYPING):
            session = await service.start(user_id, topic, vacancy)
        await show_question(message, session)

    return router
