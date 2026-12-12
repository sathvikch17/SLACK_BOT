"""
Find people to reach out to for a job, using Hunter.io's official API.

Only Hunter's API is used. No LinkedIn and no scraping of any website.

Budget (Hunter free plan = 50 credits a month, 1 credit per person found):
  - HIGH jobs:  up to 2 contacts (a recruiter + an engineering lead)
  - CHECK jobs: no Hunter credits. They get free "who to look for" role
                hints instead (see role_hints).

Every post also shows any contact the job posting itself names
(see named_in_posting); that text is already in the posting, so it is free.

PRIVACY: this repo is public, and GitHub Actions logs of public repos are
public too. Contacts are therefore NEVER printed, logged, or saved to
jobs.db. They only go into the Slack message.

Set the GitHub secret HUNTER_API_KEY to turn this on. Without it, jobs are
posted exactly as before, just without contacts.
"""
import os
import re
import requests

HUNTER_API = "https://api.hunter.io/v2"

CONTACTS_PER_HIGH = 2   # all Hunter credits go to HIGH jobs

# Domains for companies whose name alone is ambiguous or differs from the
# website. Anything not listed is looked up by company name.
COMPANY_DOMAINS = {
    "verkada": "verkada.com",
    "neuralink": "neuralink.com",
    "kairos power": "kairospower.com",
    "matx": "matx.com",
    "etched": "etched.com",
    "formlabs": "formlabs.com",
    "waabi": "waabi.ai",
    "skydio": "skydio.com",
    "1x technologies": "1x.tech",
    "whoop": "whoop.com",
    "zoox": "zoox.com",
    "becton dickinson": "bd.com",
    "openai": "openai.com",
    "amazon": "amazon.com",
    "axon": "axon.com",
    "rockwell automation": "rockwellautomation.com",
    "wing": "wing.com",
    "astranis": "astranis.com",
    "tenstorrent": "tenstorrent.com",
    "apple": "apple.com",
    "nvidia": "nvidia.com",
    "intel": "intel.com",
    "qualcomm": "qualcomm.com",
    "microsoft": "microsoft.com",
    "amd": "amd.com",
    "medtronic": "medtronic.com",
    "general motors": "gm.com",
    "dexcom": "dexcom.com",
    "stryker": "stryker.com",
    "garmin": "garmin.com",
    "samsara": "samsara.com",
    "waymo": "waymo.com",
    "lucid motors": "lucidmotors.com",
    "boston dynamics": "bostondynamics.com",
    "sonos": "sonos.com",
    "silicon labs": "silabs.com",
    "logitech": "logitech.com",
    "agility robotics": "agilityrobotics.com",
    "figure ai": "figure.ai",
    "apptronik": "apptronik.com",
    "oura": "ouraring.com",
    "peloton": "onepeloton.com",
    "eight sleep": "eightsleep.com",
    "physical intelligence": "physicalintelligence.company",
}

# Search 1: recruiters. Search 2: engineering leads for the embedded lane.
RECRUITER_SEARCH = {
    "department": "hr",
    "job_titles": "recruiter,recruiting,talent,university,campus",
}
ENGINEERING_SEARCH = {
    "job_titles": "firmware,embedded,hardware,electrical",
    "seniority": "senior,executive",
}


class HunterBudget:
    """Tracks this month's remaining Hunter credits for one bot run."""

    def __init__(self):
        self.api_key = os.getenv("HUNTER_API_KEY", "").strip()
        self.remaining = None
        self.enabled = bool(self.api_key)
        if self.enabled:
            self.remaining = self._fetch_remaining()
            if self.remaining is None:
                self.enabled = False

    def _fetch_remaining(self):
        # GET /v2/account is free.
        try:
            r = requests.get(f"{HUNTER_API}/account", params={"api_key": self.api_key}, timeout=20)
            r.raise_for_status()
            reqs = (r.json().get("data") or {}).get("requests") or {}
            pool = reqs.get("credits") or reqs.get("searches") or {}
            if "remaining" in pool:
                return float(pool["remaining"])
            return float(pool.get("available", 0)) - float(pool.get("used", 0))
        except Exception as e:
            print(f"Hunter: could not read credit balance ({type(e).__name__}); contacts off this run")
            return None

    def allowance(self, decision):
        """How many contacts we may look up for a job with this decision."""
        if not self.enabled or self.remaining is None:
            return 0
        if decision == "high":
            return int(min(CONTACTS_PER_HIGH, max(self.remaining, 0)))
        return 0

    def spend(self, n):
        if self.remaining is not None:
            self.remaining -= n


def _domain_search(api_key, company, extra, limit):
    params = {"api_key": api_key, "limit": limit, "type": "personal"}
    domain = COMPANY_DOMAINS.get((company or "").strip().lower())
    if domain:
        params["domain"] = domain
    else:
        params["company"] = company
    params.update(extra)

    r = requests.get(f"{HUNTER_API}/domain-search", params=params, timeout=20)
    if r.status_code in (400, 404, 422):
        return [], domain
    r.raise_for_status()
    data = r.json().get("data") or {}
    return data.get("emails") or [], data.get("domain") or domain


