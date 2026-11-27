"""Synthetic Indeed / HelloWork pages; no request leaves the test."""
import json
import unittest
from datetime import UTC, datetime, timedelta

from studentjob.network import SourceError
from studentjob.sources.scraped import HelloWork, Indeed
from tests.common import job, settings


class Element:
    def __init__(self, attrib=None, text=""):
        self.attrib = attrib or {}
        self.text = text


class Page:
    def __init__(self, html="", elements=None):
        self.body = html.encode()
        self.elements = elements or {}

    def css(self, selector):
        return self.elements.get(selector, [])


def card(jk, title, city="Lyon 3e", postal="69003"):
    return {"jobkey": jk, "title": title, "company": "Enseigne", "jobLocationCity": city,
            "jobLocationPostal": postal, "snippet": "<li>Extrait</li>", "pubDate": 1795672800000,
            "taxonomyAttributes": [{"label": "job-types-cc", "attributes": [{"label": "Temps partiel"}, {"label": "CDI"}]},
                                   {"label": "schedules", "attributes": [{"label": "Tous les week-ends"}]}]}


def search_page(cards):
    data = {"metaData": {"mosaicProviderJobCardsModel": {"results": cards}}}
    return Page('<script>window.mosaic.providerData["mosaic-provider-jobcards"]=' + json.dumps(data) + ";\n</script>")


def view_page(text):
    return Page('<script>window._initialData={"x":1,"sanitizedJobDescription":' + json.dumps(text)
                + ',"jobDetailsSection":{"jobTypes":[{"label":"CDI"},{"label":"Temps partiel"}],'
                  '"shiftsAndSchedule":[{"label":"Week-end uniquement"}]}};\n</script>')


class FakeIndeed(Indeed):
    def __init__(self, pages):
        super().__init__()
        self.pages = pages
        self.requested = []

    async def get(self, url, params=None):
        key = params.get("jk") if params and "jk" in params else "search"
        self.requested.append(key)
        page = self.pages[key]
        if isinstance(page, Exception):
            raise page
        return page


class IndeedTests(unittest.IsolatedAsyncioTestCase):
    def cfg(self, **kw):
        return settings(scrape_queries=["étudiant"], max_source_pages=1, **kw)

    async def test_cards_details_and_filters(self):
        pages = {
            "search": search_page([card("a1", "Vendeur week-end étudiant"), card("b2", "Chef de rayon"),
                                   card("c3", "Équipier", city="Marseille", postal="13001")]),
            "a1": view_page("<p>CDI étudiant 15 h par semaine, exclusivement le week-end.</p>"),
        }
        s = FakeIndeed(pages)
        batch = await s.collect(None, self.cfg())
        self.assertEqual([j.external_id for j in batch.jobs], ["a1"])  # senior role and Marseille dropped
        j = batch.jobs[0]
        self.assertTrue(j.full_description)
        self.assertIn("exclusivement le week-end", j.description)
        self.assertEqual((j.location, j.postal_code, j.url), ("Lyon 3e", "69003", "https://fr.indeed.com/viewjob?jk=a1"))
        self.assertEqual(s.requested, ["search", "a1"])

    async def test_known_offers_are_not_reopened(self):
        old = job(source="indeed", external_id="a1", full_description=True,
                  collected=datetime.now(UTC) - timedelta(days=2))
        s = FakeIndeed({"search": search_page([card("a1", "Vendeur week-end étudiant")])})
        s.previous = {"a1": old}
        batch = await s.collect(None, self.cfg())
        self.assertEqual(s.requested, ["search"])
        self.assertEqual(batch.jobs[0].description, old.description)
        self.assertGreater(batch.jobs[0].collected, old.collected)

    async def test_blocked_detail_keeps_snippet_and_stops_opening(self):
        pages = {"search": search_page([card("a1", "Vendeur"), card("b2", "Caissier")]),
                 "a1": SourceError("blocked"), "b2": view_page("<p>Texte</p>")}
        s = FakeIndeed(pages)
        batch = await s.collect(None, self.cfg())
        self.assertEqual(s.requested, ["search", "a1"])
        self.assertEqual([j.full_description for j in batch.jobs], [False, False])

    async def test_challenge_page_is_reported(self):
        s = FakeIndeed({"search": Page("<html>Vérification de sécurité</html>")})
        with self.assertRaises(SourceError):
            await s.collect(None, self.cfg())


class FakeHelloWork(HelloWork):
    def __init__(self, pages):
        super().__init__()
        self.pages = pages
        self.requested = []

    async def get(self, url, params=None):
        self.requested.append(url.rsplit("/", 1)[-1])
        return self.pages[url.rsplit("/", 1)[-1]]


