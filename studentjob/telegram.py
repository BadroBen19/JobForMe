"""One sendMediaGroup request per job, with a durable claim before network I/O.

Each prepared offer arrives as one album: the tailored CV and the cover letter as PDFs,
named for upload, with the offer summary under the CV and a tap-to-copy application
message under the letter.
"""

import json
import os
import re
from html import escape
from pathlib import Path

import httpx

from .documents import clean_title

CAPTION = 1000  # Telegram allows 1024 visible characters per caption.
MESSAGE = 3800  # and 4096 per text message.


def visible(html):
    return len(re.sub(r"<[^>]+>", "", html).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))


def short(text, limit):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def distance(assessment):
    m = re.search(r"(\d+(?:\.\d+)?) km", assessment.parts["lieu"].reason)
    return f"{float(m[1]):.1f}".replace(".", ",") + " km" if m else None


class Telegram:
    def __init__(self, client):
        self.client = client
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat = os.getenv("TELEGRAM_CHAT_ID", "")
        if not self.token or not self.chat.isdecimal() or int(self.chat) <= 0:
            raise ValueError("A positive private Telegram chat ID and bot token are required")

    def caption(self, job, assessment, report):
        where = " · ".join(filter(None, [job.location, distance(assessment)]))
        terms = " · ".join(filter(None, [
            short(job.contract, 40),
            f"{job.weekly_hours:g} h/sem" if job.weekly_hours else None,
            short(job.working_days, 60),
        ]))
        lines = [
            f"🎯 <b>{escape(clean_title(job.title))}</b>",
            f"🏢 {escape(job.company or 'Employeur non indiqué')}" + (f" · 📍 {escape(where)}" if where else ""),
            f"📝 {escape(terms)}" if terms else None,
            f"💶 {escape(short(job.salary, 80))}" if job.salary else None,
            f"⭐ <b>{assessment.score}/100</b>"
            + (f" · publiée le {job.published:%d/%m}" if job.published else ""),
        ]
        needs = report.get("requirements_needing_review") or []
        if needs:
            lines.append("❗ Exigé : " + escape(short("; ".join(needs[:2]), 160)))
        if assessment.missing:
            lines.append("🔍 À vérifier : " + escape(short(", ".join(assessment.missing[:4]), 160)))
        lines.append(f'🔗 <a href="{escape(job.url, quote=True)}">Voir l’offre et postuler</a> ({escape(job.source)})')
        text = "\n".join(filter(None, lines))
        while visible(text) > CAPTION and len(lines) > 3:
            lines.pop(-2)
            text = "\n".join(filter(None, lines))
        return text

    @staticmethod
    def copyable(message):
        head = "✉️ <b>Message de candidature</b> (appuie dessus pour le copier)\n"
        body = message.strip()
        while visible(head) + len(body) > CAPTION:
            body = body[: CAPTION - visible(head) - 1].rstrip() + "…"
        return head + "<pre>" + escape(body) + "</pre>"

    async def digest(self, items):
        """Offers to check by hand. Returns True when every part was sent."""
        blocks = []
        for n, (job, a) in enumerate(items, 1):
            facts = " · ".join(filter(None, [job.company, job.location, f"{a.score}/100"]))
            why = ", ".join(a.missing[:2])
            blocks.append(
                f"<b>{n}. {escape(short(clean_title(job.title), 90))}</b>\n{escape(facts)}\n"
                + (f"<i>{escape(why)}</i>\n" if why else "")
                + f'<a href="{escape(job.url, quote=True)}">Voir l’offre</a>'
            )
        parts = [f"🔎 <b>{len(items)} offre(s) à vérifier</b> — plausibles mais non préparées automatiquement"]
        for block in blocks:
            if len(parts[-1]) + len(block) + 2 > MESSAGE:
                parts.append("")
            parts[-1] += "\n\n" + block
        for text in parts:
            try:
                res = await self.client.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    data={"chat_id": self.chat, "text": text.strip(), "parse_mode": "HTML",
                          "disable_web_page_preview": "true"},
                    timeout=30,
                )
                if res.status_code != 200 or res.json().get("ok") is not True:
                    return False
            except (httpx.HTTPError, ValueError):
                return False
        return True

    async def send(self, job, assessment, folder: Path):
        report = json.loads((folder / "changes_report.json").read_text())
        names = report.get("files") or {}
        files = {"cv": (names.get("cv", "CV.pdf"), (folder / "tailored_cv.pdf").read_bytes(), "application/pdf")}
        if (folder / "cover_letter.pdf").exists():
            files["letter"] = (names.get("letter", "Lettre.pdf"),
                               (folder / "cover_letter.pdf").read_bytes(), "application/pdf")
        message = (folder / "application_message.txt").read_text()
        captions = [self.caption(job, assessment, report), self.copyable(message)]
        if len(files) == 1:
            # Without a letter the album has one item; the message moves into the summary if it fits.
            merged = captions[0] + "\n\n" + captions[1]
            captions = [merged if visible(merged) <= CAPTION else captions[0]]
        media = [
            {"type": "document", "media": "attach://" + key, "caption": captions[i], "parse_mode": "HTML"}
            for i, key in enumerate(files)
        ]
        try:
            res = await self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMediaGroup",
                data={"chat_id": self.chat, "media": json.dumps(media, ensure_ascii=False)},
                files=files,
                timeout=45,
            )
            data = res.json()
            if res.status_code == 200 and data.get("ok") is True and len(data["result"]) == len(files):
                return "sent"
            if data.get("ok") is False and res.status_code == 400:
                # The request itself is rejected: retrying the same packet cannot help.
                return "failed"
            if data.get("ok") is False and res.status_code in (401, 403, 429):
                return "retry_later"
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            pass
        return "uncertain"
