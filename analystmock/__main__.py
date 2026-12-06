import argparse
import asyncio
import logging

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

from analystmock.ai import AIUnavailable, OllamaTrainer, OpenAITrainer
from analystmock.benchmark import run_benchmark
from analystmock.bot import create_router
from analystmock.config import load_settings
from analystmock.db import Store
from analystmock.service import TrainingService
from analystmock.sql_bank import make_sql_quiz
from analystmock.vacancies import HeadHunter
from analystmock.webapp import create_web_app


def make_trainer(settings):
    if settings.provider == "ollama":
        return OllamaTrainer(settings.model, settings.ollama_url)
    if settings.openai_api_key:
        return OpenAITrainer(settings.openai_api_key, settings.model)
    return None


async def check_provider(settings, benchmark: bool) -> None:
    trainer = make_trainer(settings)
    if trainer is None:
        raise ValueError("Добавь OPENAI_API_KEY в .env.")
    try:
        if benchmark:
            await run_benchmark(trainer)
            return
        quiz = await trainer.generate("A/B-тесты", "", [])
        if any(question.topic != "A/B-тесты" for question in quiz.questions):
            raise AIUnavailable("При проверке провайдер сгенерировал вопросы по другой теме.")
        question = quiz.questions[0]
        feedback = await trainer.grade(question, question.reference_answer)
        print(
            f"{settings.provider} · {settings.model} · получено {len(quiz.questions)} вопросов "
            f"и пробная оценка {feedback.score}/10"
        )
    finally:
        await trainer.close()


async def run(settings) -> None:
    bot = Bot(settings.telegram_token)
    store = Store(settings.database_path)
    trainer = None
    headhunter = None
    web_runner = None
    try:
        trainer = make_trainer(settings)
        if settings.hh_app_token:
            headhunter = HeadHunter(settings.hh_app_token, settings.hh_user_agent)
        dispatcher = Dispatcher()
        service = TrainingService(
            store,
            trainer,
            settings.daily_request_limit,
            {"SQL": make_sql_quiz},
            self_check_topics=frozenset(),
            available_topics=None,
        )
        dispatcher.include_router(create_router(settings, service, headhunter))
        webhook = await bot.get_webhook_info()
        if webhook.url:
            raise RuntimeError(
                "У этого бота уже настроен webhook. Используй новый бот для проекта "
                "или отключи старое подключение перед запуском."
            )
        await bot.set_my_commands([
            BotCommand(command="start", description="Меню или продолжение тренировки"),
            BotCommand(command="progress", description="Мой прогресс"),
            BotCommand(command="role", description="Выбрать направление"),
            BotCommand(command="history", description="История тренировок"),
            BotCommand(command="review", description="Последний разбор"),
            BotCommand(command="flag", description="Перепроверить последний ответ"),
            BotCommand(command="vacancies", description="Подобрать вакансии"),
            BotCommand(command="cancel", description="Завершить тренировку"),
            BotCommand(command="me", description="Мой Telegram ID"),
            BotCommand(command="help", description="Как пользоваться ботом"),
        ])
        if settings.mini_app_url:
            identity = await bot.me()
            app = create_web_app(settings, service, headhunter, identity.username)
            web_runner = web.AppRunner(app, access_log=None)
            await web_runner.setup()
            await web.TCPSite(web_runner, "0.0.0.0", 8080).start()
            try:
                await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                    text="Кабинет",
                    web_app=WebAppInfo(url=settings.mini_app_url),
                ))
                logging.info("Mini App started on port 8080. Telegram menu button configured.")
            except TelegramAPIError as exc:
                logging.warning("Mini App menu button could not be configured: %s", type(exc).__name__)
        logging.info(
            "AnalystMock started. Provider: %s. Public access: %s. Allowed participants: %d",
            settings.provider,
            settings.public_access,
            len(settings.allowed_user_ids),
        )
        await dispatcher.start_polling(bot, allowed_updates=["message", "callback_query"], close_bot_session=False)
    finally:
        if web_runner:
            await web_runner.cleanup()
        store.close()
        if trainer:
            await trainer.close()
        if headhunter:
            await headhunter.close()
        await bot.session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="AnalystMock Telegram bot")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Проверить настройки без сетевых запросов")
    mode.add_argument("--check-ai", action="store_true", help="Проверить генерацию и оценивание через AI")
    mode.add_argument("--benchmark", action="store_true", help="Сравнить оценщика и ревьюера на 20 ответах")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
    try:
        settings = load_settings()
        if arguments.check:
            print("Telegram-токен:", "задан" if settings.telegram_token else "не задан")
            print("AI-провайдер:", settings.provider)
            print("Ключ OpenAI:", "задан" if settings.openai_api_key else "не задан")
            print("Токен hh.ru:", "задан" if settings.hh_app_token else "не задан")
            print("Публичный доступ:", "включён" if settings.public_access else "выключен")
            print("Mini App:", settings.mini_app_url or "не включено")
            print("Участников в списке доступа:", len(settings.allowed_user_ids))
            print("Модель:", settings.model)
            print("Лимит AI-запросов на участника в сутки:", settings.daily_request_limit)
            print("Ollama URL:", settings.ollama_url)
            print("Проверка локальная. Доступ к Telegram и AI-провайдеру не проверялся.")
            return
        if arguments.check_ai or arguments.benchmark:
            asyncio.run(check_provider(settings, arguments.benchmark))
            return
        if not settings.telegram_token:
            raise ValueError("Добавь TELEGRAM_BOT_TOKEN в .env. Образец настроек: .env.example.")
        asyncio.run(run(settings))
    except (ValueError, RuntimeError, AIUnavailable) as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit(
            f"Не удалось запустить бот ({type(exc).__name__}). "
            "Проверь токен, соединение и что не запущена вторая копия бота."
        ) from None


if __name__ == "__main__":
    main()
