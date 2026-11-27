"""Indeed and HelloWork search pages read with Scrapling, for a personal job search.

Low volume by design: a few result pages per query, one request every few seconds per
site, and the full ad is opened only for new, in-area, part-time offers (capped per run).
Offers already stored with their full description are refreshed from the result page.
"""

import asyncio
import json
import logging
import random
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ..geo import area, commune
from ..models import Job
from ..network import SourceError, Skipped
from ..scoring import SENIOR
from ..text import clean, norm
from .feeds import Batch
from .structured import from_schema

PARIS = ZoneInfo("Europe/Paris")


def embedded(html, marker):
    """Decode the JSON value that follows `marker` in a page script."""
    i = html.find(marker)
    if i < 0:
        return None
    start = html.find("{", i + len(marker))
    try:
        return json.JSONDecoder().raw_decode(html, start)[0]
    except ValueError:
        return None


def posting(page, source, url, external_id, contract=None):
    """Read the schema.org JobPosting of an offer page into a Job, or raise SourceError."""
    for script in page.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                item = dict(item, url=url)
                if isinstance(item.get("jobLocation"), list):
                    item["jobLocation"] = item["jobLocation"][0] if item["jobLocation"] else {}
                if isinstance(item.get("hiringOrganization"), str):
                    item["hiringOrganization"] = {"name": item["hiringOrganization"]}
                full = from_schema(item, source, datetime.now(UTC))
                kinds = item.get("employmentType") or ""
                kinds = " ".join(kinds) if isinstance(kinds, list) else str(kinds)
                extra = [contract, "temps partiel" if "PART_TIME" in kinds else None,
                         "temps plein" if "FULL_TIME" in kinds else None]
                merged = ", ".join(dict.fromkeys(x for x in extra if x))
                return full.model_copy(update={"external_id": external_id, "contract": merged or full.contract})
    raise SourceError("blocked")


