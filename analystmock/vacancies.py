import asyncio
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Literal

import httpx

from analystmock.roles import DEFAULT_ROLE, ROLES, RoleId

MIN_ANSWERS = 3
CONFIRMATION_SCORE = 8.0
SEARCH_LOCATIONS = {
    "moscow": ("1", False),
    "remote": (None, True),
    "all": (None, False),
}
SkillPriority = Literal["required", "preferred", "unspecified"]
SkillState = Literal["confirmed", "practice", "unmeasured"]
SKILL_PATTERNS = {
    "SQL": r"\bsql\b|\bpostgresql\b|\bclickhouse\b",
    "Статистика": r"статистик|\bstatistics\b|матстат|теори[яию] вероятност",
    "A/B-тесты": r"\b(?:a\s*[/\\-]\s*b|а\s*[/\\-]\s*б)\b|\bаб-тест|\bэксперимент(?:ы|ов)?\b",
    "Продуктовые метрики": r"продуктов\w* метрик|\bretention\b|\bltv\b|\bdau\b|воронк|конверси",
    "Python": r"\bpython\b|\bpandas\b",
    "Excel": r"\bexcel\b",
    "BI": r"\btableau\b|\bpower\s*bi\b|\bdatalens\b|\bbi\b",
}
SKILL_PATTERNS_BY_ROLE = {
    DEFAULT_ROLE: SKILL_PATTERNS,
    "backend": {
        "HTTP и API": r"\bhttps?\b|\brest(?:ful)?[\s-]*api\b",
        "Базы данных": r"\bреляционн\w* баз\w* данных\b|\brelational databases?\b|\bрсубд\b",
        "Тестирование": r"\b(?:unit|integration)[\s-]+test\w*|\b(?:модульн\w*|интеграционн\w*) тест\w*|\bавтотест\w*",
        "SQL": r"\bsql\b",
        "PostgreSQL": r"\bpostgres(?:ql)?\b",
        "MySQL": r"\bmysql\b",
        "MongoDB": r"\bmongodb\b",
        "Redis": r"\bredis\b",
        "Docker": r"\bdocker\b",
        "Git": r"\bgit\b",
        "Go": r"\b(?:golang|go)\b",
        "Python": r"\bpython\b",
        "Java": r"\bjava\b",
        "JavaScript": r"\bjavascript\b",
        "TypeScript": r"\btypescript\b",
        "C#": r"\bc#(?!\w)|\bdotnet\b|\.net\b",
        "PHP": r"\bphp\b",
        "Kafka": r"\bkafka\b",
    },
    "qa": {
        "Тест-дизайн": (
            r"\bтест[\s-]?дизайн\w*|\btest[\s-]+design\b|\bкласс\w* эквивалентност\w*|\bграничн\w* значен\w*"
        ),
        "Тестирование API": r"\bтестировани\w*\s+(?:rest[\s-]+)?api\b|\bapi[\s-]+(?:test\w*|тестировани\w*)",
        "Баг-репорты": r"\bбаг[\s-]?репорт\w*|\bbug[\s-]+report\w*|\bописани\w* дефект\w*",
        "SQL": r"\bsql\b",
        "Postman": r"\bpostman\b",
        "Swagger": r"\bswagger\b",
        "DevTools": r"\bdevtools\b",
        "Jira": r"\bjira\b",
        "TestRail": r"\btestrail\b",
        "Git": r"\bgit\b",
    },
}
VACANCY_ID = re.compile(r"[0-9]{1,14}")
SENIOR_TITLE = re.compile(
    r"\b(middle|senior|lead|мидл|сеньор|тимлид|руководитель|старший|ведущий|главный)\b", re.IGNORECASE,
)
DESCRIPTION_BLOCKS = frozenset({"br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol", "p", "ul"})
SECTION_PRIORITIES: dict[str, SkillPriority] = {
    "требования": "required",
    "требования к кандидату": "required",
    "обязательные требования": "required",
    "что мы ожидаем": "required",
    "что мы ожидаем от вас": "required",
    "requirements": "required",
    "будет плюсом": "preferred",
    "будет преимуществом": "preferred",
    "преимуществом будет": "preferred",
    "пожелания": "preferred",
    "желательно": "preferred",
    "nice to have": "preferred",
    "обязанности": "unspecified",
    "задачи": "unspecified",
    "что предстоит делать": "unspecified",
    "условия": "unspecified",
    "мы предлагаем": "unspecified",
    "responsibilities": "unspecified",
    "what we offer": "unspecified",
}
PREFERRED_SKILL = re.compile(
    r"\b(?:буд(?:ет|ут) (?:плюсом|преимуществом)|(?:плюсом|преимуществом) будет|"
    r"желательн\w*|приветству\w*|опциональн\w*|nice to have)\b"
)
REQUIRED_SKILL = re.compile(r"\b(?:обязател\w*|must have)\b")
NEGATED_REQUIREMENT = re.compile(r"\bне (?:обязател\w*|требует\w*|нуж\w*)\b")


class VacancyUnavailable(Exception):
    pass


