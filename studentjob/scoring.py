import re
from datetime import date

from .geo import area
from .models import Assessment, Job, Part, Settings
from .text import norm

DAY = r"(?:lundi|mardi|mercredi|jeudi|vendredi)"
WEEKEND = r"(?:week[ -]?ends?|samedi(?:s)? (?:et |au )?dimanche(?:s)?)"
DAYPAIR = r"samedis? (?:et |au )?dimanches?"
# A stated contract assigning its entire working duration to the weekend is
# schedule evidence; general availability, opening hours and bonuses are not.
CONTRACT_WEEKEND = re.compile(
    rf"\b(?:cdi|cdd|contrat)(?: etudiant)?(?: (?:a )?temps partiel)? (?:de )?(\d{{1,2}}) ?h(?:eures?)?"
    rf"(?: par semaine)? (?:reparties? (?:sur )?)?(?:les? |chaque ){WEEKEND}\b"
)
EXCLUSIVE = (
    rf"\b(?:uniquement|exclusivement|seulement) (?:les? |du |le |en )?{WEEKEND}\b|"
    rf"\b{WEEKEND} (?:uniquement|exclusivement|seulement)\b|"
    rf"\b(?:jours (?:travailles|de travail)|planning (?:fixe )?|repartition|horaires de travail) (?:les? |du )?{DAYPAIR}\b|"
    rf"\b(?:uniquement|exclusivement) (?:les? )?(?:samedis?|dimanches?)\b"
)


# Supervisory roles are never student jobs, even when they mention weekends.
SENIOR = re.compile(
    r"\b(?:responsable|chef|manager|directeur|directrice|adjoint|adjointe|gerant|gerante|"
    r"superviseur|coordinat\w*|maitre d hotel|assistant manager)\b"
)


def line_matching(text, pattern):
    return next((line[:500] for line in text.splitlines() if re.search(pattern, norm(line))), None)


def extract(job: Job) -> Job:
    """Preserve supplied values. Infer only from explicit units and source language."""
    body = "\n".join(filter(None, [job.title, job.description, job.contract, job.working_days]))
    n = norm(body)
    updates = {}
    if not job.contract:
        match = re.search(r"\b(cdi|cdd|interim|contrat etudiant|apprentissage|alternance|stage)\b", n)
        if match:
            updates["contract"] = match[1].upper()
    if job.weekly_hours is None:
        # "15h", "15 heures", "15H00", "15h30" followed by a weekly unit.
        pat = r"(?<![\d,.])(\d{1,2}(?:[,.]\d+)?)\s*(?:h(?:eures?)?)\s*([0-5]\d)?\s*(?:/\s*(?:sem(?:aine)?\b|s\b)|(?:par |la )?semaine\b|hebdo)"
        matches = {
            float(h.replace(",", ".")) + (int(m) / 60 if m else 0)
            for h, m in re.findall(pat, body, re.I)
        }
        for clause in body.splitlines():
            if (allocation := CONTRACT_WEEKEND.search(norm(clause))) and not re.search(r"\d[,.]\d",clause):
                matches.add(float(allocation[1]))
        if not matches:
            # A duration in a position title or an explicit contract field is useful;
            # a clock time in ordinary prose is a different quantity.
            for heading in (job.title, job.contract or ""):
                m = re.search(
                    r"\b(?:cdi|cdd|contrat|temps partiel|tp)\s*(?:étudiant\s*)?[-/: ]*(\d{1,2})\s*h\b(?!\s*(?:par (?:jour|mois)|/\s*(?:j|mois)))",
                    heading,
                    re.I,
                )
                if m:
                    matches.add(float(m[1]))
        if len(matches) == 1 and not re.search(r"\d\s*h?\s*(?:à|[-–]|et)\s*\d+\s*h", body, re.I):
            h = matches.pop()
            if 0 < h <= 168:
                updates["weekly_hours"] = h
    if not job.working_days:
        updates["working_days"] = line_matching(job.description, EXCLUSIVE+"|"+CONTRACT_WEEKEND.pattern) or line_matching(body, rf"\b(?:{WEEKEND}|samedis?|dimanches?|{DAY})\b")
    if not job.experience:
        updates["experience"] = line_matching(
            body,
            r"\b(?:debutant|sans experience|experience (?:de|exigee|souhaitee|requise)|\d+ ans? d experience)",
        )
    if not job.qualifications:
        updates["qualifications"] = line_matching(
            body,
            r"\b(?:diplome|certification|habilitation|caces|permis [bc]|niveau d etudes|bac [235])\b",
        )
    if not job.salary:
        money = next(
            (
                line.strip()[:320]
                for line in body.splitlines()
                if re.search(r"\d[\d., ]*\s*(?:€|euros?)", line, re.I)
            ),
            None,
        )
        updates["salary"] = money
    return job.model_copy(update={k: v for k, v in updates.items() if v is not None})


