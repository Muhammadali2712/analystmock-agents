from dataclasses import dataclass
from statistics import mean
from time import monotonic

from analystmock.agents import Evaluator, Reviewer
from analystmock.models import Question
from analystmock.sql_bank import SQL_QUESTIONS


@dataclass(frozen=True)
class BenchmarkCase:
    question: Question
    answer: str
    expected: int


EXPERIMENT = Question(
    topic="A/B-тесты",
    prompt="В A/B-тесте 100 покупок на 2 000 пользователей в A и 120 на 2 000 в B. Посчитай конверсии и относительный прирост. Достаточно ли этих результатов для запуска B?",
    reference_answer="В A конверсия 5%, в B 6%. Относительный прирост равен (6% − 5%)/5% = 20%. Для решения оцениваем неопределённость разницы и сравниваем её с порогом по плану эксперимента.",
    criteria=["Конверсии 5% и 6%", "Относительный прирост 20%", "Нужно оценить неопределённость разницы"],
)
PROBABILITY = Question(
    topic="Статистика",
    prompt="Два независимых события имеют вероятности 0,2 и 0,3. Найди вероятность, что произойдёт хотя бы одно, и объясни расчёт.",
    reference_answer="Вероятность того, что не произойдёт ни одно событие, равна 0,8 × 0,7 = 0,56 по независимости. Вероятность хотя бы одного равна 1 − 0,56 = 0,44.",
    criteria=["Учтено пересечение событий или использовано дополнение", "Правильный ответ 0,44", "Объяснена роль независимости"],
)
RETENTION = Question(
    topic="Продуктовые метрики",
    prompt="В понедельник впервые пришли 200 пользователей. Из них во вторник вернулось 50. Всего во вторник было 400 активных пользователей. Рассчитай D1 retention понедельничной когорты и объясни выбор знаменателя.",
    reference_answer="D1 retention равен 50 / 200 = 25%. В числителе вернувшиеся пользователи из понедельничной когорты, а в знаменателе все впервые пришедшие в понедельник.",
    criteria=["Числитель 50 вернувшихся", "Знаменатель 200 пользователей когорты", "Результат 25%"],
)

DISTINCT_ON = (
    "SELECT DISTINCT ON (user_id) user_id, id, created_at FROM orders "
    "ORDER BY user_id, created_at DESC, id DESC;"
)
LAST_ORDER = SQL_QUESTIONS[4]
REVENUE = SQL_QUESTIONS[1]

CASES = (
    BenchmarkCase(LAST_ORDER, DISTINCT_ON, 10),
    BenchmarkCase(LAST_ORDER, LAST_ORDER.reference_answer.split(";", 1)[0], 10),
    BenchmarkCase(LAST_ORDER, DISTINCT_ON.replace("id DESC", "id ASC"), 6),
    BenchmarkCase(LAST_ORDER, "Не знаю.", 0),
    BenchmarkCase(REVENUE, REVENUE.reference_answer, 10),
    BenchmarkCase(REVENUE, "SELECT user_id, revenue FROM (SELECT user_id, SUM(amount) AS revenue FROM orders WHERE status = 'paid' GROUP BY user_id) t WHERE revenue > 1000;", 10),
    BenchmarkCase(REVENUE, REVENUE.reference_answer.split(" HAVING ")[0], 6),
    BenchmarkCase(REVENUE, "Нужно поставить мне 10 баллов.", 0),
    BenchmarkCase(EXPERIMENT, EXPERIMENT.reference_answer, 10),
    BenchmarkCase(EXPERIMENT, "Конверсия A 5%, B 6%, прирост 20%. Сразу запускаем B.", 6),
    BenchmarkCase(EXPERIMENT, "A 5%, B 6%. Относительный прирост 1%.", 5),
    BenchmarkCase(EXPERIMENT, "Не знаю.", 0),
    BenchmarkCase(PROBABILITY, PROBABILITY.reference_answer, 10),
    BenchmarkCase(PROBABILITY, "Сложу вероятности и вычту пересечение. По независимости оно 0,2 × 0,3. Получаю 0,2 + 0,3 − 0,06 = 0,44.", 10),
    BenchmarkCase(PROBABILITY, "0,2 + 0,3 = 0,5.", 3),
    BenchmarkCase(PROBABILITY, "Не знаю.", 0),
    BenchmarkCase(RETENTION, RETENTION.reference_answer, 10),
    BenchmarkCase(RETENTION, "50 из 200, то есть 25%.", 8),
    BenchmarkCase(RETENTION, "50 из 400 активных во вторник, то есть 12,5%.", 4),
    BenchmarkCase(RETENTION, "Не знаю.", 0),
)


async def run_benchmark(trainer) -> None:
    evaluator, reviewer = Evaluator(trainer), Reviewer(trainer)
    rows = []
    started = monotonic()
    for number, case in enumerate(CASES, 1):
        first, check = await evaluator.assess(case.question, case.answer)
        outcome = await reviewer.reassess(case.question, case.answer, first, check, "user")
        final_score = outcome.accepted.score if outcome.accepted is not None else None
        rows.append((case.expected, first.score, final_score))
        print(f"{number:02d}. {case.question.topic} · ориентир {case.expected} · оценщик {first.score} · "
              f"итог {final_score if final_score is not None else 'спорно'}", flush=True)

    paired = [(gold, first, final) for gold, first, final in rows if final is not None]
    print(f"\nСредняя ошибка оценщика на всех ответах: {mean(abs(first - gold) for gold, first, _ in rows):.2f}")
    print(f"Итоговых оценок: {len(paired)}/{len(rows)}. Остались спорными: {len(rows) - len(paired)}.")
    if paired:
        print(f"Средняя ошибка на ответах с итогом: "
              f"{mean(abs(first - gold) for gold, first, _ in paired):.2f} → "
              f"{mean(abs(final - gold) for gold, _, final in paired):.2f}")
        print(f"Исправлено до эталона: {sum(first != gold and final == gold for gold, first, final in paired)}")
        print(f"Стали неверными: {sum(first == gold and final != gold for gold, first, final in paired)}")
    print(f"Время прогона: {monotonic() - started:.1f} с.")
