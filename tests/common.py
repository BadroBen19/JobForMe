"""All vacancy, CV, provider and Telegram data in tests are synthetic."""
from datetime import datetime
from pathlib import Path

from studentjob.models import Job,Settings
from studentjob.pipeline import PARIS
from studentjob.profile import parse_master

BASE=Path(__file__).resolve().parents[1]
FIXTURE=BASE/"tests/fixtures/master.tex"
TODAY=datetime.now(PARIS).date()

def settings(**updates):
    return Settings.load(BASE/"settings.yaml").model_copy(update=updates)

def profile():
    return parse_master(FIXTURE.read_bytes())

def job(**updates):
    values=dict(source="test-feed",external_id="fixture-1",title="Hôte de caisse",
                company="Magasin fictif",location="Lyon",postal_code="69003",
                description="CDI étudiant. Travail exclusivement le week-end. 15 h par semaine.\nDébutant accepté. Accueil des clients et encaissement.",
                full_description=True,published=TODAY,url="https://example.invalid/offres/1")
    return Job(**(values|updates))
