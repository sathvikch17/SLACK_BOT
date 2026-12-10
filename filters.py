"""
Job scoring rules for an entry-level embedded / firmware job search.

Pipeline (see main.py):
  1. title_matches()        cheap title check, before any extra requests
  2. title_hard_reject()    level / wrong-lane / intern titles and excluded companies
  3. score_job()            full check on title + description:
       - any negative keyword            -> "skip"
       - level word + >= 2 skill keywords -> "high"
       - >= 1 skill keyword               -> "check"
       - otherwise                        -> "skip"
     Soft flags never drop a job; they are shown in the Slack post.

Edit the lists below to tune what gets posted.
"""
import re


def _rx(patterns, flags=re.IGNORECASE):
    return [(label, re.compile(p, flags)) for label, p in patterns]


# ---------------------------------------------------------------------------
# 1. TITLES (any one of these must match the job title)
#    Covers: Firmware Engineer (I), Software Engineer I - Firmware, Junior /
#    Associate Firmware or Embedded Software Engineer, Embedded Software
#    Engineer I, Software Engineer - Embedded Systems (Entry Level), Embedded
#    Firmware Engineer, Embedded Systems Engineer, Early Career / New Grad /
#    2027 New Grad Firmware, Embedded Firmware Test Engineer,
#    Hardware/Firmware Engineer.
# ---------------------------------------------------------------------------
_TITLE_LANE = re.compile(r"\b(firmware|embedded)\b", re.IGNORECASE)
_TITLE_ROLE = re.compile(r"\b(engineer|engineering|developer|programmer|grad|graduate)\b", re.IGNORECASE)


def title_matches(title: str) -> bool:
    t = title or ""
    return bool(_TITLE_LANE.search(t) and _TITLE_ROLE.search(t))


# ---------------------------------------------------------------------------
# 2. SKILL KEYWORDS (counted in title + description)
# ---------------------------------------------------------------------------
SKILL_PATTERNS = _rx([
    # Core
    ("STM32", r"\bstm32"),
    ("ARM Cortex-M", r"\bcortex[- ]?m\d*\b"),
    ("bare-metal", r"\bbare[- ]?metal\b"),
    ("register-level", r"\bregister[- ]level\b"),
    ("embedded C", r"\bembedded c\b(?!\+\+|#)|\bembedded c/c\+\+"),
    ("microcontroller", r"\bmicro-?controllers?\b"),
    ("MCU", r"\bmcus?\b"),
    # Interfaces
    ("UART", r"\buarts?\b"),
    ("SPI", r"\bspi\b"),
    ("I2C", r"\bi2c\b|\bi²c\b|\biic\b"),
    ("GPIO", r"\bgpios?\b"),
    ("DMA", r"\bdma\b"),
    ("interrupts", r"\binterrupts?\b"),
    ("NVIC", r"\bnvic\b"),
    # RTOS
    ("Zephyr", r"\bzephyr\b"),
    ("FreeRTOS", r"\bfreertos\b"),
    ("RTOS", r"\brtos\b"),
    # Hardware
    ("board bring-up", r"\bbring[- ]?up\b"),
    ("oscilloscope", r"\boscilloscopes?\b"),
    ("logic analyzer", r"\blogic analy[sz]ers?\b"),
    ("SWD", r"\bswd\b"),
    ("JTAG", r"\bjtag\b"),
    ("schematics", r"\bschematics?\b"),
    ("datasheets", r"\bdata ?sheets?\b"),
    ("KiCad", r"\bkicad\b"),
    # Platforms
    ("ESP32", r"\besp32\b"),
    ("sensor integration", r"\bsensor integration\b"),
    ("IoT", r"\biot\b"),
    ("WiFi telemetry", r"\bwi-?fi\b.{0,40}\btelemetry\b|\btelemetry\b.{0,40}\bwi-?fi\b"),
    # Secondary (Linux / vision)
    ("Jetson", r"\bjetson\b"),
    ("embedded Linux", r"\bembedded linux\b"),
    ("Raspberry Pi", r"\braspberry pi\b"),
    ("device tree", r"\bdevice[- ]tree\b"),
    ("systemd", r"\bsystemd\b"),
    ("camera sync", r"\bcamera sync"),
    ("sensor fusion", r"\bsensor fusion\b"),
])

