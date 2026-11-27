"""Synthetic Telegram traffic only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from studentjob.pipeline import run
from studentjob.store import Store
from studentjob.telegram import Telegram
from tests.common import job,profile,settings


class Digest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        (self.root/"inbox").mkdir()
        # Weekend mentioned but not exclusive: plausible, cannot be prepared automatically.
        j=job(description="Vendeur. Travail le samedi et le dimanche selon planning. 15 h par semaine.")
        (self.root/"inbox/a.json").write_text(j.model_dump_json())
        self.store=Store(self.root/"state")
        self.addCleanup(self.store.db.close)
        env=patch.dict(os.environ,{"TELEGRAM_BOT_TOKEN":"fixture","TELEGRAM_CHAT_ID":"123"})
        env.start()
        self.addCleanup(env.stop)

    async def test_review_offers_are_listed_once(self):
        sent=[]
        def respond(req):
            sent.append((req.url.path,req.content.decode()))
            return httpx.Response(200,json={"ok":True,"result":{}})
        cfg=settings(feeds=[],telegram=True)
        for _ in range(2):
            report=await run(self.root,cfg,profile(),self.store,lambda:None,True,httpx.MockTransport(respond))
        self.assertEqual(self.store.stats(),{"review":1})
        self.assertEqual(len(sent),1)
        self.assertTrue(sent[0][0].endswith("/sendMessage"))
        self.assertIn("example.invalid",sent[0][1])
        self.assertNotIn("digest",report)

    async def test_digest_disabled(self):
        def respond(req):
            raise AssertionError("no message expected")
        await run(self.root,settings(feeds=[],telegram=True,digest=False),profile(),self.store,
                  lambda:None,True,httpx.MockTransport(respond))


class Rejected(unittest.IsolatedAsyncioTestCase):
    async def test_bad_request_is_not_retried_forever(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            for name in ("tailored_cv.pdf","tailored_cv.tex","application_message.txt"):
                (folder/name).write_text("x")
            transport=httpx.MockTransport(lambda r:httpx.Response(400,json={"ok":False,"description":"Bad Request"}))
            with patch.dict(os.environ,{"TELEGRAM_BOT_TOKEN":"fixture","TELEGRAM_CHAT_ID":"123"}):
                async with httpx.AsyncClient(transport=transport) as client:
                    from studentjob.scoring import assess
                    from tests.common import TODAY
                    j=job()
                    outcome=await Telegram(client).send(j,assess(j,settings(),TODAY),folder)
        self.assertEqual(outcome,"failed")
