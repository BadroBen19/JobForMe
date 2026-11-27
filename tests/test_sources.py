import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import UTC,datetime

import httpx
from studentjob.models import Feed
from studentjob.network import Network,Robots,Skipped,SourceError
from studentjob.sources.feeds import FeedSource
from studentjob.sources.structured import from_schema
from studentjob.sources.boards import Adzuna,FranceTravail,Jooble,Inbox
from tests.common import settings


class FeedTests(unittest.IsolatedAsyncioTestCase):
    def test_robot_rules(self):
        p=Robots("User-agent: *\nDisallow: /\nUser-agent: StudentJobAgent\nAllow: /jobs\nDisallow: /jobs/*/private$\nCrawl-delay: 5")
        self.assertTrue(p.allows("https://example.invalid/jobs.rss"))
        self.assertFalse(p.allows("https://example.invalid/jobs/a/private"))
        self.assertTrue(p.allows("https://example.invalid/cv"))
        self.assertEqual(p.delay,5)
        self.assertFalse(Robots("User-agent: *\nDisallow: /").allows("https://example.invalid/jobs"))

    async def test_denied_does_not_fetch(self):
        requests=[]
        def handler(req):
            requests.append(req.url.path)
            return httpx.Response(200,text="User-agent: *\nDisallow: /")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(SourceError):
                await Network(client).fetch("https://example.invalid/jobs.rss")
        self.assertEqual(requests,["/robots.txt"])

    async def test_feed_fields_and_isolation(self):
        xml="""<rss xmlns:l="https://teamtailor.com/locations"><channel><item>
        <title>Caissier</title><guid>123</guid><description>&lt;p&gt;CDI étudiant&lt;/p&gt;</description>
        <link>https://example.invalid/a</link><pubDate>Fri, 27 Nov 2026 07:00:00 +0100</pubDate>
        <l:locations><l:location><l:city>Lyon</l:city><l:zip>69001</l:zip></l:location></l:locations>
        </item><item><title>Malformed</title></item></channel></rss>"""
        class Net:
            async def fetch(self,*args,**kwargs):
                return httpx.Response(200,text=xml)
        feed=Feed(name="demo",format="teamtailor",company="Fixture",url="https://example.invalid/jobs.rss")
        batch=await FeedSource(feed).collect(Net(),settings())
        self.assertEqual((len(batch.jobs),batch.invalid,batch.complete),(1,1,False))
        self.assertEqual(batch.jobs[0].postal_code,"69001")

    async def test_xml_entities_refused(self):
        class Net:
            async def fetch(self,*a,**kw):
                return httpx.Response(200,text="<!DOCTYPE rss><rss/>")
        s=FeedSource(Feed(name="demo",format="summary",url="https://example.invalid/jobs.rss"))
        with self.assertRaises(SourceError):
            await s.collect(Net(),settings())

    async def test_api_mappings(self):
        class Net:
            async def fetch(self,url,**kwargs):
                assert kwargs.get("robots") is False, url
                if "access_token" in url:
                    return httpx.Response(200,json={"access_token":"test-only"})
                if "francetravail.io" in url:
                    data={"resultats":[{"id":"test","intitule":"Agent","description":"Travail le week-end",
                         "lieuTravail":{"libelle":"Lyon","codePostal":"69003"},"typeContrat":"CDD",
                         "dureeTravailLibelle":"15h/semaine","salaire":{"libelle":"12 €/h"}}]}
                elif "adzuna" in url:
                    data={"results":[{"id":1,"title":"Agent","description":"Extrait","redirect_url":"https://example.invalid/a"}]}
                else:
                    data={"jobs":[{"id":2,"title":"Agent","snippet":"Extrait","updated":"2026-11-25",
                                   "location":"Lyon","link":"https://example.invalid/b"}]}
                return httpx.Response(200,json=data)
        cfg=settings(max_source_pages=1)
        names=["FT_CLIENT_ID","FT_CLIENT_SECRET","ADZUNA_APP_ID","ADZUNA_APP_KEY","JOOBLE_API_KEY"]
        with patch.dict("os.environ",{n:"fixture" for n in names}):
            for adapter,full in [(FranceTravail(),True),(Adzuna(),False),(Jooble(),False)]:
                batch=await adapter.collect(Net(),cfg)
                self.assertTrue(batch.jobs)
                self.assertEqual(batch.jobs[0].full_description,full)
                if adapter.name=="jooble":
                    self.assertIsNone(batch.jobs[0].published)
                if adapter.name=="france-travail":
                    self.assertEqual(batch.jobs[0].weekly_hours,15)

    async def test_missing_keys_skip_without_network(self):
        class Net:
            async def fetch(self,*a,**kw):
                raise AssertionError("no request without credentials")
        with patch.dict("os.environ",{},clear=True):
            for adapter in (FranceTravail(),Adzuna(),Jooble()):
                with self.assertRaises(Skipped):
                    await adapter.collect(Net(),settings(queries=["vendeur"]))

    async def test_api_hosts_bypass_crawler_rules(self):
        paths=[]
        def handler(req):
            paths.append(req.url.path)
            return httpx.Response(200,json={})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await Network(client).fetch("https://api.example.invalid/v1/search",robots=False)
        self.assertEqual(paths,["/v1/search"])

    async def test_bookmarklet_selection_export(self):
        data={"@type":"JobPosting","title":"Vendeur week-end - Indeed","description":"Vendeur le samedi et le dimanche",
              "jobLocation":{"address":{"addressLocality":"Lyon"}},"url":"https://fr.indeed.invalid/viewjob?jk=1",
              "identifier":"https://fr.indeed.invalid/viewjob?jk=1"}
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp)/"offre-1.json").write_text(json.dumps(data))
            batch=await Inbox(Path(temp)).collect(None,settings())
        self.assertEqual((batch.invalid,batch.jobs[0].location,batch.jobs[0].source),(0,"Lyon","inbox/schema-org"))

    async def test_structured_export(self):
        data={"@type":"JobPosting","identifier":{"value":"test"},"title":"Vente","description":"<p>Accueil</p>",
              "hiringOrganization":{"name":"Test"},"jobLocation":{"address":{"addressLocality":"Bron","postalCode":"69500"}},
              "employmentType":"PART_TIME","url":"https://example.invalid/1","validThrough":"2026-12-25",
              "baseSalary":{"currency":"EUR","value":{"value":13,"unitText":"HOUR"}}}
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            (folder/"a.json").write_text(json.dumps(data))
            (folder/"b.json").write_text("invalid")
            batch=await Inbox(folder).collect(None,settings())
        self.assertEqual(batch.invalid,1)
        self.assertEqual(batch.jobs[0].salary,"13 EUR HOUR")
