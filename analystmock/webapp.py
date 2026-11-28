import asyncio
from pathlib import Path
from time import monotonic, time

from aiohttp import web
from aiogram.utils.web_app import safe_parse_webapp_init_data

from analystmock.models import TOPICS
from analystmock.vacancies import SEARCH_LOCATIONS, SkillMatch, VacancyUnavailable, rank_vacancies

ASSETS = Path(__file__).with_name("miniapp")
AUTH_MAX_AGE = 3600
SEARCH_CACHE_TTL = 60


def create_web_app(settings, store, headhunter, bot_username: str) -> web.Application:
    app = web.Application(client_max_size=16 * 1024)
    searches = {}
    locks = {scope: asyncio.Lock() for scope in SEARCH_LOCATIONS}

    async def authorized_user(request):
        try:
            init_data = (await request.read()).decode()
            data = safe_parse_webapp_init_data(settings.telegram_token, init_data)
        except (ValueError, TypeError):
            raise web.HTTPUnauthorized() from None
        age = time() - data.auth_date.timestamp()
        if data.user is None or data.user.is_bot or not -60 <= age <= AUTH_MAX_AGE:
            raise web.HTTPUnauthorized()
        if data.chat_type not in (None, "sender", "private"):
            raise web.HTTPForbidden()
        if data.chat is not None and data.chat.type != "private":
            raise web.HTTPForbidden()
        if not settings.public_access and data.user.id not in settings.allowed_user_ids:
            raise web.HTTPForbidden()
        return data.user

    def json_response(data, *, status=200):
        return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})

    async def asset(request):
        file_name = request.match_info.get("asset", "index.html")
        headers = {
            "Cache-Control": "no-cache",
            "Content-Security-Policy": "default-src 'self'; script-src 'self' https://telegram.org; object-src 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        }
        if file_name == "hero.webp":
            headers["Content-Type"] = "image/webp"
        return web.FileResponse(ASSETS / file_name, headers=headers)

    async def overview(request):
        user = await authorized_user(request)
        stats = store.statistics(user.id)
        by_topic = {row["topic"]: row for row in stats["topics"]}
        topics = []
        for name in TOPICS:
            row = by_topic.get(name, {})
            match = SkillMatch(name, "unspecified", row.get("count", 0), row.get("average"))
            topics.append({
                "name": name, "count": match.answer_count, "average": match.average, "state": match.state,
            })
        verified = sum(topic["count"] for topic in topics)
        total_score = sum((topic["average"] or 0) * topic["count"] for topic in topics)
        return json_response({
            "name": user.first_name,
            "bot": bot_username,
            "completed": stats["completed"],
            "answers": stats["answers"],
            "average": total_score / verified if verified else None,
            "topics": topics,
            "history": store.history(user.id),
            "vacancies_enabled": headhunter is not None,
        })

    async def vacancies(request):
        user = await authorized_user(request)
        scope = request.query.get("scope", "all")
        if scope not in SEARCH_LOCATIONS:
            raise web.HTTPBadRequest()
        if headhunter is None:
            return json_response({"error": "Подбор вакансий hh.ru ещё не подключён."}, status=503)

        async with locks[scope]:
            expires, jobs = searches.get(scope, (0, []))
            if expires <= monotonic():
                try:
                    jobs = await headhunter.search(*SEARCH_LOCATIONS[scope])
                except VacancyUnavailable:
                    return json_response({"error": "hh.ru временно недоступен. Попробуй ещё раз."}, status=503)
                searches[scope] = (monotonic() + SEARCH_CACHE_TTL, jobs)

        topics = store.statistics(user.id)["topics"]
        return json_response({"items": [{
            "id": item.vacancy.id,
            "title": item.vacancy.title,
            "employer": item.vacancy.employer,
            "city": item.vacancy.city,
            "matches": [{
                "name": match.name, "priority": match.priority, "state": match.state,
                "count": match.answer_count, "average": match.average,
            } for match in item.matches],
        } for item in rank_vacancies(jobs, topics)[:5]]})

    app.router.add_get("/", asset)
    app.router.add_get(r"/{asset:style\.css|app\.js|hero\.webp}", asset)
    app.router.add_post("/api/overview", overview)
    app.router.add_post("/api/vacancies", vacancies)
    return app