class VacancyDescription(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in DESCRIPTION_BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in DESCRIPTION_BLOCKS:
            self.parts.append("\n")

    def lines(self) -> list[str]:
        normalized = [" ".join(line.split()) for line in "".join(self.parts).splitlines()]
        return [line for line in normalized if line]


def skill_names(text: str, patterns: dict[str, str] = SKILL_PATTERNS) -> tuple[str, ...]:
    normalized = text.casefold()
    return tuple(skill for skill, pattern in patterns.items() if re.search(pattern, normalized))


def description_skill_priorities(
    lines: list[str], patterns: dict[str, str] = SKILL_PATTERNS,
) -> dict[str, SkillPriority]:
    result: dict[str, SkillPriority] = {}
    section: SkillPriority = "unspecified"
    for line in lines:
        for part in line.split(";"):
            text = part.strip(" \t-–—•").casefold()
            heading, _, details = text.partition(":")
            if heading.strip() in SECTION_PRIORITIES:
                section = SECTION_PRIORITIES[heading.strip()]
                text = details.strip()
            skills = skill_names(text, patterns)
            preferred = PREFERRED_SKILL.search(text)
            if preferred:
                priority = "unspecified" if len(skills) > 1 and preferred.start() > 0 else "preferred"
            elif NEGATED_REQUIREMENT.search(text):
                continue
            elif REQUIRED_SKILL.search(text):
                priority = "required"
            else:
                priority = section
            for skill in skills:
                previous = result.get(skill)
                if previous is None or priority == "required" or (priority == "preferred" and previous == "unspecified"):
                    result[skill] = priority
    return result


@dataclass(frozen=True)
class Vacancy:
    id: str
    title: str
    employer: str
    city: str
    description: str
    skills: tuple[str, ...]
    required_skills: tuple[str, ...] = ()
    preferred_skills: tuple[str, ...] = ()

    @property
    def url(self) -> str:
        return f"https://hh.ru/vacancy/{self.id}"

    @property
    def training_text(self) -> str:
        skills = ", ".join(self.skills)
        return f"Вакансия {self.title}. Требования к кандидату и обязанности. Навыки {skills}. {self.description}"[:4000]


@dataclass(frozen=True)
class SkillMatch:
    name: str
    priority: SkillPriority
    answer_count: int
    average: float | None

    @property
    def state(self) -> SkillState:
        if self.answer_count < MIN_ANSWERS or self.average is None:
            return "unmeasured"
        return "confirmed" if self.average >= CONFIRMATION_SCORE else "practice"


@dataclass(frozen=True)
class Recommendation:
    vacancy: Vacancy
    matches: tuple[SkillMatch, ...]


def recommendation_rank(recommendation: Recommendation) -> tuple[bool, bool, int, int, int]:
    required = [match for match in recommendation.matches if match.priority == "required"]
    confirmed_required = sum(match.state == "confirmed" for match in required)
    return (
        bool(required) and confirmed_required == len(required),
        not any(match.state == "practice" for match in required),
        confirmed_required,
        sum(match.state == "confirmed" for match in recommendation.matches if match.priority == "preferred"),
        sum(match.state == "confirmed" for match in recommendation.matches if match.priority == "unspecified"),
    )


def rank_vacancies(vacancies: list[Vacancy], topics: list[dict]) -> list[Recommendation]:
    evidence = {row["topic"]: (row["count"], row["average"]) for row in topics}
    recommendations = []
    for vacancy in vacancies:
        priorities: dict[str, SkillPriority] = dict.fromkeys(vacancy.preferred_skills, "preferred")
        priorities.update(dict.fromkeys(vacancy.required_skills, "required"))
        matches = []
        for skill in dict.fromkeys(vacancy.skills):
            count, average = evidence.get(skill, (0, None))
            matches.append(SkillMatch(skill, priorities.get(skill, "unspecified"), count, average))
        recommendations.append(Recommendation(vacancy=vacancy, matches=tuple(matches)))
    return sorted(recommendations, key=recommendation_rank, reverse=True)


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

    async def vacancy(self, vacancy_id: str, *, role: RoleId = DEFAULT_ROLE) -> Vacancy | None:
        if not VACANCY_ID.fullmatch(vacancy_id):
            return None
        data = await self._get(f"/vacancies/{vacancy_id}", allow_missing=True)
        if data is None or data.get("archived") or not data.get("name"):
            return None
        parser = VacancyDescription()
        parser.feed(data.get("description") or "")
        parser.close()
        lines = parser.lines()
        description = " ".join(lines)
        key_skills = [item["name"] for item in data.get("key_skills") or [] if item.get("name")]
        patterns = SKILL_PATTERNS_BY_ROLE[role]
        skills_from_list = set(skill_names(" ".join(key_skills), patterns))
        priorities = description_skill_priorities(lines, patterns)
        skills = tuple(skill for skill in patterns if skill in skills_from_list or skill in priorities)
        return Vacancy(
            vacancy_id, data["name"], (data.get("employer") or {}).get("name", "Компания не указана"),
            (data.get("area") or {}).get("name", ""), description, skills,
            required_skills=tuple(skill for skill in skills if priorities.get(skill) == "required"),
            preferred_skills=tuple(skill for skill in skills if priorities.get(skill) == "preferred"),
        )

    async def search(self, area: str | None, remote: bool, *, role: RoleId = DEFAULT_ROLE) -> list[Vacancy]:
        config = ROLES[role]

        def eligible_title(title: str) -> bool:
            return (
                SENIOR_TITLE.search(title) is None
                and (config.title_pattern is None or config.title_pattern.search(title) is not None)
                and (config.excluded_title_pattern is None or config.excluded_title_pattern.search(title) is None)
            )

        params = [
            ("text", config.vacancy_query),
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
            if item.get("id") and not item.get("archived") and eligible_title(item.get("name", ""))
        )
        vacancies = await asyncio.gather(
            *(self.vacancy(vacancy_id, role=role) for vacancy_id in ids), return_exceptions=True,
        )
        for vacancy in vacancies:
            if isinstance(vacancy, BaseException) and not isinstance(vacancy, VacancyUnavailable):
                raise vacancy
        if vacancies and all(isinstance(item, VacancyUnavailable) for item in vacancies):
            raise vacancies[0]
        return [vacancy for vacancy in vacancies if isinstance(vacancy, Vacancy) and eligible_title(vacancy.title)]
