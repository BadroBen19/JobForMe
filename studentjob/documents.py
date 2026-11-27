import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from .tailoring import concepts, facts, relevance, requirements, reword


class DocumentError(Exception):
    pass


TEMPLATE = Path(__file__).with_name("templates") / "ats.tex"
ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
AVAILABILITY = "Disponible exclusivement le samedi et le dimanche, environ 15 h par semaine."


def escape(text):
    value = "".join(
        ESCAPES.get(c, c) for c in " ".join(text.split()) if unicodedata.category(c)[0] != "C"
    )
    # Keep a number with its unit on one line ("15 h", "12 €", "10 heures").
    return re.sub(r"(\d) (?=h\b|heures?\b|€|ans?\b|km\b|min\b)", r"\1~", value)


def sentence(duty):
    # A short first-person sentence is assembled only from the verified duty.
    lead = duty.split(",")[0].rstrip(".")
    if lead == "Accueil et service des clients":
        return "J’ai accueilli et servi les clients."
    verbs = {
        "Création d'une ": "créé une ",
        "Création d'un ": "créé un ",
        "Création du ": "créé le ",
        "Préparation de ": "préparé des ",
        "Maintenance du ": "assuré la maintenance du ",
        "Assistance informatique aux ": "apporté une assistance informatique aux ",
        "Tenue de ": "tenu ",
        "Réception de ": "réceptionné ",
        "Préparation des ": "préparé les ",
        "Création de ": "créé des ",
        "Comme gérant : organisation de ": "organisé ",
        "Service en ": "assuré le service en ",
        "Aide à ": "apporté mon aide à ",
    }
    for prefix, replacement in verbs.items():
        if lead.startswith(prefix):
            return "J’ai " + replacement + lead[len(prefix) :] + "."
    return {
        "Encaissement": "J’ai assuré les encaissements.",
        "Ménage": "J’ai effectué le ménage.",
        "Présence de nuit et prise des médicaments à heures fixes": "J’ai assuré une présence de nuit.",
        "Installation et configuration réseau (adresses IP) des caméras de surveillance":
            "J’ai installé les caméras de surveillance et configuré leurs adresses IP.",
    }.get(lead, "Parmi mes missions figurait celle-ci : " + lead + ".")


def availability(job):
    if job and job.weekly_hours is not None and 10 <= job.weekly_hours <= 16:
        return f"Disponible le samedi et le dimanche pour les {job.weekly_hours:g} heures hebdomadaires proposées."
    return AVAILABILITY


def content(profile, job, ranked):
    skills = sorted(profile.skills, key=lambda s: relevance(s,job) if job else 0, reverse=True)
    qualities = sorted(profile.qualities, key=lambda s: relevance(s,job) if job else 0, reverse=True)
    used = []
    order = list(dict.fromkeys(f.role for f in ranked))
    heading = f"Candidature au poste de {job.title}" if job else "Emploi étudiant le week-end"
    summary = f"Étudiant en {profile.education[0].degree} à Lyon. "
    if job:
        summary += sentence(ranked[0].text)+" "
    summary += availability(job)
    chunks = []
    expected = []

    def put(tex, *texts):
        # `expected` lists the visible strings in reading order; the PDF text is checked against it.
        chunks.append(tex)
        expected.extend(t for t in texts if t)

    def section(title):
        put(r"\cvsection{" + escape(title) + "}", title)

    put(r"{\fontsize{25}{29}\selectfont\bfseries\color{side}" + escape(profile.name) + r"}\par", profile.name)
    put(r"\vspace{3pt}{\large\color{accent}" + escape(heading) + r"}\par", heading)
    contact = [profile.address, profile.phone, profile.email]
    put(
        r"\vspace{5pt}{\small\color{muted}"
        + r"\enspace{\color{hair}|}\enspace ".join(escape(c) for c in contact)
        + r"}\par\vspace{6pt}{\color{side}\rule{\linewidth}{0.8pt}}\par",
        *contact,
    )
    section("Profil")
    put(escape(summary) + r"\par", summary)
    section("Compétences")
    known = " · ".join(skills[:5] if job else skills)
    put(r"\cvlabel{Savoir-faire}{" + escape(known) + "}", "Savoir-faire", known)
    traits = " · ".join(qualities[:4])
    if traits:
        put(r"\cvlabel{Savoir-être}{" + escape(traits) + "}", "Savoir-être", traits)
    languages = " · ".join(k + " (" + v.lower() + ")" for k, v in profile.languages)
    put(r"\cvlabel{Langues}{" + escape(languages) + "}", "Langues", languages)
    if profile.certifications:
        permits = " · ".join(profile.certifications)
        put(r"\cvlabel{Permis}{" + escape(permits) + "}", "Permis", permits)
    section("Expérience professionnelle")
    for index, i in enumerate(order):
        e = profile.experience[i]
        put(r"\cvrole{" + escape(e.role) + "}", e.role)
        put(r"\cvorg{" + escape(e.organization) + "}{" + escape(e.period) + "}", e.organization, e.period)
        group = [f for f in ranked if f.role == i]
        for fact in group[: (2 if index < 2 else 1) if job else 2]:
            text = reword(fact.text)
            put(r"\cvitem{" + escape(text) + "}", text)
            used.append(fact.id)
    section("Formation")
    for e in profile.education:
        put(r"\cvrole{" + escape(e.degree) + "}", e.degree)
        put(r"\cvorg{" + escape(e.school) + "}{" + escape(e.period) + "}", e.school, e.period)

    return TEMPLATE.read_text().replace("@@BODY@@", "\n".join(chunks)), expected, used, skills


