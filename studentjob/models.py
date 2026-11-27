from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from ruamel.yaml import YAML


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Feed(Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,50}$")
    company: str | None = None
    format: Literal["teamtailor", "summary", "talentsoft", "territorial"]
    url: str = Field(pattern=r"^https://")
    enabled: bool = True
    interval_seconds: float = Field(2, ge=1, le=120)


class AISettings(Model):
    provider: Literal["none", "openai", "gemini", "groq", "openrouter", "ollama"] = "none"
    model: str | None = None
    daily_requests: int = Field(8, ge=0)
    daily_tokens: int = Field(48000, ge=0)

    @model_validator(mode="after")
    def require_model(self):
        if self.provider != "none" and not self.model:
            raise ValueError("Choose a model for the configured provider")
        return self


class Settings(Model):
    threshold: int = Field(75, ge=0, le=100)
    radius_km: float = Field(18, gt=0, le=300)
    include_nearby: bool = False
    centre: tuple[float, float] = (45.7578, 4.832)
    cities: list[str]
    max_commute_minutes: int | None = Field(None, gt=0)
    max_applications_per_run: int = Field(8, ge=1, le=100)
    max_source_pages: int = Field(2, ge=1, le=10)
    max_run_minutes: int = Field(15, ge=1, le=120)
    cover_letters: bool = True
    telegram: bool = False
    # Telegram list of plausible offers that cannot be prepared automatically
    # (weekend not confirmed, snippet only, hours unknown...).
    digest: bool = True
    digest_max: int = Field(15, ge=1, le=50)
    ai: AISettings = Field(default_factory=AISettings)
    feeds: list[Feed] = []
    flatchr: list[str] = []
    apis: list[Literal["adzuna", "jooble", "france-travail"]] = []
    # Job boards read through Scrapling (optional dependency: pip install ".[scrape]").
    scrapers: list[Literal["indeed", "hellowork", "jobtoday", "studentjob"]] = []
    scrape_queries: list[str] = Field(
        default_factory=lambda: ["étudiant", "week-end", "samedi dimanche"], min_length=1
    )
    scrape_details_per_run: int = Field(20, ge=0, le=100)
    # Keywords searched per run (0 = all). With a run every 30 min, 1 refreshes each keyword every 2 h.
    scrape_queries_per_run: int = Field(0, ge=0)
    queries: list[str] = Field(default_factory=lambda: [""], min_length=1)

    @model_validator(mode="after")
    def unique_sources(self):
        import re
        if any(not re.fullmatch(r"[a-z0-9-]+", slug) for slug in self.flatchr):
            raise ValueError("Invalid tenant slug")
        names = [f.name for f in self.feeds] + self.apis + self.scrapers + ["flatchr-"+s for s in self.flatchr] + ["inbox"]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate source name")
        return self

    @classmethod
    def load(cls, path: Path):
        return cls.model_validate(YAML(typ="safe").load(path.read_text()))


class Job(Model):
    source: str = Field(min_length=1, max_length=100)
    external_id: str = Field(min_length=1, max_length=1500)
    title: str = Field(min_length=1, max_length=300)
    company: str | None = Field(None, max_length=200)
    description: str = Field(min_length=1, max_length=180000)
    full_description: bool
    location: str | None = None
    postal_code: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    transit_minutes: int | None = Field(None, ge=0)
    transit_evidence: str | None = None
    contract: str | None = None
    weekly_hours: float | None = Field(None, gt=0, le=168)
    working_days: str | None = None
    salary: str | None = None
    experience: str | None = None
    qualifications: str | None = None
    published: date | None = None
    expires: date | None = None
    removed: bool = False
    url: str = Field(max_length=2048)
    collected: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("collected")
    @classmethod
    def aware_time(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Collection timestamp requires timezone")
        return value

    @field_validator("url")
    @classmethod
    def web_link(cls, value):
        u = urlsplit(value)
        if (
            u.scheme not in ("https", "http")
            or not u.hostname
            or u.username
            or u.password
            or any(c.isspace() for c in value)
        ):
            raise ValueError("Invalid application URL")
        return value


class Part(Model):
    points: int
    maximum: int
    reason: str


class Assessment(Model):
    schedule: Literal["confirmed", "potential", "incompatible"]
    parts: dict[str, Part]
    score: int
    missing: list[str]
    rejections: list[str]
    eligible: bool
    selected: bool
