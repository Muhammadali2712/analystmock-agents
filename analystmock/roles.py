import re
from dataclasses import dataclass
from typing import Literal

from analystmock.models import TOPICS, Topic

RoleId = Literal["product_analyst", "backend", "qa"]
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
    "qa": Role(
        label="Junior QA (ручное тестирование)",
        topics=("Тест-дизайн", "Тестирование API", "Баг-репорты", "SQL"),
        vacancy_query='"manual qa" OR "qa engineer" OR "qa-инженер" OR "тестировщик" OR "инженер по тестированию"',
        generation_guidance=(
            "Давай практические задачи по ручному тестированию приложений. Для тест-дизайна "
            "задай поведение функции и ограничения, чтобы кандидат мог выбрать классы и границы. "
            "Для тестирования API укажи контракт и попроси подобрать позитивные и негативные проверки. "
            "Для баг-репорта дай окружение, наблюдаемое поведение и достаточно сведений для воспроизведения."
        ),
        title_pattern=re.compile(
            r"\b(?:qa|(?:manual|software)[\s-]+tester|тестировщи[кц]\w*|"
            r"инженер[\s-]+по[\s-]+тестированию)\b",
            re.IGNORECASE,
        ),
        excluded_title_pattern=re.compile(
            r"\b(?:aqa|sdet|автотестировщи[кц]\w*|qa[\s-]+automation|test[\s-]+automation|"
            r"automation[\s-]+(?:qa|tester|test(?:ing)?[\s-]+engineer)|"
            r"(?:автоматизац\w*|автоматизирова\w*|нагрузочн\w*)[\s-]+тестировани\w*)\b",
            re.IGNORECASE,
        ),
    ),
}