MIN_SKILLS_HIGH = 2
MIN_SKILLS_CHECK = 1


# ---------------------------------------------------------------------------
# 3. LEVEL WORDS (boost)
# ---------------------------------------------------------------------------
LEVEL_PATTERNS = _rx([
    ("new grad", r"\bnew[- ]grad(uate)?s?\b"),
    ("recent graduate", r"\brecent(ly)? grad(uate|uated)?s?\b"),
    ("entry level", r"\bentry[- ]level\b"),
    ("early career", r"\bearly[- ]career\b"),
    ("0-2 years", r"\b0\s*(-|–|to)\s*2\+?\s*(years|yrs)\b"),
    ("0-3 years", r"\b0\s*(-|–|to)\s*3\+?\s*(years|yrs)\b"),
    ("1-3 years", r"\b1\s*(-|–|to)\s*3\+?\s*(years|yrs)\b"),
    ("internships count", r"\binternships?\b.{0,60}\b(count|considered|qualify)\b"),
    ("coursework or projects", r"\bcoursework\b"),
    ("projects, hobbies", r"\bprojects?,?\s*(and|or)?\s*hobb(y|ies)\b|\bhobby projects?\b"),
    ("December 2026", r"\bdec(ember)?\.?\s*2026\b"),
    ("2027 graduates", r"\b2027\b.{0,20}\bgrad(uate|uates|uating|s)?\b|\bgrad(uate|uates|uating)?\b.{0,20}\b2027\b"),
])

# Level words that only count when they are in the TITLE (descriptions often
# say things like "we hire at junior and senior levels").
TITLE_LEVEL_PATTERNS = _rx([
    ("junior", r"\bjunior\b|\bjr\.?\b"),
    ("associate", r"\bassociate\b"),
    ("Engineer I", r"\b(engineer|developer)\s*(i|1)\b(?!\w)"),
    ("entry level", r"\bentry\b"),
])


# ---------------------------------------------------------------------------
# 4. NEGATIVES (drop automatically)
# ---------------------------------------------------------------------------
# Checked against the TITLE only.
TITLE_NEGATIVE_PATTERNS = _rx([
    ("senior-level title", r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|architect|distinguished)\b"),
    ("wrong lane (FPGA/RTL/ASIC)", r"\b(fpga|rtl|vhdl|verilog|asic|uvm)\b"),
    ("intern / co-op", r"\b(intern|internship|co-?op)\b|\bsummer\s*2027\b"),
])

# Checked against the DESCRIPTION (and title).
TEXT_NEGATIVE_PATTERNS = _rx([
    ("5+ years required", r"\b([5-9]|1\d)\s*\+\s*(years|yrs)\b|\b([5-9]|1\d)\s*(or more|plus)\s*(years|yrs)\b|\bminimum (of )?([5-9]|1\d)\s*(years|yrs)\b|\bat least ([5-9]|1\d)\s*(years|yrs)\b"),
    ("US citizenship", r"\bu\.?\s?s\.?\s+citizen(s|ship)?\b|\bus citizen(s|ship)?\b|\bunited states citizen(s|ship)?\b"),
    ("US person", r"\bu\.?\s?s\.?\s+persons?\b"),
    ("green card", r"\bgreen card\b"),
    ("permanent resident", r"\bpermanent residen(t|ts|cy)\b"),
    ("ITAR", r"\bitar\b"),
    ("security clearance", r"\bsecurity clearance\b|\bclearance (is )?required\b|\bactive (secret |ts |top secret )?clearance\b|\bts/sci\b|\btop secret\b"),
    ("no sponsorship (now or future)", r"sponsor\w*[^.]{0,100}\bnow or in the future\b|\bnow or in the future\b[^.]{0,100}sponsor\w*"),
    ("will not sponsor", r"\bwill not (provide |offer )?sponsor"),
    ("needs indefinite/permanent work auth", r"\b(indefinite|permanent)\s+(u\.?s\.?\s+)?work authori[sz]ation\b"),
    ("defense (warfighter)", r"\bwarfighters?\b"),
])
# Case-sensitive (so "trade secret" or "dod" inside words do not match).
TEXT_NEGATIVE_PATTERNS += _rx([
    ("Secret clearance", r"\bSecret\b"),
    ("defense (DoD)", r"\bDoD\b"),
], flags=0)

