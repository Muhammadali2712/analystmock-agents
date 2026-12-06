import asyncio
from pathlib import Path
from time import monotonic, time

from aiohttp import web
from aiogram.utils.web_app import safe_parse_webapp_init_data
from pydantic import ValidationError

from analystmock.ai import AIUnavailable
from analystmock.roles import ROLES
from analystmock.service import TrainingService, UserNotice
from analystmock.vacancies import SEARCH_LOCATIONS, SkillMatch, VacancyUnavailable, rank_vacancies
from analystmock.web_training import TrainingAction, TrainingConflict, apply_training_action, training_state

ASSETS = Path(__file__).with_name("miniapp")
AUTH_MAX_AGE = 3600
SEARCH_CACHE_TTL = 60


def create_web_app(settings, service: TrainingService, headhunter, bot_username: str) -> web.Application:
    app = web.Application(client_max_size=32 * 1024)
    store = service.store
    searches = {}
    locks = {(role, scope): asyncio.Lock() for role in ROLES for scope in SEARCH_LOCATIONS}

    def authorized_user(raw):
        try:
            init_data = raw.decode() if isinstance(raw, bytes) else raw
            if not isinstance(init_data, str):
                raise ValueError("Missing Telegram init data")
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

    def profile(user):
        role = store.selected_role(user.id)
        role_topics = ROLES[role].topics
        stats = store.statistics(user.id)
        by_topic = {row["topic"]: row for row in stats["topics"] if row["topic"] in role_topics}
        topics = []
        for name in role_topics:
            row = by_topic.get(name, {})
            match = SkillMatch(name, "unspecified", row.get("count", 0), row.get("average"))
            topics.append({
                "name": name, "count": match.answer_count, "average": match.average, "state": match.state,
            })
        verified = sum(topic["count"] for topic in topics)
        total_score = sum((topic["average"] or 0) * topic["count"] for topic in topics)
        scores = stats["scores"]
        trend = None
        if len(scores) == 10:
            trend = {"last": sum(scores[:5]) / 5, "prior": sum(scores[5:]) / 5}
        return {
            "name": user.first_name,
            "bot": bot_username,
            "telegram_id": str(user.id),
            "provider": settings.provider,
            "role": role,
            "roles": [{"id": option, "label": ROLES[option].label} for option in service.available_roles],
            "completed": stats["completed"],
            "answers": stats["answers"],
            "average": total_score / verified if verified else None,
            "uncertain": stats["uncertain"],
            "flagged": stats["flagged"],
            "focus": next(iter(by_topic), None),
            "trend": trend,
            "topics": topics,
            "history": store.history(user.id),
            "vacancies_enabled": headhunter is not None,
            "training": training_state(service, user.id, role),
        }

    async def overview(request):
        return json_response(profile(authorized_user(await request.read())))

    async def training(request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            payload = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest() from None
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest()
        user = authorized_user(payload.pop("init_data", None))
        try:
            command = TrainingAction.model_validate(payload)
        except ValidationError:
            return json_response({"error": "Проверь данные тренировки. Ответ может быть до 4000 символов."}, status=400)

        async with service.user_lock(user.id):
            try:
                await apply_training_action(service, headhunter, user.id, command)
            except TrainingConflict as exc:
                return json_response({"profile": profile(user), "error": str(exc)}, status=409)
            except UserNotice as exc:
                return json_response({"profile": profile(user), "error": str(exc)}, status=422)
            except (AIUnavailable, VacancyUnavailable) as exc:
                return json_response({"profile": profile(user), "error": str(exc)}, status=503)
            return json_response({"profile": profile(user)})

    async def vacancies(request):
        user = authorized_user(await request.read())
        scope = request.query.get("scope", "all")
        if scope not in SEARCH_LOCATIONS:
            raise web.HTTPBadRequest()
        role = store.selected_role(user.id)
        expected_role = request.query.get("role", role)
        if expected_role not in ROLES:
            raise web.HTTPBadRequest()
        if expected_role != role:
            return json_response({"profile": profile(user), "error": "Направление изменилось."}, status=409)
        if headhunter is None:
            return json_response({"error": "Подбор вакансий hh.ru ещё не подключён."}, status=503)

        key = (role, scope)
        async with locks[key]:
            expires, jobs = searches.get(key, (0, []))
            if expires <= monotonic():
                try:
                    jobs = await headhunter.search(*SEARCH_LOCATIONS[scope], role=role)
                except VacancyUnavailable:
                    return json_response({"error": "hh.ru временно недоступен. Попробуй ещё раз."}, status=503)
                searches[key] = (monotonic() + SEARCH_CACHE_TTL, jobs)

        if store.selected_role(user.id) != role:
            return json_response({"profile": profile(user), "error": "Направление изменилось."}, status=409)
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
    app.router.add_get(r"/{asset:style\.css|app\.js|training\.js|hero\.webp}", asset)
    app.router.add_post("/api/overview", overview)
    app.router.add_post("/api/vacancies", vacancies)
    app.router.add_post("/api/training", training)
    return app
