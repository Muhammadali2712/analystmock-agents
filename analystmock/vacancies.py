import asyncio
import re
from dataclasses import dataclass
from html.parser import HTMLParser

import httpx

MIN_ANSWERS = 3
SKILL_PATTERNS = {
    "SQL": r"\bsql\b|\bpostgresql\b|\bclickhouse\b",
    "Статистика": r"статистик|\bstatistics\b|матстат|теори[яию] вероятност",
    "A/B-тесты": r"\b(?:a\s*[/\\-]\s*b|а\s*[/\\-]\s*б)\b|\bаб-тест|\bэксперимент(?:ы|ов)?\b",
    "Продуктовые метрики": r"продуктов\w* метрик|\bretention\b|\bltv\b|\bdau\b|воронк|конверси",
    "Python": r"\bpython\b|\bpandas\b",
    "Excel": r"\bexcel\b",
    "BI": r"\btableau\b|\bpower\s*bi\b|\bdatalens\b|\bbi\b",
}
VACANCY_ID = re.compile(r"[0-9]{1,14}")
SENIOR_TITLE = re.compile(r"\b(middle|senior|lead|руководитель|старший|ведущий|главный)\b", re.IGNORECASE)


class VacancyUnavailable(Exception):
    pass


class VacancyDescription(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


@dataclass(frozen=True)
class Vacancy:
    id: str
    title: str
    employer: str
    city: str
    description: str
    skills: tuple[str, ...]

    @property
    def url(self) -> str:
        return f"https://hh.ru/vacancy/{self.id}"

    @property
    def training_text(self) -> str:
        skills = ", ".join(self.skills)
        return f"Вакансия {self.title}. Требования к кандидату и обязанности. Навыки {skills}. {self.description}"[:4000]


@dataclass(frozen=True)
class Recommendation:
    vacancy: Vacancy
    strengths: tuple[str, ...]
    practice: tuple[str, ...]
    unmeasured: tuple[str, ...]
    score: float


def rank_vacancies(vacancies: list[Vacancy], topics: list[dict]) -> list[Recommendation]:
    evidence = {row["topic"]: row["average"] for row in topics if row["count"] >= MIN_ANSWERS}
    recommendations = []
    for vacancy in vacancies:
        skills = dict.fromkeys(vacancy.skills)
        grades = {skill: evidence[skill] for skill in skills if skill in evidence}
        recommendations.append(Recommendation(
            vacancy=vacancy,
            strengths=tuple(skill for skill, score in grades.items() if score >= 8),
            practice=tuple(skill for skill, score in grades.items() if score < 8),
            unmeasured=tuple(skill for skill in skills if skill not in grades),
            score=sum(grades.values()) / (10 * len(skills)) if skills else 0,
        ))
    return sorted(recommendations, key=lambda recommendation: recommendation.score, reverse=True)


class HeadHunter:
    def __init__(self, token: str, user_agent: str):
        self.client = httpx.AsyncClient(
            base_url="https://api.hh.ru",
            headers={"Authorization": f"Bearer {token}", "HH-User-Agent": user_agent},
            timeout=8.0,
            limits=httpx.Limits(max_connections=4),
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def _get(self, path: str, *, params=None, allow_missing: bool = False) -> dict | None:
        try:
            response = await self.client.get(path, params=params)
            if allow_missing and response.status_code == 404:
                return None
            response.raise_for_status()
            result = response.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise VacancyUnavailable("hh.ru не принял токен приложения. Проверь настройки доступа.") from None
            raise VacancyUnavailable("hh.ru пока не возвращает вакансии. Попробуй позже.") from None
        except (httpx.RequestError, ValueError):
            raise VacancyUnavailable("Не удалось получить данные от hh.ru. Попробуй позже.") from None
        if not isinstance(result, dict):
            raise VacancyUnavailable("hh.ru вернул неожиданный ответ. Попробуй позже.")
        return result

    async def vacancy(self, vacancy_id: str) -> Vacancy | None:
        if not VACANCY_ID.fullmatch(vacancy_id):
            return None
        data = await self._get(f"/vacancies/{vacancy_id}", allow_missing=True)
        if data is None or data.get("archived") or not data.get("name"):
            return None
        parser = VacancyDescription()
        parser.feed(data.get("description") or "")
        parser.close()
        description = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
        key_skills = [item["name"] for item in data.get("key_skills") or [] if item.get("name")]
        text = " ".join([*key_skills, description]).casefold()
        skills = tuple(skill for skill, pattern in SKILL_PATTERNS.items() if re.search(pattern, text))
        return Vacancy(
            vacancy_id, data["name"], (data.get("employer") or {}).get("name", "Компания не указана"),
            (data.get("area") or {}).get("name", ""), description, skills,
        )

    async def search(self, area: str | None, remote: bool) -> list[Vacancy]:
        params = [
            ("text", '"продуктовый аналитик" OR "product analyst" OR "аналитик продукта"'),
            ("search_field", "name"), ("experience", "noExperience"), ("experience", "between1And3"),
            ("period", "14"), ("order_by", "publication_time"), ("per_page", "12"),
        ]
        if area:
            params.append(("area", area))
        if remote:
            params.append(("work_format", "REMOTE"))
        result = await self._get("/vacancies", params=params)
        ids = dict.fromkeys(
            str(item["id"]) for item in result.get("items", [])
            if item.get("id") and not item.get("archived") and not SENIOR_TITLE.search(item.get("name", ""))
        )
        vacancies = await asyncio.gather(*(self.vacancy(vacancy_id) for vacancy_id in ids), return_exceptions=True)
        for vacancy in vacancies:
            if isinstance(vacancy, BaseException) and not isinstance(vacancy, VacancyUnavailable):
                raise vacancy
        if vacancies and all(isinstance(item, VacancyUnavailable) for item in vacancies):
            raise vacancies[0]
        return [vacancy for vacancy in vacancies if isinstance(vacancy, Vacancy)]
