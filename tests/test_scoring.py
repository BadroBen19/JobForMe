import unittest
from datetime import timedelta

from studentjob.geo import area
from studentjob.scoring import assess,extract
from tests.common import TODAY,job,settings


class Screening(unittest.TestCase):
    def score(self,j,**cfg):
        return assess(extract(j),settings(**cfg),TODAY)

    def test_weighted_score_and_uncertainties(self):
        a=self.score(job(transit_minutes=22,transit_evidence="Horaire TCL vérifié samedi et dimanche"))
        self.assertEqual([p.maximum for p in a.parts.values()],[35,25,15,10,10,5])
        self.assertEqual(a.score,100)
        self.assertTrue(a.selected)
        self.assertIn("Salaire",a.missing)

    def test_weekend_is_not_exclusivity(self):
        for text in ["Disponible le week-end", "Travail le samedi et le dimanche possible",
                     "Samedi et dimanche selon le planning", "Le magasin ouvre aussi le dimanche",
                     "Les week-ends sont une possibilité"]:
            with self.subTest(text=text):
                a=self.score(job(description=text))
                self.assertEqual(a.schedule,"potential")
                self.assertFalse(a.selected)

    def test_weekend_allocation_and_contradictions(self):
        text="Contrat à temps partiel de 12h les week-ends"
        self.assertEqual(self.score(job(description=text)).schedule,"confirmed")
        self.assertEqual(extract(job(description=text)).weekly_hours,12)
        self.assertFalse(self.score(job(description=text+" et jours fériés")).selected)
        self.assertFalse(self.score(job(description=text+" et le lundi obligatoire")).selected)
        self.assertFalse(self.score(job(description="Prime de 12h les week-ends")).selected)
        self.assertFalse(self.score(job(description="Contrat 15h par semaine. Disponibilité les week-ends")).selected)

    def test_incompatible(self):
        for text in ["du lundi au vendredi","Formation obligatoire le mardi","présence en semaine",
                     "repos le week-end","travail le lundi","stage","contrat de professionnalisation",
                     "temps complet","temps plein","alternance","39 heures par semaine"]:
            with self.subTest(text=text):
                self.assertTrue(self.score(job(description=text)).rejections)

    def test_hours(self):
        cases={"14h/semaine":14,"15 heures par semaine":15,"10 h hebdo":10,"16,5 heures par semaine":16.5,
               "de 10 h à 15 h":None,"entre 10 et 16 heures par semaine":None,"15 heures par mois":None}
        for text,h in cases.items():
            with self.subTest(text=text):
                self.assertEqual(extract(job(description=text)).weekly_hours,h)

    def test_geography(self):
        for i in range(1,10):
            self.assertTrue(area(job(location=None,postal_code=f"6900{i}"),settings())[0])
        for city in ["Bron","Villeurbanne","Vénissieux","Saint-Priest","Caluire-et-Cuire","Oullins-Pierre-Bénite","Vaulx-en-Velin"]:
            self.assertTrue(area(job(location=city,postal_code=None),settings())[0])
        self.assertFalse(area(job(location="Sainte-Foy-lès-Lyon",postal_code=None),settings())[0])
        self.assertFalse(area(job(location="Saint-Priest",postal_code=None),settings(radius_km=1))[0])
        self.assertFalse(area(job(location=None,postal_code=None),settings())[0])
        self.assertFalse(area(job(latitude=48.85,longitude=2.35),settings())[0])

    def test_transit(self):
        j=job(transit_minutes=50,transit_evidence="TCL samedi et dimanche")
        self.assertFalse(self.score(j,max_commute_minutes=30).selected)
        self.assertTrue(self.score(j.model_copy(update={"transit_evidence":None}),max_commute_minutes=30).selected)

    def test_incomplete_expired_and_conflicts(self):
        for partial in [job(full_description=False),job(expires=TODAY-timedelta(days=1)),job(removed=True),
                        job(weekly_hours=17),job(description=job().description+" Présence le lundi obligatoire.")]:
            self.assertFalse(self.score(partial).selected)
        a=self.score(job(description="Contrat à temps partiel",published=None))
        self.assertLess(a.score,50)
        self.assertIn("Volume hebdomadaire",a.missing)


class HoursAndPlaces(unittest.TestCase):
    def test_weekly_hours_formats(self):
        for text,hours in [("CDI 15H00/semaine",15),("CDI 15h30 par semaine",15.5),
                           ("15 heures hebdomadaires",15),("Temps partiel - 14h",14)]:
            with self.subTest(text=text):
                self.assertEqual(extract(job(description="Vendeur.",contract=text)).weekly_hours,hours)

    def test_venue_alias_and_home_distance(self):
        ok,reason,_=area(job(location="Eurexpo Lyon",postal_code=None),settings())
        self.assertTrue(ok,reason)

    def test_commute_only_missing_when_limited(self):
        self.assertNotIn("Temps de trajet en transports",assess(job(),settings(),TODAY).missing)
        self.assertIn("Temps de trajet en transports",
                      assess(job(),settings(max_commute_minutes=40),TODAY).missing)
