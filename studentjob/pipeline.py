import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from .ai import Deferred, EvidenceProvider
from .documents import DocumentError, build_packet, clean_title
from .network import AGENT, Network, Skipped, SourceError
from .scoring import SENIOR, assess, extract
from .sources.boards import Adzuna, FranceTravail, Inbox, Jooble
from .sources.flatchr import Flatchr
from .sources.scraped import HelloWork, Indeed, JobToday, StudentJob
from .sources.feeds import FeedSource
from .tailoring import rank
from .telegram import Telegram
from .text import digest, norm

LOG = logging.getLogger("studentjob")

API = {"adzuna": Adzuna, "jooble": Jooble, "france-travail": FranceTravail}
SCRAPERS = {"indeed": Indeed, "hellowork": HelloWork, "jobtoday": JobToday, "studentjob": StudentJob}
PARIS = ZoneInfo("Europe/Paris")


def same_offer(job, key):
    """Employer + cleaned title: the same vacancy published on several sites."""
    if not job.company:
        return key
    return norm(job.company) + "|" + norm(clean_title(job.title))


def log(event, **fields):
    LOG.info(json.dumps({"event": event, **fields}, ensure_ascii=False))


async def run(root, cfg, profile, store, checkpoint, offline=False, transport=None):
    current = datetime.now(PARIS)
    today = current.date()
    store.prune()
    sources = (
        []
        if offline
        else [FeedSource(f) for f in cfg.feeds if f.enabled] + [API[n]() for n in cfg.apis]
    )
    if not offline:
        sources.extend(Flatchr(s) for s in cfg.flatchr)
        sources.extend(SCRAPERS[n]() for n in cfg.scrapers)
    for source in sources:
        if hasattr(source, "previous"):
            # Lets scrapers refresh known complete offers without reopening each page.
            source.previous = store.latest(source.name)
    sources.append(Inbox(root / "inbox"))
    summary = {"sources": {}, "prepared": 0, "sent": 0, "deferred": 0, "delivery_errors": 0}
    async with httpx.AsyncClient(
        timeout=20,
        headers={"User-Agent": AGENT + "/1.0"},
        transport=transport,
        follow_redirects=False,
    ) as client:
        net = Network(client)

        async def collect(source):
            try:
                batch = await source.collect(net, cfg)
            except Skipped as exc:
                return source, None, ("skipped", str(exc))
            except Exception as exc:
                reason = str(exc) if isinstance(exc, SourceError) else type(exc).__name__
                return source, None, reason
            return source, batch, None

        for task in asyncio.as_completed([collect(s) for s in sources]):
            source, batch, err = await task
            if isinstance(err, tuple):
                summary["sources"][source.name] = {"skipped": err[1]}
                log("source_skipped", source=source.name, reason=err[1])
                continue
            if err:
                summary["sources"][source.name] = {"error": err}
                log("source_failed", source=source.name, reason=err)
                continue
            keys = set()
            for j in batch.jobs:
                store.put(extract(j))
                keys.add(j.external_id)
            if batch.complete:
                store.reconcile(source.name, batch.inventory)
            summary["sources"][source.name] = {"collected": len(keys), "invalid": batch.invalid}
            log("collected", source=source.name, **summary["sources"][source.name])
        checkpoint()
        ai = EvidenceProvider(client, cfg.ai, store, checkpoint)
        sender = Telegram(client) if cfg.telegram else None
        candidates = []
        reviewable = []
        offer_of = {}
        taken = {}
        for row, job in store.entries(today):
            offer_of[row["id"]] = same_offer(job, row["id"])
            if row["delivery"] == "sent" or row["stage"] == "prepared":
                taken.setdefault(offer_of[row["id"]], row["id"])
            a = assess(job, cfg, today)
            if row["assessment"] != a.model_dump_json():
                store.update(row["id"], assessment=a.model_dump_json())
            stage = "rejected" if a.rejections else "review"
            if a.selected:
                # Rolling feeds and failed sources can leave old records. Only use a
                # recent observation, explicit expiry alone does not establish liveness.
                if (current - job.collected).total_seconds() > 36 * 3600:
                    stage = "needs_recheck"
                else:
                    candidates.append((row, job, a))
                    continue
            recent = (current - job.collected).total_seconds() <= 36 * 3600
            if (
                stage == "review"
                and recent
                and (a.parts["weekend"].points or a.parts["heures"].points)
                and not SENIOR.search(norm(job.title))
            ):
                reviewable.append((row, job, a))
            if row["stage"] != stage:
                store.update(row["id"], stage=stage)
        for row, job, a in sorted(
            candidates, key=lambda x: (x[0]["stage"] == "deferred", -x[2].score)
        ):
            key = row["id"]
            if row["delivery"] == "sent":
                continue
            if taken.setdefault(offer_of[key], key) != key:
                # Already prepared or sent from another site: never apply twice.
                if row["stage"] != "duplicate":
                    store.update(key, stage="duplicate")
                continue
            material = job.model_dump(mode="json", exclude={"collected"})
            revision = digest(
                json.dumps(
                    [
                        material,
                        profile.master_sha256,
                        cfg.ai.provider, cfg.ai.model,
                        cfg.cover_letters,
                        "template-v4",
                    ],
                    sort_keys=True,
                )
            )[:12]
            folder = root / "applications" / row["folder"] if row["folder"] else None
            if not folder or row["revision"] != revision or not folder.is_dir():
                if summary["prepared"] + summary["deferred"] >= cfg.max_applications_per_run:
                    continue
                try:
                    ranked = await ai.order(job, profile, rank(job, profile))
                    slug = (
                        "-".join(norm((job.company or "") + " " + job.title).split())[:70] or "offre"
                    )
                    folder = folder or root / "applications" / f"{slug}_{key}"
                    await asyncio.to_thread(build_packet,folder,profile,job,a,ranked,cfg.cover_letters,revision)
                    store.update(key, folder=folder.name, revision=revision, stage="prepared")
                    summary["prepared"] += 1
                except (DocumentError, Deferred) as exc:
                    store.update(key, stage="deferred")
                    log("deferred", job=key, reason=str(exc))
                    summary["deferred"] += 1
                    continue
            if sender and row["delivery"] in ("pending", "retry_later"):
                # Persist before sending. A timeout/crash is ambiguous and must never
                # replay automatically, even on a different runner.
                store.update(key, delivery="in_flight")
                checkpoint()
                outcome = await sender.send(job, a, folder)
                store.update(key, delivery=outcome)
                checkpoint()
                summary["sent"] += int(outcome == "sent")
                if outcome != "sent":
                    summary["delivery_errors"] += 1
                    log("delivery_requires_attention",job=key,outcome=outcome)
                if outcome == "retry_later":
                    sender = None
        if sender and cfg.digest:
            seen = store.notified()
            known = set(taken) | {offer_of[i] for i in seen if i in offer_of}
            fresh = []
            for x in sorted(reviewable, key=lambda x: -x[2].score):
                offer = offer_of[x[0]["id"]]
                if x[0]["id"] not in seen and offer not in known:
                    known.add(offer)
                    fresh.append(x)
            fresh = fresh[: cfg.digest_max]
            if fresh and await sender.digest([(j, a) for _, j, a in fresh]):
                store.mark_notified([r["id"] for r, _, _ in fresh])
                summary["digest"] = len(fresh)
        checkpoint()
    summary["stages"] = store.stats()
    log("run_finished", **summary)
    return summary
