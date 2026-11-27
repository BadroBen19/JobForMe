"""Local import of an authorized schema.org JobPosting export. No URL is fetched."""

from datetime import date

from ..models import Job
from ..text import clean


def from_schema(data, source, observed):
    if data.get("@type") != "JobPosting":
        raise ValueError("Expected JobPosting")
    org = data.get("hiringOrganization") or {}
    place = data.get("jobLocation") or {}
    if isinstance(place, list):
        if len(place) != 1:
            raise ValueError("Choose the applicable workplace before importing")
        place = place[0]
    addr = place.get("address") or {}
    geo = place.get("geo") or {}
    identity = data.get("identifier") or data.get("@id") or data.get("url")
    if isinstance(identity, dict):
        identity = identity.get("value")
    salary = data.get("baseSalary")
    if isinstance(salary, dict):
        val = salary.get("value")
        if isinstance(val, dict):
            amount = val.get("value") or "–".join(
                str(val[k]) for k in ("minValue", "maxValue") if val.get(k) is not None
            )
            salary = " ".join(
                str(x) for x in (amount, salary.get("currency"), val.get("unitText")) if x
            )
        else:
            salary = " ".join(str(x) for x in (val, salary.get("currency")) if x)

    def terms(key):
        value = data.get(key)
        if isinstance(value, list):
            return ", ".join(clean(v) for v in value if isinstance(v, str)) or None
        if isinstance(value, str):
            return clean(value) or None
        return None

    return Job(
        source=source,
        external_id=str(identity) if identity else "",
        title=clean(data["title"]),
        company=clean(org.get("name")) or None,
        description=clean(data["description"]),
        full_description=True,
        location=addr.get("addressLocality"),
        postal_code=addr.get("postalCode"),
        latitude=geo.get("latitude"),
        longitude=geo.get("longitude"),
        contract=terms("employmentType"),
        working_days=terms("workHours"),
        experience=terms("experienceRequirements"),
        qualifications=terms("qualifications") or terms("educationRequirements"),
        salary=str(salary) if salary else None,
        published=date.fromisoformat(data["datePosted"][:10]) if data.get("datePosted") else None,
        expires=date.fromisoformat(data["validThrough"][:10]) if data.get("validThrough") else None,
        url=data["url"],
        collected=observed,
    )
