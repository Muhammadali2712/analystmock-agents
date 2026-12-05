import unittest

import httpx

from analystmock.bot import vacancy_text
from analystmock.vacancies import HeadHunter, Vacancy, description_skill_priorities, rank_vacancies


class RankingTests(unittest.TestCase):
    def test_rank_depends_on_verified_skill_history(self):
        sql = Vacancy("1", "SQL", "Компания А", "Москва", "SQL", ("SQL", "Python"))
        experiment = Vacancy("2", "Эксперименты", "Компания Б", "Москва", "A/B-тесты", ("A/B-тесты",))
        mostly_sql = [{"topic": "SQL", "count": 4, "average": 9}]
        mostly_experiments = [
            {"topic": "SQL", "count": 2, "average": 10},
            {"topic": "A/B-тесты", "count": 5, "average": 8.5},
        ]
        first = rank_vacancies([sql, experiment], mostly_sql)[0]
        self.assertEqual(first.vacancy.id, "1")
        self.assertEqual({skill.name: skill.state for skill in first.matches}, {"SQL": "confirmed", "Python": "unmeasured"})
        self.assertEqual(rank_vacancies([sql, experiment], mostly_experiments)[0].vacancy.id, "2")

    def test_unknown_preferred_skill_does_not_lower_vacancy(self):
        with_preference = Vacancy(
            "1", "Аналитик", "Компания А", "Москва", "", ("SQL", "Python"),
            required_skills=("SQL",), preferred_skills=("Python",),
        )
        without_preference = Vacancy(
            "2", "Аналитик", "Компания Б", "Москва", "", ("SQL",), required_skills=("SQL",),
        )
        topics = [{"topic": "SQL", "count": 4, "average": 9}, {"topic": "Python", "count": 1, "average": 10}]
        ranked = rank_vacancies([with_preference, without_preference], topics)
        self.assertEqual([item.vacancy.id for item in ranked], ["1", "2"])
        self.assertIn("SQL - подтверждено тренировками, 9.0/10, ответов 4", vacancy_text(ranked[0]))
        self.assertIn("Будет плюсом\n• Python - мало данных, ответов 1 из 3", vacancy_text(ranked[0]))

    def test_known_gap_is_distinct_from_unknown_requirement(self):
        vacancy_a = Vacancy("1", "Аналитик", "Компания А", "", "", ("Статистика",), ("Статистика",))
        vacancy_b = Vacancy("2", "Аналитик", "Компания Б", "", "", ("Python",), ("Python",))
        vacancy_c = Vacancy("3", "Аналитик", "Компания В", "", "", ("SQL", "Excel"), ("SQL",), ("Excel",))
        topics = [
            {"topic": "Статистика", "count": 4, "average": 5},
            {"topic": "SQL", "count": 3, "average": 8},
        ]
        ranked = rank_vacancies([vacancy_a, vacancy_b, vacancy_c], topics)
        self.assertEqual([item.vacancy.id for item in ranked], ["3", "2", "1"])
        self.assertEqual(ranked[1].matches[0].state, "unmeasured")
        self.assertEqual(ranked[2].matches[0].state, "practice")
        self.assertEqual([item.vacancy.id for item in rank_vacancies([vacancy_a, vacancy_b, vacancy_c], [])], ["1", "2", "3"])

    def test_confirmed_preference_breaks_a_tie_on_required_skills(self):
        baseline = Vacancy("1", "Аналитик", "Компания А", "", "", ("SQL",), required_skills=("SQL",))
        with_preference = Vacancy(
            "2", "Аналитик", "Компания Б", "", "", ("SQL", "Python"),
            required_skills=("SQL",), preferred_skills=("Python",),
        )
        unknown_requirement = Vacancy(
            "3", "Аналитик", "Компания В", "", "", ("Excel", "SQL", "Python"),
            required_skills=("Excel",), preferred_skills=("SQL", "Python"),
        )
        topics = [{"topic": skill, "count": 3, "average": 9} for skill in ("SQL", "Python")]
        ranked = rank_vacancies([unknown_requirement, baseline, with_preference], topics)
        self.assertEqual([item.vacancy.id for item in ranked], ["2", "1", "3"])

    def test_ambiguous_priority_and_excluded_skill_are_not_required(self):
        priorities = description_skill_priorities([
            "Требования: SQL, Python будет плюсом",
            "Excel не требуется.",
            "Что предстоит делать: работать с Power BI.",
        ])
        self.assertEqual(priorities, {"SQL": "unspecified", "Python": "unspecified", "BI": "unspecified"})


class HeadHunterTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_filters_and_extracts_skills_from_current_details(self):
        requests = []

        def transport(request):
            requests.append(request)
            if request.url.path == "/vacancies":
                return httpx.Response(200, json={"items": [
                    {"id": "101", "name": "Product Analyst"},
                    {"id": "102", "name": "Senior Product Analyst"},
                    {"id": "103", "name": "Продуктовый аналитик", "archived": True},
                ]})
            return httpx.Response(200, json={
                "name": "Product Analyst",
                "description": "<h3>Требования:</h3><ul><li>Уверенный SQL</li><li>Python будет плюсом</li></ul>"
                               "<h3>Обязанности:</h3><p>Проводить A/B-тесты.</p>",
                "key_skills": [{"name": "PostgreSQL"}], "archived": False,
            })

        api = HeadHunter("test-token", "AnalystMock/1.0 (test@example.com)")
        await api.close()
        api.client = httpx.AsyncClient(base_url="https://api.hh.ru", transport=httpx.MockTransport(transport))
        try:
            vacancies = await api.search("1", True)
        finally:
            await api.close()
        self.assertEqual([request.url.path for request in requests], ["/vacancies", "/vacancies/101"])
        self.assertEqual(requests[0].url.params["work_format"], "REMOTE")
        self.assertEqual(requests[0].url.params["area"], "1")
        self.assertEqual(vacancies[0].skills, ("SQL", "A/B-тесты", "Python"))
        self.assertEqual(vacancies[0].required_skills, ("SQL",))
        self.assertEqual(vacancies[0].preferred_skills, ("Python",))
        self.assertIn("Проводить A/B-тесты.", vacancies[0].description)

    async def test_backend_search_keeps_only_relevant_titles_and_uses_backend_skills(self):
        requests = []
        titles = {
            "301": "Junior Backend-разработчик (Python/Django)",
            "302": "Senior Backend Developer",
            "303": "Product Analyst",
            "304": "Manual QA Engineer (Backend, Junior)",
            "305": "Python backend-разработчик (AI voice agents)",
            "306": "Инженер по тестированию Backend",
            "307": "Junior Backend Developer",
        }

        def transport(request):
            requests.append(request)
            if request.url.path == "/vacancies":
                return httpx.Response(200, json={"items": [
                    {"id": vacancy_id, "name": title} for vacancy_id, title in titles.items()
                ]})
            vacancy_id = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={
                "name": "Backend Test Automation Engineer" if vacancy_id == "307" else titles[vacancy_id],
                "description": (
                    "<h3>Требования:</h3><ul><li>Опыт работы с HTTP и REST API</li>"
                    "<li>Знание Go</li></ul><h3>Будет плюсом</h3><p>Docker</p>"
                ),
                "key_skills": [{"name": "PostgreSQL"}],
            })

        api = HeadHunter("test-token", "AnalystMock/1.0 (test@example.com)")
        await api.close()
        api.client = httpx.AsyncClient(base_url="https://api.hh.ru", transport=httpx.MockTransport(transport))
        try:
            vacancies = await api.search(None, False, role="backend")
        finally:
            await api.close()
        self.assertIn("backend", requests[0].url.params["text"])
        self.assertCountEqual(
            [request.url.path for request in requests],
            ["/vacancies", "/vacancies/301", "/vacancies/305", "/vacancies/307"],
        )
        self.assertEqual([vacancy.title for vacancy in vacancies], [titles["301"], titles["305"]])
        self.assertEqual(vacancies[0].required_skills, ("HTTP и API", "Go"))
        self.assertEqual(vacancies[0].preferred_skills, ("Docker",))
        ranked = rank_vacancies(vacancies, [
            {"topic": "HTTP и API", "count": 3, "average": 8},
            {"topic": "SQL", "count": 5, "average": 10},
        ])
        matches = {match.name: match.state for match in ranked[0].matches}
        self.assertEqual(matches["HTTP и API"], "confirmed")
        self.assertEqual(matches["Go"], "unmeasured")
        self.assertEqual(matches["PostgreSQL"], "unmeasured")
        self.assertNotIn("SQL", matches)

    async def test_manual_qa_search_matches_qa_skills_and_filters_other_roles(self):
        requests = []
        titles = {
            "401": "Manual QA Engineer (Backend, Junior)",
            "402": "Junior QA Automation Engineer",
            "403": "Backend Developer",
            "404": "Senior QA Engineer",
            "405": "Младший тестировщик ПО",
        }

        def transport(request):
            requests.append(request)
            vacancy_id = request.url.path.rsplit("/", 1)[-1]
            if request.url.path == "/vacancies":
                return httpx.Response(200, json={"items": [
                    {"id": item_id, "name": title} for item_id, title in titles.items()
                ]})
            return httpx.Response(200, json={
                "name": titles[vacancy_id],
                "description": (
                    "<h3>Требования</h3><ul><li>Техники тест-дизайна</li>"
                    "<li>Тестирование REST API</li><li>Оформление баг-репортов</li></ul>"
                    "<h3>Будет плюсом</h3><p>Postman</p>"
                ),
            })

        api = HeadHunter("test-token", "AnalystMock/1.0 (test@example.com)")
        await api.close()
        api.client = httpx.AsyncClient(base_url="https://api.hh.ru", transport=httpx.MockTransport(transport))
        try:
            vacancies = await api.search(None, False, role="qa")
        finally:
            await api.close()

        self.assertIn("manual qa", requests[0].url.params["text"])
        self.assertCountEqual(
            [request.url.path for request in requests], ["/vacancies", "/vacancies/401", "/vacancies/405"],
        )
        self.assertEqual([vacancy.title for vacancy in vacancies], [titles["401"], titles["405"]])
        self.assertEqual(vacancies[0].required_skills, ("Тест-дизайн", "Тестирование API", "Баг-репорты"))
        self.assertEqual(vacancies[0].preferred_skills, ("Postman",))
        ranked = rank_vacancies(vacancies, [{"topic": "Тестирование API", "count": 3, "average": 8}])
        matches = {match.name: match.state for match in ranked[0].matches}
        self.assertEqual(matches["Тестирование API"], "confirmed")
        self.assertEqual(matches["Postman"], "unmeasured")
