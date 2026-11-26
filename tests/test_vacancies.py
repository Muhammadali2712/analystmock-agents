import unittest

import httpx

from analystmock.vacancies import HeadHunter, Vacancy, rank_vacancies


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
        self.assertEqual((first.vacancy.id, first.strengths, first.unmeasured), ("1", ("SQL",), ("Python",)))
        self.assertEqual(rank_vacancies([sql, experiment], mostly_experiments)[0].vacancy.id, "2")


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
                "name": "Product Analyst", "description": "<p>Проводить A/B-тесты.</p>",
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
        self.assertEqual(vacancies[0].skills, ("SQL", "A/B-тесты"))
        self.assertEqual(vacancies[0].description, "Проводить A/B-тесты.")
