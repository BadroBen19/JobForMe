"""One sendMediaGroup request per job, with a durable claim before network I/O."""

import json
import os
from pathlib import Path

import httpx


class Telegram:
    def __init__(self, client):
        self.client = client
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat = os.getenv("TELEGRAM_CHAT_ID", "")
        if not self.token or not self.chat.isdecimal() or int(self.chat) <= 0:
            raise ValueError("A positive private Telegram chat ID and bot token are required")

    def caption(self, job, assessment, folder):
        unknown = "à confirmer"
        rows = [
            f"{job.company or unknown} — {job.title}",
            f"Lieu · {job.location or unknown}",
            f"Contrat · {job.contract or unknown}",
            f"Heures/semaine · {job.weekly_hours or unknown}",
            f"Jours · {job.working_days or unknown}",
            f"Salaire · {job.salary or unknown}",
            f"Publication · {job.published or unknown}",
            f"Compatibilité · {assessment.score}/100",
        ]
        rows.extend(f"{p.points}/{p.maximum} — {p.reason}" for p in assessment.parts.values())
        rows += [
            "À vérifier · " + (", ".join(assessment.missing) or "aucun renseignement manquant"),
            "Source · " + job.source,
            job.url,
            (folder / "application_message.txt").read_text(),
        ]
        return "\n".join(rows)

    async def digest(self, items):
        """Plain-text list of offers to check by hand. Returns True when all parts were sent."""
        lines = [f"🔎 {len(items)} offre(s) à vérifier — non préparées automatiquement"]
        for n, (job, a) in enumerate(items, 1):
            why = ", ".join(a.missing[:2]) or "à confirmer"
            lines.append(
                f"\n{n}. {job.title} — {job.company or 'employeur ?'}\n"
                f"   {job.location or 'lieu ?'} · {a.score}/100 · {why}\n   {job.url}"
            )
        parts, chunk = [], ""
        for line in lines:
            if len((chunk + line).encode("utf-16-le")) > 7600:
                parts.append(chunk)
                chunk = ""
            chunk += line + "\n"
        parts.append(chunk)
        for text in parts:
            try:
                res = await self.client.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    data={"chat_id": self.chat, "text": text, "disable_web_page_preview": "true"},
                    timeout=30,
                )
                if res.status_code != 200 or res.json().get("ok") is not True:
                    return False
            except (httpx.HTTPError, ValueError):
                return False
        return True

    async def send(self, job, assessment, folder: Path):
        text = self.caption(job, assessment, folder)
        names = ["tailored_cv.pdf", "tailored_cv.tex"]
        if (folder / "cover_letter.txt").exists():
            names.append("cover_letter.txt")
        files = {
            f"f{i}": (
                name,
                (folder / name).read_bytes(),
                "application/pdf" if name.endswith(".pdf") else "text/plain",
            )
            for i, name in enumerate(names)
        }
        # Use conservative UTF-16 lengths for Telegram. Long ads retain the full
        # notification as a text document in the same album.
        chunks = []
        chunk = ""
        for c in text:
            if len((chunk + c).encode("utf-16-le")) > 2000:
                chunks.append(chunk)
                chunk = ""
            chunk += c
        if chunk:
            chunks.append(chunk)
        if len(chunks) > len(files):
            files["notice"] = ("offre.txt", text.encode(), "text/plain")
            chunks = [chunks[0], "Détails et message de candidature dans offre.txt."]
        media = [
            {
                "type": "document",
                "media": "attach://" + key,
                "caption": chunks[i] if i < len(chunks) else "",
            }
            for i, key in enumerate(files)
        ]
        try:
            res = await self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMediaGroup",
                data={
                    "chat_id": self.chat,
                    "media": json.dumps(media, ensure_ascii=False),
                    "protect_content": "false",
                },
                files=files,
                timeout=45,
            )
            data = res.json()
            if (
                res.status_code == 200
                and data.get("ok") is True
                and len(data["result"]) == len(files)
            ):
                return "sent"
            if data.get("ok") is False and res.status_code == 400:
                # The request itself is rejected: retrying the same packet cannot help.
                return "failed"
            if data.get("ok") is False and res.status_code in (401, 403, 429):
                return "retry_later"
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            pass
        return "uncertain"