def assess(job: Job, cfg: Settings, today: date) -> Assessment:
    body = "\n".join(filter(None, [job.title, job.description, job.contract, job.working_days]))
    n = norm(body)
    parts, missing, reject = {}, [], []

    def add(key, points, maximum, reason):
        parts[key] = Part(points=points, maximum=maximum, reason=reason)

    # Negated weekday duties are explicitly compatible. An unresolved weekday mention
    # still prevents confirmation (opening times need not be the employee's shifts).
    schedule_text = re.sub(
        r"\b(?:pas de travail|aucun travail|sans (?:travail|obligation)) en semaine\b", "", n
    )
    mandatory = re.search(
        rf"\b(?:du {DAY} au |(?:horaires|travail|planning) (?:du )?{DAY} au |{DAY}s? (?:et |au )?(?:samedi|dimanche)|(?:travail(?:ler)?|travaille|presence|disponibilite|formation obligatoire) (?:obligatoire |requise )?(?:le |les |chaque )?{DAY}s?\b|{DAY}s? (?:obligatoire|imperatif)|(?:travail|presence|disponibilite) (?:obligatoire |requise )?en semaine|en semaine (?:obligatoire|et (?:le )?week)|repos (?:le )?week end)",
        schedule_text,
    )
    exclusive = bool(
        re.search(EXCLUSIVE, n)
        or (job.weekly_hours and any(m and int(m[1])==job.weekly_hours for m in (CONTRACT_WEEKEND.search(norm(line)) for line in body.splitlines())))
        or norm(job.working_days) in ("samedi dimanche", "samedi et dimanche", "samedi", "dimanche")
    )
    # A derived line that just repeats a title is weaker than explicit structured days.
    negative_weekend = re.search(
        r"\b(?:pas (?:de travail |disponible )?(?:le |les |en )?|hors |sauf (?:le |les )?)week ?ends?\b|\b(?:pas|non) (?:uniquement|exclusivement) (?:le |les )?week",
        n,
    )
    if mandatory or negative_weekend:
        schedule, pts, reason = "incompatible", 0, "Présence en semaine ou repos le week-end"
        reject.append(reason)
    elif exclusive and not re.search(rf"\b{DAY}s?\b|\ben semaine\b|jours? feries?|vacances scolaires|autres jours|remplacements? ponctuels?", schedule_text):
        schedule, pts, reason = "confirmed", 35, "Jours de travail limités au week-end"
    else:
        weekend = bool(re.search(r"\b(?:week ?ends?|samedis?|dimanches?)\b", n))
        schedule, pts, reason = (
            "potential",
            (12 if weekend else 0),
            "Exclusivité samedi/dimanche à confirmer",
        )
        missing.append(reason)
    if schedule=="confirmed" and not re.search(r"\b\d{1,2}h[0-5]\d\b|\b\d{1,2}:\d{2}\b",body,re.I):
        missing.append("Créneaux horaires précis")
    add("weekend", pts, 35, reason)
    job_terms = re.sub(
        r"\b(?:non complet|stage ou alternance (?:exclus|refuses)|hors (?:stage|alternance))\b", "", n
    )
    if re.search(
        r"\b(?:temps (?:plein|complet)|plein temps|full time|stage|stagiaire|alternance|apprenti(?:e|ssage)?|contrat de professionnalisation|freelance|auto entrepreneur|service civique)\b",
        job_terms,
    ):
        reject.append("Type de poste incompatible")
    h = job.weekly_hours
    if h is None:
        missing.append("Volume hebdomadaire")
    elif not 10 <= h <= 16:
        reject.append("Volume hors de la plage de 10 à 16 h")
    add(
        "heures",
        25 if h is not None and 14 <= h <= 15 else 20 if h is not None and 10 <= h <= 16 else 0,
        25,
        f"{h:g} h/semaine" if h is not None else "Heures non établies",
    )
    local, reason, pts = area(job, cfg)
    if not local:
        reject.append(reason)
    if job.transit_minutes is not None and job.transit_evidence:
        reason += f", trajet documenté de {job.transit_minutes} min"
        pts = 15 if local else 0
        if cfg.max_commute_minutes is not None and job.transit_minutes > cfg.max_commute_minutes:
            reject.append("Trajet documenté trop long")
    elif cfg.max_commute_minutes is not None:
        missing.append("Temps de trajet en transports")
    add("lieu", pts, 15, reason)
    accessible = bool(
        re.search(
            r"\b(?:debutants? (?:acceptes?|bienvenus?)|sans experience|aucune experience (?:requise|exigee)|formation assuree)\b",
            n,
        )
    )
    add(
        "experience",
        10 if accessible else 0,
        10,
        "Débutants admis ou formation assurée"
        if accessible
        else "Accessibilité débutant non établie",
    )
    age = (today - job.published).days if job.published else None
    add(
        "fraicheur",
        10
        if age is not None and 0 <= age <= 7
        else 6
        if age is not None and 7 < age <= 21
        else 2
        if age is not None and 21 < age <= 45
        else 0,
        10,
        f"Publication du {job.published}" if job.published else "Date inconnue",
    )
    student_cdi = bool(re.search(r"\bcdi\b", n) and re.search(r"\betudiants?\b", n))
    add(
        "contrat",
        5 if student_cdi else 0,
        5,
        "CDI ouvert aux étudiants" if student_cdi else "CDI étudiant non établi",
    )
    if job.removed or (job.expires and job.expires < today):
        reject.append("Offre retirée ou expirée")
    if not job.full_description:
        missing.append("Description intégrale")
    for field, label in (
        ("salary", "Salaire"),
        ("published", "Date de publication"),
        ("company", "Employeur"),
        ("experience", "Expérience requise"),
        ("qualifications", "Qualifications requises"),
        ("contract", "Contrat"),
    ):
        if not getattr(job, field):
            missing.append(label)
    score = sum(p.points for p in parts.values())
    eligible = not reject and schedule == "confirmed" and job.full_description and h is not None
    return Assessment(
        schedule=schedule,
        parts=parts,
        score=score,
        missing=missing,
        rejections=reject,
        eligible=eligible,
        selected=eligible and score >= cfg.threshold,
    )