def _format(person, domain):
    name = " ".join(x for x in [person.get("first_name"), person.get("last_name")] if x) or "(name not listed)"
    title = person.get("position") or person.get("department") or "role not listed"
    email = person.get("value") or ""
    status = ((person.get("verification") or {}).get("status") or "").lower()
    conf = person.get("confidence")
    if status == "valid":
        quality = "verified"
    elif conf is not None:
        quality = f"{conf}% confidence"
    else:
        quality = "unverified"
    return {"name": name, "title": title, "email": email, "quality": quality, "domain": domain or ""}


def find_contacts(job, decision, budget):
    """
    Returns a list of contacts (dicts), possibly empty. Never prints them.
    Costs at most `budget.allowance(decision)` credits; Hunter charges only
    for people actually returned.
    """
    want = budget.allowance(decision)
    if want <= 0:
        return []

    company = job.get("company") or ""
    contacts, seen = [], set()

    def add(found, domain):
        for p in found:
            email = (p.get("value") or "").lower()
            if email and email not in seen and len(contacts) < want:
                seen.add(email)
                contacts.append(_format(p, domain))

    try:
        # 1) a recruiter
        found, domain = _domain_search(budget.api_key, company, RECRUITER_SEARCH, 1)
        add(found, domain)

        # 2) an engineering lead (HIGH only)
        if len(contacts) < want:
            found, domain = _domain_search(budget.api_key, company, ENGINEERING_SEARCH, 1)
            add(found, domain)

        # 3) no engineering lead found: a second recruiter instead.
        #    (Hunter counts a repeated search once per month, so the first
        #    recruiter is not charged again.)
        if len(contacts) < want:
            found, domain = _domain_search(budget.api_key, company, RECRUITER_SEARCH, 2)
            add(found, domain)
    except Exception as e:
        print(f"Hunter lookup failed ({type(e).__name__}); posting without contacts")

    budget.spend(len(contacts))
    return contacts


# ---------------------------------------------------------------------------
# Free extras: no API calls at all.
# ---------------------------------------------------------------------------

_NEW_GRAD_LEVELS = re.compile(r"grad|graduate|entry|early career|university|2026|2027|intern", re.I)


def role_hints(job, score):
    """Job titles worth searching for at this company. Costs nothing."""
    company = (job.get("company") or "").strip()
    if not company:
        return []
    level_text = " ".join((score or {}).get("level") or []) + " " + (job.get("title") or "")
    recruiter = "University Recruiter" if _NEW_GRAD_LEVELS.search(level_text) else "Technical Recruiter"
    lane = "Firmware" if "firmware" in (job.get("title") or "").lower() else "Embedded Software"
    return [f"{company} {recruiter}", f"{company} {lane} Engineering Manager"]


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# Addresses that are about benefits, legal, privacy or accessibility, not hiring.
_SKIP_EMAIL_RE = re.compile(
    r"accommodat|accessib|disabilit|privacy|eeo|equal|legal|benefit|payroll|"
    r"noreply|no-reply|donotreply|support@|help@|security@|abuse@|fraud|example\.com", re.I)

_NAME = r"([A-Z][a-z]+(?:[ -][A-Z][a-zA-Z'-]+){1,2})"
_NAME_RES = [
    re.compile(r"(?i:recruiter|hiring manager|hiring lead|point of contact|talent partner)\s*(?:is|:|-|–)\s*" + _NAME),
    re.compile(r"(?i:reach out to|contact|email|message|ask for)\s+" + _NAME + r"(?=\s*(?:at|\(|,|\.|-|–|$))"),
    re.compile(_NAME + r"\s*(?:,|-|–|\()\s*(?i:recruiter|technical recruiter|university recruiter|hiring manager|talent acquisition)"),
]
_NOT_NAMES = {"us", "our", "the", "human resources", "talent acquisition", "people team", "hr",
              "equal opportunity", "united states", "the team", "hiring team", "recruiting team"}


def named_in_posting(job, limit=2):
    """
    Contacts the job posting itself names (a recruiter, hiring manager, or
    hiring email). The text is already public in the posting; nothing is
    fetched and nothing is stored.
    """
    text = job.get("description") or ""
    if not text:
        return []
    found, seen = [], set()

    for rx in _NAME_RES:
        for m in rx.finditer(text):
            name = m.group(1).strip()
            if name.lower() in _NOT_NAMES or any(w.lower() in _NOT_NAMES for w in name.split()[:1]):
                continue
            if name.lower() not in seen:
                seen.add(name.lower())
                found.append(name)

    for m in _EMAIL_RE.finditer(text):
        email = m.group(0).rstrip(".")
        if _SKIP_EMAIL_RE.search(email) or email.lower() in seen:
            continue
        seen.add(email.lower())
        found.append(email)

    return found[:limit]