class HelloWorkTests(unittest.IsolatedAsyncioTestCase):
    async def test_card_label_and_json_ld(self):
        links = [
            Element({"href": "/fr-fr/emplois/111.html", "aria-label":
                     "Voir offre de Équipier Polyvalent à Temps Partiel H/F à Lyon 8e - 69, chez Enseigne, "
                     "pour un CDI, avec un salaire de 12,31 € / heure, en temps partiel"}),
            Element({"href": "/fr-fr/emplois/222.html", "aria-label":
                     "Voir offre de Vendeur H/F à Saint-Étienne - 42, chez Autre, pour un CDI, en temps partiel"}),
        ]
        posting = {"@type": "JobPosting", "title": "Équipier Polyvalent H/F", "description": "<p>Samedi et dimanche, 14 h/semaine</p>",
                   "hiringOrganization": {"name": "Enseigne"}, "employmentType": ["PART_TIME"],
                   "jobLocation": {"address": {"addressLocality": "Lyon 8e", "postalCode": "69008"}},
                   "datePosted": "2026-11-20"}
        pages = {"recherche.html": Page(elements={'a[data-cy="offerTitle"]': links}),
                 "111.html": Page(elements={'script[type="application/ld+json"]': [Element(text=json.dumps(posting))]})}
        s = FakeHelloWork(pages)
        batch = await s.collect(None, settings(scrape_queries=["étudiant"], max_source_pages=1))
        self.assertEqual(s.requested, ["recherche.html", "111.html"])  # Saint-Étienne never opened
        j, = batch.jobs
        self.assertEqual((j.source, j.external_id, j.postal_code), ("hellowork", "111", "69008"))
        self.assertTrue(j.full_description)
        self.assertEqual(j.url, "https://www.hellowork.com/fr-fr/emplois/111.html")
        self.assertIn("CDI", j.contract)




class JobTodayTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_external_and_full_time(self):
        from studentjob.sources.scraped import JobToday
        items = [
            {"payload": {"key": "AAA111", "role": "Équipier week-end (H/F)", "companyName": "Resto", "employmentType": "PART_TIME",
                         "isExternalJob": False, "canonicalUrl": "/fr/emploi/equipier-AAA111", "postedSecondsAgo": 3600,
                         "salary": {"from": 12.5, "period": "HOURLY"}, "addressInfo": {"display": {"city": "Lyon"}}}},
            {"payload": {"key": "ext999", "role": "Vendeur", "companyName": "Ailleurs", "employmentType": "PART_TIME",
                         "isExternalJob": True, "externalUrl": "https://employer.invalid/offre/9", "addressInfo": {"display": {"city": "Lyon"}}}},
            {"payload": {"key": "FT1", "role": "Manager", "employmentType": "FULL_TIME", "canonicalUrl": "/fr/emploi/x-FT1"}},
        ]
        data = {"props": {"pageProps": {"feed": {"sections": [{"type": "items", "items": items}]}, "pagination": {"hasNext": False}}}}
        posting_ld = {"@type": "JobPosting", "title": "Équipier week-end", "description": "<p>Samedi et dimanche</p>",
                      "employmentType": "PART_TIME", "jobLocation": {"address": {"addressLocality": "Lyon", "postalCode": "69003"}}}
        pages = {"lyon": Page('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + "</script>"),
                 "equipier-AAA111": Page(elements={'script[type="application/ld+json"]': [Element(text=json.dumps(posting_ld))]})}
        requested = []

        class Fake(JobToday):
            async def get(self, url, params=None):
                requested.append(url.rsplit("/", 1)[-1])
                return pages[url.rsplit("/", 1)[-1]]

        s = Fake()
        batch = await s.collect(None, settings(max_source_pages=1))
        self.assertEqual(requested, ["lyon", "equipier-AAA111"])  # reposted offer never opened
        by_id = {j.external_id: j for j in batch.jobs}
        self.assertEqual(set(by_id), {"AAA111", "ext999"})
        self.assertTrue(by_id["AAA111"].full_description)
        self.assertEqual(by_id["ext999"].url, "https://employer.invalid/offre/9")
        self.assertFalse(by_id["ext999"].full_description)


class StudentJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_adverts_are_skipped(self):
        from studentjob.sources.scraped import StudentJob
        html = ('<a href="/offre/111-vendeur-week-end-lyon">x</a><a href="/offre/222-gagnez-de-l-argent-avec-des-sondages">y</a>'
                '<a href="/offre/333-a-la-recherche-d-un-job-a-nike">z</a>')
        ld = {"@type": "JobPosting", "title": "Vendeur week-end", "description": "<p>Samedi</p>", "identifier": {"value": "3"},
              "jobLocation": [{"address": {"addressLocality": "Lyon", "postalCode": "69002"}}]}
        pages = {"lyon": Page(html), "111-vendeur-week-end-lyon": Page(elements={'script[type="application/ld+json"]': [Element(text=json.dumps(ld))]})}
        requested = []

        class Fake(StudentJob):
            async def get(self, url, params=None):
                requested.append(url.rsplit("/", 1)[-1])
                return pages[url.rsplit("/", 1)[-1]]

        batch = await Fake().collect(None, settings())
        self.assertEqual(requested, ["lyon", "111-vendeur-week-end-lyon"])
        j, = batch.jobs
        self.assertEqual((j.external_id, j.postal_code, j.full_description), ("111", "69002", True))


class Rotation(unittest.TestCase):
    def test_each_keyword_comes_back_every_two_hours(self):
        from studentjob.sources.scraped import rotation
        cfg = settings(scrape_queries=["a", "b", "c", "d"], scrape_queries_per_run=1)
        runs = [rotation(cfg, now=i * 1800) for i in range(8)]
        self.assertEqual(runs, [["a"], ["b"], ["c"], ["d"], ["a"], ["b"], ["c"], ["d"]])
        self.assertEqual(rotation(settings(scrape_queries=["a", "b"], scrape_queries_per_run=0), now=0), ["a", "b"])
