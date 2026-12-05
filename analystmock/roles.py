import re
from dataclasses import dataclass
from typing import Literal

from analystmock.models import TOPICS, Topic

RoleId = Literal["product_analyst", "backend"]
DEFAULT_ROLE: RoleId = "product_analyst"


@dataclass(frozen=True)
class Role:
    label: str
    topics: tuple[Topic, ...]
    vacancy_query: str
    generation_guidance: str
    title_pattern: re.Pattern[str] | None = None
    excluded_title_pattern: re.Pattern[str] | None = None


ROLES: dict[RoleId, Role] = {
    DEFAULT_ROLE: Role(
        label="Product Analyst",
        topics=TOPICS,
        vacancy_query='"продуктовый аналитик" OR "product analyst" OR "аналитик продукта"',
        generation_guidance="Для расчётов дай все числа. Для A/B-тестов и метрик явно задай цель и контекст.",
    ),
    "backend": Role(
        label="Junior Backend-разработчик",
        topics=("HTTP и API", "Базы данных", "Тестирование", "SQL"),
        vacancy_query='"backend" OR "back-end" OR "бэкенд" OR "бэкэнд" OR "бекенд"',
        generation_guidance=(
            "Давай практические задачи на проектирование HTTP API, реляционные БД "
            "и тестирование серверного кода. Указывай наблюдаемое поведение и граничные случаи. "
            "Если язык программирования не указан, принимай ответ словами или псевдокодом."
        ),
        title_pattern=re.compile(r"\b(?:back[\s-]?end|б[эе]к[\s-]?[эе]нд)\b", re.IGNORECASE),
        excluded_title_pattern=re.compile(
            r"\b(?:a?qa|sdet|tester|test(?:ing)?[\s-]+(?:automation[\s-]+)?engineer|"
            r"(?:авто)?тестировщи[кц]\w*|инженер[\s-]+по[\s-]+тестированию)\b",
            re.IGNORECASE,
        ),
    ),
}