# Excluded employers (defense and space). Matched against the company name.
EXCLUDED_COMPANIES = [
    "anduril", "lockheed", "l3harris", "l3 harris", "raytheon", "rtx",
    "northrop", "shield ai", "booz allen", "spacex", "blue origin",
]


# ---------------------------------------------------------------------------
# 5. SOFT FLAGS (keep, but tag in Slack)
# ---------------------------------------------------------------------------
SOFT_FLAG_PATTERNS = _rx([
    ("export control", r"\bexport control"),
    ("visa sponsorship not available (OK for OPT, risky for H-1B)",
     r"\b(visa )?sponsorship (is )?not (available|offered|provided)\b|\b(unable|not able) to sponsor\b|\bdoes not (offer|provide) (visa )?sponsorship\b|\bno (visa )?sponsorship\b"),
    ("contract role, confirm W-2 for OPT", r"\bc2c\b|\bcorp[- ]to[- ]corp\b|\bw-?2\b|\bcontract[- ]to[- ]hire\b|\bcontract (role|position|assignment|basis)\b|\b\d+\s*(month|mo)\s*contract\b"),
    ("3+ years asked (stretch)", r"\b[34]\s*\+\s*(years|yrs)\b|\b[34]\s*(or more|plus)\s*(years|yrs)\b"),
])
SOFT_FLAG_PATTERNS += _rx([("EAR (export)", r"\bEAR\b")], flags=0)

STAFFING_FIRMS = [
    "randstad", "aerotek", "teksystems", "insight global", "kforce", "robert half",
    "actalent", "apex systems", "collabera", "kelly services", "adecco",
    "manpower", "experis", "jobot", "cybercoders", "motion recruitment",
    "beacon hill", "hays", "modis", "akkodis", "yoh", "pinnacle group",
]


def _hits(patterns, text):
    return [label for label, rx in patterns if rx.search(text)]


def excluded_company(company: str) -> bool:
    c = (company or "").lower()
    return any(name in c for name in EXCLUDED_COMPANIES)


def title_hard_reject(title: str):
    """Return the reason string if the title alone rules the job out."""
    hits = _hits(TITLE_NEGATIVE_PATTERNS, title or "")
    return hits[0] if hits else None