def compile_pdf(tex, expected):
    with tempfile.TemporaryDirectory(prefix="studentjob-tex-") as tmp:
        folder = Path(tmp)
        (folder / "cv.tex").write_text(tex)
        tectonic = os.getenv("TECTONIC")
        if not tectonic and not shutil.which("xelatex"):
            tectonic=shutil.which("tectonic")
        if tectonic:
            command = [tectonic, "-X", "compile", "--untrusted", "--only-cached", "cv.tex"]
        else:
            command = [
                "xelatex",
                "-no-shell-escape",
                "-halt-on-error",
                "-interaction=batchmode",
                "cv.tex",
            ]
        env = {
            k: v
            for k, v in os.environ.items()
            if k in ("PATH", "HOME", "XDG_CACHE_HOME", "FONTCONFIG_PATH", "LANG", "LC_ALL")
        }
        env.update(openin_any="p", openout_any="p", shell_escape="f", TECTONIC_UNTRUSTED_MODE="1")

        def run(args):
            try:
                return subprocess.run(
                    args,
                    cwd=folder,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    timeout=60,
                    check=True,
                ).stdout.decode("utf-8", "replace")
            except (subprocess.SubprocessError, OSError) as exc:
                raise DocumentError("pdf_tool_failed_" + Path(args[0]).name) from exc

        run(command)
        info = run(["pdfinfo", "cv.pdf"])
        if not re.search(r"Pages:\s+1\b", info):
            raise DocumentError("one_page_check_failed")
        extracted = run(["pdftotext", "-enc", "UTF-8", "-nopgbrk", "cv.pdf", "-"])

        def normalized(s):
            return (
                "".join(unicodedata.normalize("NFKC", s).casefold().split())
                .replace("’", "'")
                .replace("–", "-")
                .replace("—", "-")
            )

        sequence = normalized(extracted)
        pos = 0
        for item in expected:
            needle = normalized(item)
            index = sequence.find(needle, pos)
            if index < 0:
                raise DocumentError("pdf_text_or_order_mismatch")
            pos = index + len(needle)
        return (folder / "cv.pdf").read_bytes()


def master_preview(root, profile):
    tex, expected, _, _ = content(profile, None, facts(profile))
    pdf = compile_pdf(tex, expected)
    (root / "resume/ats_master.pdf").write_bytes(pdf)


def build_packet(folder, profile, job, assessment, ranked, letter, revision):
    tex, expected, used, skills = content(profile, job, ranked)
    pdf = compile_pdf(tex, expected)
    employer = job.company or "votre établissement"
    opening = f"Je vous adresse ma candidature pour le poste « {job.title} »"
    opening += f" pour votre boutique {employer}." if job.company and "boutique" in job.description.lower() else "."
    degree = profile.education[0]
    top=ranked[0]
    role=profile.experience[top.role].role
    match=sentence(top.text)
    if match.startswith("J’ai "):
        match=f"Dans mon travail de {role[0].lower()+role[1:]}, j’ai "+match[len("J’ai "):]
    schedule=availability(job).replace("Disponible","Je suis disponible",1)
    message = (
        f"Bonjour,\n\n{opening} {match} {schedule}\n\nBien cordialement,\n{profile.name}\n"
    )
    text_letter = (
        f"Objet — Candidature au poste de {job.title}\n\nMadame, Monsieur,\n\n"
        f"{opening} Je poursuis un {degree.degree} ({degree.school}).\n\n"
        f"{match} "
        + (sentence(ranked[1].text) + " " if len(ranked) > 1 else "")
        + "\n\n"
        + schedule
        + " Je serais heureux d’échanger avec vous sur les missions et l’organisation du poste."
        f"\n\nBien cordialement,\n{profile.name}\n"
    )
    report = {
        "material_revision": revision,
        "target": job.title,
        "employer": job.company,
        "match": match + " " + assessment.parts["weekend"].reason + ".",
        "profile_sha256": profile.master_sha256,
        "evidence_in_order": used,
        "skills_in_order": skills,
        "relevant_topics": sorted(concepts(job.title+" "+job.description)),
        "transferable_duties":[{"id":f.id,"experience":profile.experience[f.role].role,"duty":f.text,
                               "topics":sorted(concepts(f.text)&concepts(job.description))}
                              for f in ranked if f.id in used and concepts(f.text)&concepts(job.description)],
        "changes": [
            "Accroche adaptée au poste et disponibilité indiquée.",
            "Expériences et compétences classées selon les missions de l’offre.",
            "Missions secondaires condensées. Dates et établissements conservés.",
        ],
        "requirements_needing_review": requirements(job, profile),
        "pdf_checks": ["une page A4", "texte Unicode intégral et ordre des rubriques vérifiés"],
    }
    package = {
        "tailored_cv.tex": tex.encode(),
        "tailored_cv.pdf": pdf,
        "job_description.txt": job.description.encode(),
        "job.json": json.dumps(
            {**job.model_dump(mode="json"), "assessment": assessment.model_dump()},
            ensure_ascii=False,
            indent=2,
        ).encode(),
        "changes_report.json": json.dumps(report, ensure_ascii=False, indent=2).encode(),
        "application_message.txt": message.encode(),
    }
    if letter:
        package["cover_letter.txt"] = text_letter.encode()
    folder.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".build-") as temp:
        staged = Path(temp) / "package"
        staged.mkdir(mode=0o700)
        for name, data in package.items():
            (staged / name).write_bytes(data)
        # Immutable revisions; replacing a stale draft never exposes partial documents.
        if folder.exists():
            archive=folder.parent/".history"/folder.name
            archive.mkdir(parents=True,exist_ok=True)
            folder.rename(archive/Path(temp).name.removeprefix(".build-"))
        staged.rename(folder)
