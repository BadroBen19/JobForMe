import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from ..models import Job
from ..network import SourceError
from ..geo import area
from ..text import clean, norm


@dataclass
class Batch:
    jobs: list[Job] = field(default_factory=list)
    inventory: set[str] = field(default_factory=set)
    complete: bool = False
    invalid: int = 0


def date_fr(value):
    if value:
        m = re.search(r"\b(\d\d/\d\d/\d{4})\b", value)
        if m:
            return datetime.strptime(m[1], "%d/%m/%Y").date()


def label(text, pattern):
    m = re.search(r"(?im)^\s*(?:" + pattern + r")\s*:\s*([^\n]+)", text)
    return m[1].strip() if m else None


def parse_item(item, feed, cfg):
    raw = item.findtext("description") or ""
    desc = clean(raw)
    title = clean(item.findtext("title"))
    url = item.findtext("link") or ""
    published = item.findtext("pubDate")
    company = feed.company or label(desc, "Employeur")
    workplace = label(desc, "Lieu de travail|Lieu|Localisation")
    contract = label(desc, "Contrat|Temps de travail")
    code = None
    locations = item.findall("./{*}locations/{*}location")
    for loc in locations:
        city = loc.findtext("{*}city") or loc.findtext("{*}name")
        postal = loc.findtext("{*}zip")
        if workplace is None or norm(city) in {norm(c) for c in cfg.cities}:
            workplace, code = city, postal
        if norm(city) in {norm(c) for c in cfg.cities}:
            break
    expiry = date_fr(label(desc, "Date de fin de candidature|Date limite de candidature"))
    return Job(
        source=feed.name,
        external_id=item.findtext("guid") or url,
        title=title,
        company=company,
        description=desc,
        full_description=feed.format in ("teamtailor", "talentsoft"),
        location=workplace,
        postal_code=code,
        contract=contract,
        expires=expiry,
        url=url,
        qualifications=label(desc, "Niveau d'études min. requis"),
        published=parsedate_to_datetime(published.strip()).astimezone(ZoneInfo("Europe/Paris")).date()
        if published
        else None,
    )


class FeedSource:
    def __init__(self, feed):
        self.spec = feed
        self.name = feed.name

    async def collect(self, net, cfg):
        batch = Batch()
        for page in range(cfg.max_source_pages):
            params = {"offset": 100 * page} if page else {}
            response = await net.fetch(
                self.spec.url, params=params, interval=self.spec.interval_seconds
            )
            if b"<!DOCTYPE" in response.content.upper() or b"<!ENTITY" in response.content.upper():
                raise SourceError("unsupported_xml")
            root = ET.fromstring(response.content)
            if root.tag != "rss" or root.find("channel") is None:
                raise SourceError("invalid_rss")
            items = root.findall("./channel/item")
            for item in items:
                try:
                    job = parse_item(item, self.spec, cfg)
                    batch.inventory.add(job.external_id)
                    # Nationwide feeds may list hundreds of unrelated cities.
                    if self.spec.format != "teamtailor" or area(job, cfg)[0]:
                        batch.jobs.append(job)
                except (ValueError, TypeError, OverflowError):
                    batch.invalid += 1
            if self.spec.format != "teamtailor":
                break
            if len(items) < 100:
                batch.complete = not batch.invalid
                break
        return batch