def score_job(job: dict) -> dict:
    """
    Returns {"decision": "high"|"check"|"skip", "reason", "skills", "level", "flags"}.
    """
    title = job.get("title") or ""
    desc = job.get("description") or ""
    company = job.get("company") or ""
    text = f"{title}\n{desc}"

    result = {"decision": "skip", "reason": "", "skills": [], "level": [], "flags": []}

    if not title_matches(title):
        result["reason"] = "title not in embedded/firmware lane"
        return result

    if excluded_company(company):
        result["reason"] = "excluded company (defense/space)"
        return result

    reject = title_hard_reject(title)
    if reject:
        result["reason"] = reject
        return result

    negatives = _hits(TEXT_NEGATIVE_PATTERNS, text)
    if negatives:
        result["reason"] = "negative: " + ", ".join(negatives)
        return result

    skills = _hits(SKILL_PATTERNS, text)
    level = _hits(LEVEL_PATTERNS, text)
    level += [l for l in _hits(TITLE_LEVEL_PATTERNS, title) if l not in level]
    flags = _hits(SOFT_FLAG_PATTERNS, text)

    comp_l = company.lower()
    if any(f in comp_l or f in desc.lower()[:600] for f in STAFFING_FIRMS):
        flags.append("staffing agency, confirm W-2 for OPT")

    result.update(skills=skills, level=level, flags=flags)

    if not desc.strip():
        # Title matched and passed title checks, but we could not read the
        # posting, so send it for a manual look rather than drop it.
        result["decision"] = "check"
        result["flags"] = flags + ["could not read the job description"]
        result["reason"] = "no description"
        return result

    if level and len(skills) >= MIN_SKILLS_HIGH:
        result["decision"] = "high"
    elif len(skills) >= MIN_SKILLS_CHECK:
        result["decision"] = "check"
    else:
        result["reason"] = "no skill keywords in posting"

    return result


def is_us_location(location: str) -> bool:
    if not location:
        return False

    loc = location.lower().strip()

    non_us_country_keywords = [
        "australia",
        "canada",
        "india",
        "thailand",
        "finland",
        "germany",
        "poland",
        "japan",
        "taiwan",
        "singapore",
        "united kingdom",
        "ireland",
        "israel",
        "china",
        "korea",
        "netherlands",
        "france",
        "spain",
        "italy",
        "portugal",
        "romania",
        "malaysia",
        "vietnam",
        "argentina",
        "costa rica",
        "mexico",
        "brazil"
    ]

    if any(country in loc for country in non_us_country_keywords):
        return False

    non_us_city_keywords = [
        "hyderabad",
        "bengaluru",
        "bangalore",
        "pune",
        "mumbai",
        "noida",
        "gurgaon",
        "tokyo",
        "toronto",
        "vancouver",
        "ottawa",
        "montreal",
        "munich",
        "dublin",
        "eindhoven",
        "seoul",
        "shanghai",
        "beijing",
        "taipei",
        "hshinchu",
        "hsinchu",
        "penang",
        "singapore",
        "warsaw",
        "iasi",
        "cork"
    ]

    if any(city in loc for city in non_us_city_keywords):
        return False

    us_keywords = [
        "united states",
        "usa",
        "u.s.",
        "us remote",
        "remote us",
        "remote - us",
        "united states - remote",
        "california",
        "texas",
        "massachusetts",
        "minnesota",
        "michigan",
        "south carolina",
        "illinois",
        "georgia",
        "new york",
        "new jersey",
        "oregon",
        "washington",
        "virginia",
        "north carolina",
        "colorado",
        "arizona",
        "utah",
        "idaho",
        "florida",
        "ohio",
        "pennsylvania",
        "maryland",
        "district of columbia",
        "san francisco",
        "santa clara",
        "austin",
        "boston",
        "milpitas",
        "irvine",
        "san jose",
        "rochester",
        "sunnyvale",
        "el paso",
        "hillsboro",
        "mountain view",
        "costa mesa",
        "reston",
        "lexington",
        "south san francisco",
        "fremont",
        "phoenix",
        "fort collins",
        "quincy",
        "duluth",
        "cupertino",
        "folsom",
        "secaucus",
        "longmont",
        "boxborough",
        "bellevue"
    ]

    if any(keyword in loc for keyword in us_keywords):
        return True

    us_state_abbreviations = {
        "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga",
        "hi", "id", "il", "in", "ia", "ks", "ky", "la", "me", "md",
        "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj",
        "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa", "ri", "sc",
        "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy",
        "dc"
    }

    separators = [",", ";", "|", "/", "-"]

    normalized = loc
    for sep in separators:
        normalized = normalized.replace(sep, ",")

    parts = [
        part.strip().replace(".", "")
        for part in normalized.split(",")
        if part.strip()
    ]

    if any(part in us_state_abbreviations for part in parts):
        return True

    return False