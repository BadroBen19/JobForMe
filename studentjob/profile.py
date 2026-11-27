"""Read the supplied CV dialect as text. The original TeX is never executed."""

import hashlib
import os
import re
from pathlib import Path

from .models import Model


class Experience(Model):
    role: str
    organization: str
    period: str
    duties: list[str]


class Education(Model):
    degree: str
    period: str
    school: str


class Profile(Model):
    name: str
    phone: str
    email: str
    address: str
    education: list[Education]
    experience: list[Experience]
    skills: list[str]
    technical_skills: list[str]
    qualities: list[str]
    languages: list[tuple[str, str]]
    availability: list[tuple[str, str]]
    projects: list[str]
    certifications: list[str]
    master_sha256: str


def parse_master(data: bytes) -> Profile:
    text = data.decode("utf-8").split(r"\begin{document}", 1)[1]
    text = re.sub(r"(?m)(?<!\\)%.*$", "", text)

    def capture(pattern, block=text):
        match = re.search(pattern, block, re.S)
        if not match:
            raise ValueError("Unsupported master CV layout")
        return match.group(1).strip()

    roles = re.findall(
        r"\\job\{([^{}]+)\}\{([^{}]+)\}\{([^{}]*)\}\s*\\begin\{itemize\}(.*?)\\end\{itemize\}",
        text,
        re.S,
    )
    experience = [
        Experience(role=r, organization=o, period=p, duties=re.findall(r"\\item\s+([^\n]+)", b))
        for r, o, p, b in roles
    ]
    education = [
        Education(degree=d, period=p.replace("--", "–"), school=s)
        for d, p, s in re.findall(
            r"\{\\bfseries ([^{}]+)\}\\hfill\{\\color\{muted\}\\small ([^{}]+)\}\\\\\s*\{\\color\{muted\}\\small ([^{}]+)\}",
            text,
        )
    ]
    skills = [
        s.strip()
        for s in re.findall(r"\\hspace\{6pt\}([^&\\\n]+)", text.split(r"\begin{tabular}")[1])
    ]
    name = capture(r"\\color\{side\}\\bfseries ([^{}]+?)\\color\{accent\}([^{}]+)\}")
    surname = capture(r"\\color\{side\}\\bfseries [^{}]+?\\color\{accent\}([^{}]+)\}")
    languages = re.findall(r"\\textbf\{([^{}]+)\}\\hfill\{\\color\{sidemuted\}([^{}]+)\}", text)
    if not all([experience, education, skills, languages]) or any(not e.duties for e in experience):
        raise ValueError("Incomplete master CV extraction")
    tech = [s for s in skills if "informati" in s.lower()]
    tech.extend(d for e in experience for d in e.duties if "web" in d.lower())
    return Profile(
        name=name + " " + surname,
        phone=capture(r"\\contact\{\\faPhone\*\}\{([^{}]+)\}"),
        email=capture(r"\\href\{mailto:([^{}]+)\}"),
        address=capture(r"\\contact\{\\faMapMarker\*\}\{([^{}]+)\}").replace(r"\\", ", "),
        experience=experience,
        education=education,
        skills=skills,
        technical_skills=tech,
        qualities=re.findall(r"\\point\{([^{}]+)\}", text),
        languages=languages,
        availability=re.findall(r"\\dispo\{([^{}]+)\}\{([^{}]+)\}", text),
        projects=[],
        certifications=re.findall(r"\\permis\{([^{}]+)\}", text),
        master_sha256=hashlib.sha256(data).hexdigest(),
    )


def initialize(source: Path, root: Path):
    data = source.read_bytes()
    profile = parse_master(data)
    folder = root / "resume"
    folder.mkdir(exist_ok=True, mode=0o700)
    target = folder / "master_cv.tex"
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError("A different master CV already exists")
    else:
        with target.open("xb") as f:
            f.write(data)
    target.chmod(0o400)
    output = folder / "candidate.json"
    tmp = folder / "candidate.json.tmp"
    tmp.write_text(profile.model_dump_json(indent=2) + "\n")
    os.replace(tmp, output)
    output.chmod(0o600)
    return profile


def load_profile(root: Path):
    data = (root / "resume/master_cv.tex").read_bytes()
    profile = parse_master(data)
    stored = Profile.model_validate_json((root / "resume/candidate.json").read_bytes())
    if profile != stored:
        raise ValueError("Master/profile mismatch")
    return profile
