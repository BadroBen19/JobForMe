"""Two isolated runner checkouts, one synthetic private remote, no external network."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from studentjob.backup import Checkpoint
from studentjob.store import Store
from tests.common import BASE,job


class Recovery(unittest.TestCase):
    def test_two_fresh_runners(self):
        def git(*args,cwd=None):
            subprocess.run(["git",*map(str,args)],cwd=cwd,check=True,capture_output=True)
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp)
            remote=base/"remote.git"
            git("init","--bare","--initial-branch=main",remote)
            seed=base/"seed"
            git("clone",remote,seed)
            git("-c","user.name=Test","-c","user.email=test@example.invalid","commit","--allow-empty","-m","test",cwd=seed)
            git("push","origin","main",cwd=seed)
            secret=Fernet.generate_key().decode()
            for i in range(2):
                runner=base/f"runner{i}"
                git("clone",remote,runner)
                checkout=base/f"state{i}"
                with patch.dict(os.environ,{"STATE_CHECKOUT":str(checkout),"GITHUB_REPOSITORY_VISIBILITY":"private","STATE_ENCRYPTION_KEY":secret}):
                    subprocess.run(["bash",str(BASE/"scripts/state-checkout.sh")],cwd=runner,check=True,capture_output=True)
                    save=Checkpoint(runner)
                    save.restore()
                    db=Store(runner/"state")
                    try:
                        packet=runner/"applications"/"test"/"tailored_cv.tex"
                        if i==0:
                            key=db.put(job())
                            db.update(key,delivery="in_flight")
                            packet.parent.mkdir(parents=True)
                            packet.write_text("synthetic personal data")
                            save()
                            self.assertNotIn(b"synthetic personal data",(checkout/"applications/test/tailored_cv.tex.enc").read_bytes())
                        else:
                            self.assertEqual(db.db.execute("SELECT delivery FROM jobs").fetchone()[0],"in_flight")
                            self.assertEqual(packet.read_text(),"synthetic personal data")
                    finally:
                        db.db.close()
