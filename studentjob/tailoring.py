"""Match duties to evidence from the CV, sharing a vocabulary across related roles."""

import re
from dataclasses import dataclass

from .text import norm

VOCABULARY = {
    "caisse": ("encaisse", "caiss", "monnaie", "paiement", "transaction", "reglement"),
    "rayon": (
        "rayon",
        "reassort",
        "merchandising",
        "facing",
        "vitrine",
        "implantation",
        "libre service",
    ),
    "stocks": (
        "stock",
        "logist",
        "marchandise",
        "reception",
        "inventaire",
        "drive",
        "approvision",
        "preparateur de commandes",
    ),
    "accueil": (
        "accueil",
        "accueill",
        "client",
        "conseil",
        "vente",
        "vendeur",
        "vendeuse",
        "contact",
        "billetterie",
    ),
    "restauration": (
        "serveur",
        "serveuse",
        "salle",
        "terrasse",
        "restaur",
        "cuisine",
        "repas",
        "plonge",
        "barista",
        "cafe",
        "boisson",
        "expresso",
    ),
    "accompagnement": (
        "domicile",
        "personne agee",
        "accompagn",
        "toilette",
        "soin",
        "gestes du quotidien",
        "patient",
    ),
    "entretien": ("menage", "hygiene", "nettoyage", "proprete", "entretien des locaux"),
    "equipe": ("equipe", "collectif", "collabor", "equipier", "polyvalen"),
    "organisation": (
        "organis",
        "gerant",
        "responsable",
        "ouverture",
        "fermeture",
        "gestion",
        "planifi",
    ),
    "numerique": (
        "informati",
        "logiciel",
        "web",
        "numerique",
        "developp",
        "application mobile",
        "intelligence artificielle",
    ),
}


def concepts(text):
    n = norm(text)
    return {k for k, terms in VOCABULARY.items() if any(t in n for t in terms)}


@dataclass(frozen=True)
class Fact:
    id: str
    text: str
    role: int


def facts(profile):
    return [
        Fact(f"e{i}d{j}", d, i)
        for i, e in enumerate(profile.experience)
        for j, d in enumerate(e.duties)
    ]


def relevance(text,job):
    topics=concepts(text)
    needs=concepts(job.description)
    title=concepts(job.title)
    supporting=set()
    if title & {"accueil","caisse","rayon"}:
        supporting = needs & {"accueil","caisse","rayon","entretien"}
    if "restauration" in title:
        supporting |= needs & {"restauration","entretien","accueil"}
    return 8*len(title & topics)+4*len(supporting & topics)+len(needs & topics)


def rank(job, profile):
    def score(f):
        role=profile.experience[f.role].role
        return relevance(f.text,job)*2+relevance(role,job)
    return sorted(facts(profile),key=score,reverse=True)


def reword(text):
    # These changes preserve the object of each verified duty.
    pairs = [
        ("Tenue de la caisse, encaissement", "Gestion de la caisse et encaissement"),
        ("Accueil et service des clients, conseil", "Accueil, service et conseil aux clients"),
        ("Comme gérant : ", "Missions de gestion : "),
        ("Création de sites web", "Réalisation de sites web"),
        ("Réception de la marchandise", "Réception des marchandises"),
    ]
    for before, after in pairs:
        if text.startswith(before):
            return after + text[len(before) :]
    return text


def requirements(job, profile):
    lines = [s.strip() for s in re.split(r"[\n.;]+", job.description) if s.strip()]
    stated = list(
        dict.fromkeys(
            x
            for x in [job.qualifications, job.experience, *lines]
            if x
            and re.search(
                r"\b(?:requis|exig[eé]e?s?\b|obligatoire|indispensable|dipl[oô]me|permis [BC]|caces|habilitation|\d+ ans? d.exp[eé]rience)",
                x,
                re.I,
            )
        )
    )
    if job.qualifications:
        stated.insert(0,job.qualifications)
    evidence = norm(
        " ".join(f.text for f in facts(profile))
        + " " + " ".join(e.degree for e in profile.education)
        + " " + " ".join(profile.certifications)
    )
    return [x[:350] for x in dict.fromkeys(stated) if norm(x) not in evidence]


def redact(text, profile):
    for field in [profile.email, profile.phone, profile.name, profile.address]:
        text = text.replace(field, "[retiré]")
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[courriel retiré]", text)
    text = re.sub(r"(?:\+33|0)[\s.()-]*[1-9](?:[\s.()-]*\d){8}\b", "[téléphone retiré]", text)
    return re.sub(r"https?://\S+", "[lien retiré]", text)
