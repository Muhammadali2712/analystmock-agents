from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Topic = Literal[
    "SQL", "Статистика", "A/B-тесты", "Продуктовые метрики", "HTTP и API", "Базы данных", "Тестирование",
    "Тест-дизайн", "Тестирование API", "Баг-репорты",
]
ReviewTrigger = Literal["user", "automatic"]
QuestionCount = Literal[5, 10]
SHORT_QUESTION_COUNT: QuestionCount = 5
SKILL_QUESTION_COUNT: QuestionCount = 10
TOPICS: tuple[Topic, ...] = ("SQL", "Статистика", "A/B-тесты", "Продуктовые метрики")


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: Topic
    prompt: str = Field(min_length=20, max_length=1800)
    reference_answer: str = Field(min_length=20, max_length=1800)
    criteria: list[str] = Field(min_length=2, max_length=5)


class Quiz(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[Question] = Field(min_length=3, max_length=SKILL_QUESTION_COUNT)


class ShortQuiz(Quiz):
    questions: list[Question] = Field(min_length=SHORT_QUESTION_COUNT, max_length=SHORT_QUESTION_COUNT)


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    correctness: int = Field(ge=0, le=5)
    completeness: int = Field(ge=0, le=3)
    clarity: int = Field(ge=0, le=2)
    strengths: list[str] = Field(max_length=3)
    errors: list[str] = Field(max_length=3)
    improvement: str = Field(min_length=1, max_length=600)
    sample_answer: str = Field(min_length=1, max_length=1800)
    uncertain: bool
    uncertainty_reason: str = Field(max_length=400)

    @property
    def score(self) -> int:
        return self.correctness + self.completeness + self.clarity


class Feedback(Assessment):
    mode: Literal['ai', 'self_check'] = 'ai'


class IndependentReview(Assessment):
    reason: str = Field(min_length=1, max_length=500)


class ReviewOutcome(BaseModel):
    original: Feedback
    independent: IndependentReview
    accepted: Feedback | None
    reason: str
    trigger: ReviewTrigger
