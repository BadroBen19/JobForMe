import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..models import Job
import re

from ..network import Skipped
from ..text import clean
from .feeds import Batch
from .structured import from_schema


def secret(name):
    if not (v := os.environ.get(name)):
        raise Skipped("credentials_missing")
    return v


def day(value):
    return date.fromisoformat(value[:10]) if value else None


def queries(cfg):
    # Always run an unrestricted local search; rotate the targeted vocabulary.
    terms = [x for x in cfg.queries if x]
    now = datetime.now(ZoneInfo("Europe/Paris"))
    turn = now.toordinal() * 2 + int(now.hour >= 12)
    return ["", terms[turn % len(terms)]] if terms else [""]


class Adzuna:
    name = "adzuna"

    async def collect(self, net, cfg):
        batch = Batch()
        for q in queries(cfg):
            for page in range(1, cfg.max_source_pages + 1):
                params = {
                    "app_id": secret("ADZUNA_APP_ID"),
                    "app_key": secret("ADZUNA_APP_KEY"),
                    "where": "Lyon",
                    "distance": int(cfg.radius_km),
                    "results_per_page": 30,
                    "sort_by": "date",
                }
                if q:
                    params["what"] = q
                data = (
                    await net.fetch(
                        f"https://api.adzuna.com/v1/api/jobs/fr/search/{page}",
                        params=params,
                        interval=3,
                        robots=False,
                    )
                ).json()
                for row in data["results"]:
                    try:
                        batch.jobs.append(
                            Job(
                                source=self.name,
                                external_id=str(row["id"]),
                                title=clean(row["title"]),
                                company=row.get("company", {}).get("display_name"),
                                description=clean(row["description"]),
                                full_description=False,
                                location=row.get("location", {}).get("display_name"),
                                latitude=row.get("latitude"),
                                longitude=row.get("longitude"),
                                contract=" ".join(
                                    filter(None, [row.get("contract_type"), row.get("contract_time")])
                                )
                                or None,
                                published=day(row.get("created")),
                                url=row["redirect_url"],
                            )
                        )
                    except (ValueError, TypeError, KeyError):
                        batch.invalid += 1
                if len(data["results"]) < 30:
                    break
        return batch


class Jooble:
    name = "jooble"

    async def collect(self, net, cfg):
        batch = Batch()
        for q in filter(None, queries(cfg)):
            for page in range(1, cfg.max_source_pages + 1):
                radius = min((0, 4, 8, 16, 26, 40, 80), key=lambda r: abs(r - cfg.radius_km))
                rows = (
                    await net.fetch(
                        "https://jooble.org/api/" + secret("JOOBLE_API_KEY"),
                        method="POST",
                        interval=3,
                        robots=False,
                        json={
                            "keywords": q,
                            "location": "Lyon",
                            "radius": str(radius),
                            "page": str(page),
                        },
                    )
                ).json()["jobs"]
                for row in rows:
                    try:
                        batch.jobs.append(
                            Job(
                                source=self.name,
                                external_id=str(row["id"]),
                                title=clean(row["title"]),
                                company=row.get("company") or None,
                                description=clean(row["snippet"]),
                                full_description=False,
                                location=row.get("location"),
                                contract=row.get("type"),
                                salary=row.get("salary") or None,
                                url=row["link"],
                            )
                        )
                    except (ValueError, TypeError, KeyError):
                        batch.invalid += 1
                if not rows:
                    break
        return batch


class FranceTravail:
    name = "france-travail"

    async def collect(self, net, cfg):
        token = (
            await net.fetch(
                "https://entreprise.francetravail.fr/connexion/oauth2/access_token",
                method="POST",
                robots=False,
                params={"realm": "/partenaire"},
                data={
                    "grant_type": "client_credentials",
                    "client_id": secret("FT_CLIENT_ID"),
                    "client_secret": secret("FT_CLIENT_SECRET"),
                    "scope": "api_offresdemploiv2 o2dsoffre",
                },
            )
        ).json()["access_token"]
        batch = Batch()
        for q in queries(cfg):
            for page in range(cfg.max_source_pages):
                params = {
                    "commune": "69123",
                    "distance": round(cfg.radius_km),
                    "range": f"{page * 50}-{page * 50 + 49}",
                    # Student and weekend jobs are part-time by definition.
                    "tempsPlein": "false",
                }
                if q:
                    params["motsCles"] = q
                res = await net.fetch(
                    "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search",
                    params=params,
                    headers={"Authorization": "Bearer " + token},
                    robots=False,
                )
                rows = [] if res.status_code == 204 else res.json()["resultats"]
                for row in rows:
                    try:
                        place = row.get("lieuTravail") or {}
                        company = (row.get("entreprise") or {}).get("nom")
                        ref = row["id"]
                        # dureeTravailLibelle states the weekly duration, e.g. "15H00 Travail le week-end".
                        weekly = re.match(r"\s*(\d{1,2})\s*H\s*(\d{2})?", row.get("dureeTravailLibelle") or "", re.I)
                        batch.jobs.append(
                            Job(
                                source=self.name,
                                external_id=ref,
                                title=clean(row["intitule"]),
                                description=clean(row["description"]),
                                full_description=True,
                                company=company,
                                location=place.get("libelle"),
                                postal_code=place.get("codePostal"),
                                latitude=place.get("latitude"),
                                longitude=place.get("longitude"),
                                contract=" ".join(
                                    filter(
                                        None,
                                        [
                                            row.get("typeContrat"),
                                            row.get("dureeTravailLibelle"),
                                            row.get("dureeTravailLibelleConverti"),
                                        ],
                                    )
                                )
                                or None,
                                weekly_hours=int(weekly[1]) + int(weekly[2] or 0) / 60
                                if weekly and 0 < int(weekly[1]) <= 168
                                else None,
                                experience=row.get("experienceLibelle"),
                                qualifications=", ".join(
                                    f["libelle"]
                                    for f in row.get("formations", [])
                                    if f.get("libelle")
                                )
                                or None,
                                salary=(row.get("salaire") or {}).get("libelle"),
                                published=day(row.get("dateCreation")),
                                url=(row.get("origineOffre") or {}).get("urlOrigine")
                                or "https://candidat.francetravail.fr/offres/recherche/detail/" + ref,
                            )
                        )
                    except (ValueError, TypeError, KeyError):
                        batch.invalid += 1
                if len(rows) < 50:
                    break
        return batch


class Inbox:
    name = "inbox"

    def __init__(self, folder: Path):
        self.folder = folder

    async def collect(self, net, cfg):
        batch = Batch()
        for p in sorted(self.folder.glob("*.json")):
            try:
                raw = json.loads(p.read_bytes())
                observed = datetime.fromtimestamp(p.stat().st_mtime, UTC)
                if isinstance(raw, dict) and raw.get("@type") == "JobPosting":
                    job = from_schema(raw, "schema-org", observed)
                else:
                    job = Job.model_validate(raw)
                # Prefix imports to keep source identities separate from network authorities.
                fields = job.model_dump()
                if "collected" not in job.model_fields_set:
                    fields["collected"] = datetime.fromtimestamp(p.stat().st_mtime, UTC)
                fields.update(
                    source="inbox/" + job.source,
                    description=clean(job.description),
                    title=clean(job.title),
                    company=clean(job.company) or None,
                )
                job = Job.model_validate(fields)
                batch.jobs.append(job)
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                batch.invalid += 1
        return batch
