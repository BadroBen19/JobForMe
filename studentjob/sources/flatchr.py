from urllib.parse import quote
from ..geo import area
from ..models import Job
from ..text import clean
from .boards import day
from .feeds import Batch


class Flatchr:
    """Published vacancies endpoint. A dissemination date is separate from a job start date."""
    def __init__(self,tenant):
        self.tenant=tenant
        self.name="flatchr-"+tenant

    async def collect(self,net,cfg):
        url=f"https://careers.flatchr.io/company/{self.tenant}.json"
        data=(await net.fetch(url,interval=3)).json()
        batch=Batch()
        for item in data["items"]:
            if item.get("published") is False:
                continue
            try:
                v=item["vacancy"]
                loc=v.get("address") or {}
                desc="\n".join(clean(v[k]) for k in ("description","mission","profile") if v.get(k))
                link=f"https://careers.flatchr.io/company/{self.tenant}/vacancy/{quote(v['slug'],safe='')}/"
                j=Job(source=self.name,external_id=str(v["id"]),title=clean(v["title"]),
                      company=(v.get("company") or {}).get("name"),description=desc,full_description=bool(v.get("mission") or v.get("profile")),
                      contract=v.get("contract_type"),location=loc.get("locality"),postal_code=loc.get("postal_code"),
                      latitude=loc.get("location_lat") or None,longitude=loc.get("location_lng") or None,
                      qualifications=v.get("education_level"),published=day(item.get("created_at")),url=v.get("apply_url") or link)
                if area(j,cfg)[0]:
                    batch.jobs.append(j)
            except (ValueError,KeyError,TypeError):
                batch.invalid+=1
        # Only Teamtailor currently has verified pagination and inventory completeness.
        return batch
