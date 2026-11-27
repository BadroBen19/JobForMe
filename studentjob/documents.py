import json
import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from .tailoring import concepts, facts, requirements, reword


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
    return "".join(
        ESCAPES.get(c, c) for c in " ".join(text.split()) if unicodedata.category(c)[0] != "C"
    )


def sentence(duty):
    # A short first-person sentence is assembled only from the verified duty.
    lead = duty.split(",")[0].rstrip(".")
    if lead == "Accueil et service des clients":
        return "J’ai accueilli et servi les clients."
    verbs = {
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
    }.get(lead, "Parmi mes missions figurait celle-ci : " + lead + ".")


def content(profile, job, ranked):
    needs = concepts(job.description + " " + job.title) if job else set()
    skills = sorted(profile.skills, key=lambda s: len(concepts(s) & needs), reverse=True)
    qualities = sorted(profile.qualities, key=lambda s: len(concepts(s) & needs), reverse=True)
    used = []
    order = list(dict.fromkeys(f.role for f in ranked))
    heading = f"Candidature au poste de {job.title}" if job else "Emploi étudiant le week-end"
    summary = (
        sentence(ranked[0].text) + " " + AVAILABILITY
        if job
        else f"Étudiant en {profile.education[0].degree} à Lyon. " + AVAILABILITY
    )
    chunks = []
    expected = []

    def line(value, fmt=r"{}\par"):
        chunks.append(fmt.replace("@", escape(value)) if "@" in fmt else escape(value) + r"\par")
        expected.append(value)

    def section(title):
        line(title, r"\cvsection{@}")

    line(profile.name, r"{\fontsize{24}{28}\selectfont\bfseries @}\par")
    line(heading, r"\vspace{2pt}{\large\color{accent} @}\par")
    line(
        profile.address + "  •  " + profile.phone + "  •  " + profile.email,
        r"\vspace{4pt}{\small @}\par",
    )
    chunks.append(r"\vspace{3pt}{\color{accent}\rule{\linewidth}{0.6pt}}")
    section("Profil")
    line(summary)
    section("Compétences")
    line(" · ".join(skills[:4] if job else skills))
    line(" · ".join(qualities[:3]), r"{\small @}\par")
    section("Expérience professionnelle")
    for index, i in enumerate(order):
        e = profile.experience[i]
        line(e.role + (f" — {e.period}" if e.period else ""), r"\cvrole{@}")
        line(e.organization, r"{\small @}\par")
        group = [f for f in ranked if f.role == i]
        for fact in group[: (2 if index < 2 else 1)] if job else group:
            line(reword(fact.text), r"{\small @}\par")
            used.append(fact.id)
    section("Formation")
    for e in profile.education:
        line(e.degree + " — " + e.period, r"\cvrole{@}")
        line(e.school, r"{\small @}\par")
    section("Langues")
    line(" · ".join(k + " (" + v.lower() + ")" for k, v in profile.languages))
    return TEMPLATE.read_text().replace("@@BODY@@", "\n".join(chunks)), expected, used, skills


def compile_pdf(tex, expected):
    with tempfile.TemporaryDirectory(prefix="studentjob-tex-") as tmp:
        folder = Path(tmp)
        (folder / "cv.tex").write_text(tex)
        tectonic = os.getenv("TECTONIC")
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
                "".join(unicodedata.normalize("NFKC", s).split())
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


def build_packet(folder, profile, job, assessment, ranked, letter):
    tex, expected, used, skills = content(profile, job, ranked)
    pdf = compile_pdf(tex, expected)
    employer = job.company or "votre établissement"
    opening = f"Je vous adresse ma candidature pour le poste « {job.title} »"
    opening += f" au sein de votre équipe ({employer})." if job.company else "."
    degree = profile.education[0]
    match = sentence(ranked[0].text)
    message = (
        f"Bonjour,\n\n{opening} {match} Je suis disponible le samedi et le dimanche, "
        f"pour environ 15 heures par semaine.\n\nBien cordialement,\n{profile.name}\n"
    )
    text_letter = (
        f"Objet — Candidature au poste de {job.title}\n\nMadame, Monsieur,\n\n"
        f"{opening} Je poursuis un {degree.degree} à {degree.school}.\n\n"
        f"{match} "
        + (sentence(ranked[1].text) + " " if len(ranked) > 1 else "")
        + "\n\n"
        + AVAILABILITY
        + " Je serais heureux d’échanger avec vous sur les missions et l’organisation du poste."
        f"\n\nBien cordialement,\n{profile.name}\n"
    )
    report = {
        "target": job.title,
        "employer": job.company,
        "match": match + " " + assessment.parts["weekend"].reason + ".",
        "profile_sha256": profile.master_sha256,
        "evidence_in_order": used,
        "skills_in_order": skills,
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
        staged.rename(folder)