def rotation(cfg, now=None):
    """Keywords for this run. Frequent runs take turns through the list instead of repeating
    every search, so each site sees a few requests per run while every keyword stays fresh."""
    queries = cfg.scrape_queries
    n = min(cfg.scrape_queries_per_run or len(queries), len(queries))
    slot = int((now if now is not None else datetime.now(UTC).timestamp()) // 1800)
    start = (slot * n) % len(queries)
    return [queries[(start + i) % len(queries)] for i in range(n)]


def full_time(job):
    return bool(re.search(r"\b(?:temps plein|temps complet|full time|stage|alternance)\b", norm(job.contract)))


class Scraper:
    name = ""
    interval = 5.0

    def __init__(self):
        self.previous = {}
        self.last = 0.0
        self.closed = set()  # offers whose page must not be opened (robots.txt)

    async def get(self, url, params=None):
        try:
            from scrapling.fetchers import AsyncFetcher
        except ImportError as exc:
            raise Skipped("scrapling_not_installed") from exc
        logging.getLogger("scrapling").setLevel(logging.WARNING)
        loop = asyncio.get_running_loop()
        wait = self.last + self.interval + random.uniform(0, 2) - loop.time()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            page = await AsyncFetcher.get(
                url, params=params, impersonate="chrome", stealthy_headers=True, timeout=30, retries=1
            )
        except Exception as exc:
            raise SourceError("unreachable") from exc
        finally:
            self.last = loop.time()
        if page.status in (403, 429):
            raise SourceError("blocked")
        if page.status != 200:
            raise SourceError(f"http_{page.status}")
        return page

    def keep(self, job, cfg):
        """Worth storing: not obviously out of area, not a supervisory role."""
        if SENIOR.search(norm(job.title)):
            return False
        # The commune table only covers the Rhône: anything outside département 69 is out.
        if job.postal_code and not job.postal_code.startswith("69"):
            return False
        if commune(job.location, job.postal_code):
            return area(job, cfg)[0]
        return True

    async def finish(self, cards, cfg, batch):
        opened = 0
        for key, job in cards.items():
            if not self.keep(job, cfg):
                continue
            prev = self.previous.get(key)
            if prev and prev.full_description:
                job = prev.model_copy(update={"collected": datetime.now(UTC), "removed": False})
            elif opened < cfg.scrape_details_per_run and not full_time(job) and key not in self.closed:
                try:
                    job = await self.detail(job)
                except SourceError as exc:
                    if str(exc) == "blocked":
                        cfg = cfg.model_copy(update={"scrape_details_per_run": 0})
                except (ValueError, KeyError, TypeError):
                    batch.invalid += 1
                opened += 1
            # Stored even if the full ad turns out to be out of area: scoring rejects it, and it
            # is refreshed from the store next time instead of being reopened every run.
            batch.jobs.append(job)
        return batch


class Indeed(Scraper):
    name = "indeed"
    base = "https://fr.indeed.com"

    async def collect(self, net, cfg):
        batch = Batch()
        cards = {}
        radius = min((0, 5, 10, 15, 25, 35, 50), key=lambda r: abs(r - cfg.radius_km))
        for q in rotation(cfg):
            for page in range(cfg.max_source_pages):
                res = await self.get(
                    self.base + "/jobs",
                    {"q": q, "l": "Lyon (69)", "radius": radius, "sort": "date", "fromage": 14, "start": page * 10},
                )
                data = embedded(res.body.decode("utf-8", "replace"), 'providerData["mosaic-provider-jobcards"]')
                if data is None:
                    if not cards:
                        raise SourceError("blocked_or_layout_changed")
                    break
                rows = data["metaData"]["mosaicProviderJobCardsModel"]["results"]
                for r in rows:
                    try:
                        job = self.card(r)
                        cards.setdefault(job.external_id, job)
                    except (ValueError, KeyError, TypeError):
                        batch.invalid += 1
                if len(rows) < 10:
                    break
        return await self.finish(cards, cfg, batch)

    def card(self, r):
        attrs = {a.get("label"): [x["label"] for x in a.get("attributes", [])] for a in r.get("taxonomyAttributes", [])}
        published = None
        if r.get("pubDate"):
            published = datetime.fromtimestamp(r["pubDate"] / 1000, PARIS).date()
        return Job(
            source=self.name,
            external_id=r["jobkey"],
            title=clean(r["title"]),
            company=r.get("company") or None,
            description=clean(r.get("snippet")) or clean(r["title"]),
            full_description=False,
            location=r.get("jobLocationCity") or r.get("formattedLocation"),
            postal_code=r.get("jobLocationPostal") or None,
            contract=", ".join(attrs.get("job-types-cc") or attrs.get("job-types") or []) or None,
            working_days=", ".join(attrs.get("schedules") or []) or None,
            salary=(r.get("salarySnippet") or {}).get("text") or None,
            published=published,
            url=f"{self.base}/viewjob?jk={r['jobkey']}",
        )

    async def detail(self, job):
        res = await self.get(self.base + "/viewjob", {"jk": job.external_id})
        html = res.body.decode("utf-8", "replace")
        i = html.find('"sanitizedJobDescription":')
        if i < 0:
            raise SourceError("blocked")
        text = json.JSONDecoder().raw_decode(html, i + len('"sanitizedJobDescription":'))[0]
        details = embedded(html, '"jobDetailsSection":') or {}
        types = [t["label"] for t in details.get("jobTypes") or [] if t.get("label")]
        shifts = [t["label"] for t in details.get("shiftsAndSchedule") or [] if t.get("label")]
        return job.model_copy(
            update={
                "description": clean(text) or job.description,
                "full_description": bool(clean(text)),
                "contract": ", ".join(types) or job.contract,
                "working_days": ", ".join(shifts) or job.working_days,
                "collected": datetime.now(UTC),
            }
        )


LABEL = re.compile(
    r"^Voir offre de (?P<title>.+) à (?P<place>[^,]+?)(?: - (?P<dept>\d[\dAB]))?, chez (?P<company>[^,]+)"
    r"(?:, super recruteur)?(?:, pour un (?P<contract>[^,]+))?(?P<rest>.*)$"
)


class HelloWork(Scraper):
    name = "hellowork"
    base = "https://www.hellowork.com"

    async def collect(self, net, cfg):
        batch = Batch()
        cards = {}
        for q in rotation(cfg):
            for page in range(1, cfg.max_source_pages + 1):
                res = await self.get(
                    self.base + "/fr-fr/emploi/recherche.html",
                    {"k": q, "l": "Lyon", "ctt": "pt", "d": "w", "p": page},
                )
                links = res.css('a[data-cy="offerTitle"]')
                for a in links:
                    try:
                        job = self.card(a.attrib)
                        if job:
                            cards.setdefault(job.external_id, job)
                    except (ValueError, KeyError, TypeError):
                        batch.invalid += 1
                if len(links) < 30:
                    break
        return await self.finish(cards, cfg, batch)

    def card(self, attrs):
        ref = re.search(r"/fr-fr/emplois/(\d+)\.html", attrs["href"])[1]
        label = attrs.get("aria-label", "")
        m = LABEL.match(label)
        if m and m["dept"] and m["dept"] != "69":
            return None
        rest = m["rest"] if m else ""
        contract = ", ".join(
            filter(None, [m and m["contract"], "temps partiel" if "temps partiel" in rest else None,
                          "temps plein" if "temps plein" in rest else None])
        )
        return Job(
            source=self.name,
            external_id=ref,
            title=clean(m["title"] if m else attrs.get("title") or label),
            company=m["company"].strip() if m else None,
            description=clean(label) or ref,
            full_description=False,
            location=m["place"].strip() if m else None,
            contract=contract or None,
            salary=(re.search(r"salaire de ([^,]+)", rest) or [None, None])[1],
            url=f"{self.base}/fr-fr/emplois/{ref}.html",
        )

    async def detail(self, job):
        return posting(await self.get(job.url), self.name, job.url, job.external_id, job.contract)


class JobToday(Scraper):
    """Part-time offers around Lyon; the result page embeds its data, offer pages carry JSON-LD."""

    name = "jobtoday"
    base = "https://jobtoday.com"

    async def collect(self, net, cfg):
        batch = Batch()
        cards = {}
        for page in range(1, cfg.max_source_pages + 1):
            # Native offers only: the rest are reposts from other boards (mostly unrelated full-time
            # roles) whose JobToday pages are disallowed to robots anyway.
            params = {"employmentTypes": "PART_TIME", "showOnlyNativeJobs": "true"} | ({"page": page} if page > 1 else {})
            try:
                res = await self.get(self.base + "/fr/emplois/lyon", params)
            except SourceError as exc:
                if str(exc) == "http_410":  # JobToday answers "410 Gone" when nothing matches
                    break
                raise
            html = res.body.decode("utf-8", "replace")
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
            if not m:
                if not cards:
                    raise SourceError("blocked_or_layout_changed")
                break
            props = json.loads(m[1])["props"]["pageProps"]
            for section in props["feed"]["sections"]:
                for item in section.get("items") or []:
                    try:
                        job = self.card(item["payload"])
                        if job:
                            cards.setdefault(job.external_id, job)
                    except (ValueError, KeyError, TypeError):
                        batch.invalid += 1
            if not (props.get("pagination") or {}).get("hasNext"):
                break
        return await self.finish(cards, cfg, batch)

    def card(self, r):
        if r.get("employmentType") == "FULL_TIME":
            return None
        external = bool(r.get("isExternalJob"))
        url = r.get("externalUrl") if external else r.get("canonicalUrl")
        if not url:
            return None
        if url.startswith("/"):
            url = self.base + url
        if external:
            self.closed.add(r["key"])  # JobToday's /_ext_/ pages are disallowed to robots
        pay = r.get("salary") or {}
        salary = None
        if pay.get("from"):
            unit = {"HOURLY": "€ / heure", "MONTHLY": "€ / mois"}.get(pay.get("period"), "€")
            salary = f"{pay['from']:g}" + (f"–{pay['to']:g}" if pay.get("to") else "") + " " + unit
        age = r.get("postedSecondsAgo")
        published = (datetime.now(PARIS) - timedelta(seconds=age)).date() if isinstance(age, (int, float)) else None
        return Job(
            source=self.name,
            external_id=r["key"][:200],
            title=clean(r["role"]),
            company=r.get("companyName") or None,
            description=clean(r.get("description")) or clean(r["role"]),
            full_description=False,
            location=((r.get("addressInfo") or {}).get("display") or {}).get("city"),
            contract="temps partiel" if r.get("employmentType") == "PART_TIME" else None,
            salary=salary,
            experience="Sans expérience" if r.get("experienceNotRequired") else None,
            published=published,
            url=url,
        )

    async def detail(self, job):
        return posting(await self.get(job.url), self.name, job.url, job.external_id, job.contract)


# Paid surveys, candidate pools, generic brand pages and jobs abroad are adverts, not vacancies.
STUDENTJOB_NOISE = re.compile(
    r"sondage|panel|enquete|questionnaire|paneliste|pool-de-candidats|a-la-recherche-d-un-job|"
    r"a-l-etranger|station-de-ski|travail-a-domicile|gagne[rz]?-de-l-argent|region-parisienne"
)


class StudentJob(Scraper):
    """The public "job étudiant Lyon" page (search URLs are excluded by robots.txt)."""

    name = "studentjob"
    base = "https://www.studentjob.fr"

    async def collect(self, net, cfg):
        batch = Batch()
        cards = {}
        res = await self.get(self.base + "/job-etudiant/lyon")
        for href in dict.fromkeys(re.findall(r'href="(/offre/(\d+)-([a-z0-9-]+))"', res.body.decode("utf-8", "replace"))):
            path, ref, slug = href
            if STUDENTJOB_NOISE.search(slug):
                continue
            title = slug.replace("-", " ")
            cards[ref] = Job(source=self.name, external_id=ref, title=title[:1].upper() + title[1:],
                             description=title, full_description=False, url=self.base + path)
        if not cards and "/offre/" not in res.body.decode("utf-8", "replace"):
            raise SourceError("blocked_or_layout_changed")
        return await self.finish(cards, cfg, batch)

    async def detail(self, job):
        return posting(await self.get(job.url), self.name, job.url, job.external_id)
