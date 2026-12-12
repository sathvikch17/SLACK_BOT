import json
import datetime
import os
import re
import time

from db import (
    init_db, job_exists, save_job, get_last_source_run, set_last_source_run,
    get_evaluation, set_evaluation, delete_evaluation,
)
from slack_notifier import post_job_to_slack, post_status_to_slack
from contacts import HunterBudget, find_contacts, named_in_posting, role_hints
from filters import is_us_location, title_matches, title_hard_reject, excluded_company, score_job
from sources import (
    fetch_description,
    fetch_remoteok_jobs,
    fetch_remotive_jobs,
    fetch_jobicy_jobs,
    fetch_himalayas_jobs,
    fetch_hn_whoishiring_jobs,
    fetch_greenhouse_jobs,
    fetch_lever_jobs,
    fetch_smartrecruiters_jobs,
    fetch_icims_jobs,
    fetch_workday_jobs,
    fetch_oracle_jobs,
    fetch_google_jobs,
    fetch_apple_jobs,
    fetch_amd_jobs,
    fetch_qualcomm_jobs,
    fetch_microsoft_jobs,
    fetch_globalfoundries_jobs,
    fetch_synopsys_jobs,
    fetch_radancy_jobs,
    fetch_generic_html_jobs,
    fetch_ashby_jobs,
    fetch_amazon_jobs
)

STATE_FILE = "bot_state.json"


def log(msg):
    with open("run_log.txt", "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now()} | {msg}\n")


def load_companies():
    with open("companies.json", "r", encoding="utf-8") as f:
        return json.load(f)


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"last_new_job_time": None}

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"last_new_job_time": None}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f)


def hours_since(timestamp_str):
    if not timestamp_str:
        return None

    last_time = datetime.datetime.fromisoformat(timestamp_str)
    now = datetime.datetime.now()
    delta = now - last_time
    return delta.total_seconds() / 3600.0


def make_key(job):
    company = job["company"].strip().lower()
    title = job["title"].strip().lower()
    location = job["location"].strip().lower()
    url = job["url"].strip().lower()
    return f"{company}|{title}|{location}|{url}"


def should_run_now(company_record):
    """
    Sources with a polite-use limit (e.g. Remotive asks for <= 4 calls/day) set
    "run_every_hours" in companies.json. GitHub starts the scheduled workflow
    irregularly (every ~4-12 h in practice), so instead of looking at the
    clock we check how long ago this source was last fetched (stored in
    jobs.db, which the workflow commits back after each run).
    """
    every = float(company_record.get("run_every_hours") or 0)
    if every <= 1:
        return True

    last = get_last_source_run(company_record["company"])
    if not last:
        return True

    elapsed_h = (
        datetime.datetime.utcnow() - datetime.datetime.fromisoformat(last)
    ).total_seconds() / 3600.0
    return elapsed_h >= every


def mark_source_run(company_record):
    if float(company_record.get("run_every_hours") or 0) > 1:
        set_last_source_run(
            company_record["company"],
            datetime.datetime.utcnow().isoformat(timespec="seconds"),
        )


def fetch_jobs_for_company(company_record):
    source_type = company_record["source_type"]
    token = company_record.get("token", "")
    company_name = company_record["company"]
    search_terms = company_record.get("search_terms")

    if source_type == "greenhouse":
        return fetch_greenhouse_jobs(token, company_name)

    if source_type == "lever":
        return fetch_lever_jobs(token, company_name)

    if source_type == "smartrecruiters":
        return fetch_smartrecruiters_jobs(token, company_name)

    if source_type == "icims":
        return fetch_icims_jobs(token, company_name)

    if source_type == "workday":
        return fetch_workday_jobs(token, company_name, search_terms)

    if source_type == "remoteok":
        return fetch_remoteok_jobs(search_terms)

    if source_type == "remotive":
        return fetch_remotive_jobs(search_terms)

    if source_type == "jobicy":
        return fetch_jobicy_jobs(search_terms)

    if source_type == "himalayas":
        return fetch_himalayas_jobs(search_terms)

    if source_type == "hn_whoishiring":
        return fetch_hn_whoishiring_jobs()


    if source_type == "oracle":
        return fetch_oracle_jobs(token, company_name)
    
    if source_type == "google":
        return fetch_google_jobs(token, company_name)

    if source_type == "applejobs":
        return fetch_apple_jobs(token, company_name)
    
    if source_type == "amd":
        return fetch_amd_jobs(token, company_name)

    if source_type == "qualcomm":
        return fetch_qualcomm_jobs(token, company_name)
    
    if source_type == "microsoft":
        return fetch_microsoft_jobs(token, company_name)
    
    if source_type == "globalfoundries":
        return fetch_globalfoundries_jobs(token, company_name)
    
    if source_type == "synopsys":
        return fetch_synopsys_jobs(token, company_name)
    
    if source_type == "radancy":
        return fetch_radancy_jobs(token, company_name)

    if source_type == "generic_html":
        return fetch_generic_html_jobs(token, company_name)

    if source_type == "ashby":
        return fetch_ashby_jobs(token, company_name)

    if source_type == "amazon":
        return fetch_amazon_jobs(token, company_name)

    raise ValueError(f"Unsupported source_type: {source_type}")


# Sources where a blank location usually means "remote / not specified"
# rather than "outside the US", so we let those through.
LENIENT_LOCATION_SOURCES = {
    "smartrecruiters", "workday", "applejobs", "qualcomm",
    "remoteok", "hn_whoishiring",
}

# Slack incoming webhooks allow ~1 message/second. Cap posts per run so a
# big backlog does not get rate-limited. Jobs over the cap are kept as
# "held" and posted on the next run.
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN", "150"))
SECONDS_BETWEEN_POSTS = 1.1

# Tiers: companies marked "tier": "mnc" in companies.json are only posted
# when no startup / mid-size job qualified in this run, or after waiting
# MNC_MAX_HOLD_HOURS.
DECISION_ORDER = {"high": 0, "check": 1}

# A held MNC job is posted anyway once it has waited this long.
MNC_MAX_HOLD_HOURS = 24


def held_hours(score):
    since = score.get("held_since")
    if not since:
        return 0.0
    delta = datetime.datetime.utcnow() - datetime.datetime.fromisoformat(since)
    return delta.total_seconds() / 3600.0


def company_tier(company_record):
    return "mnc" if company_record.get("tier") == "mnc" else "startup_mid"


def passes_location(job):
    us_ok = is_us_location(job.get("location", ""))
    if job.get("source", "") in LENIENT_LOCATION_SOURCES:
        return us_ok or job.get("location", "") == ""
    return us_ok


def evaluate(job):
    """Fetch the description if needed and score the job."""
    if not (job.get("description") or "").strip():
        try:
            job["description"] = fetch_description(job)
        except Exception as e:
            print(f"   description fetch failed for {job['title']}: {e}")
            job["description"] = ""
    return score_job(job)


def main():
    log("=== RUN STARTED ===")

    init_db()
    companies = load_companies()
    state = load_state()

    seen_runtime = set()
    candidates = []   # (tier, job, score, key)

    total_fetched = 0
    total_title_matched = 0
    total_qualified = 0
    total_posted = 0
    held = 0
    any_new_jobs = False

    for company_record in companies:
        company_name = company_record["company"]

        if company_record.get("enabled") is False:
            continue

        if not should_run_now(company_record):
            print(f"{company_name}: skipped (run_every_hours)")
            continue

        tier = company_tier(company_record)

        try:
            jobs = fetch_jobs_for_company(company_record)
            mark_source_run(company_record)
            print(f"{company_name}: {len(jobs)} jobs fetched")
            log(f"{company_name}: fetched={len(jobs)}")
            total_fetched += len(jobs)
        except Exception as e:
            print(f"{company_name} failed: {e}")
            log(f"ERROR | {company_name} | {e}")
            continue

        for job in jobs:
            try:
                title = job.get("title") or ""

                # Cheap checks first, before any extra requests.
                if not title_matches(title):
                    continue
                if excluded_company(job.get("company")) or title_hard_reject(title):
                    continue
                if not passes_location(job):
                    continue

                total_title_matched += 1
                key = make_key(job)

                if job_exists(key):
                    continue

                runtime_key = (
                    job["company"].strip().lower(),
                    title.strip().lower(),
                    job["location"].strip().lower(),
                )
                if runtime_key in seen_runtime:
                    continue
                seen_runtime.add(runtime_key)

                previous = get_evaluation(key)
                if previous and previous["decision"] == "skip":
                    continue

                if previous and previous["decision"] in ("high", "check"):
                    score = previous            # held from an earlier run
                else:
                    score = evaluate(job)
                    if score["decision"] == "skip":
                        set_evaluation(key, score)
                        print(f"   skip: {title} | {score['reason']}")
                        continue

                total_qualified += 1
                candidates.append((tier, job, score, key))
                print(f"   {score['decision'].upper()} ({tier}): {job['company']} | {title}")

            except Exception as e:
                print(f"   error scoring {job.get('title')}: {e}")
                log(f"ERROR | {company_name} | {job.get('title')} | {e}")

    # ---- Priority: startups / mid-size first; MNCs only if none qualified,
    #      or once an MNC job has been held for MNC_MAX_HOLD_HOURS. ----
    priority = [c for c in candidates if c[0] != "mnc"]
    mnc = [c for c in candidates if c[0] == "mnc"]

    if priority:
        waited = [c for c in mnc if held_hours(c[2]) >= MNC_MAX_HOLD_HOURS]
        still_waiting = [c for c in mnc if c not in waited]
        to_post, to_hold = priority, still_waiting
        print(f"\n{len(priority)} startup/mid-size jobs qualified; "
              f"{len(waited)} MNC jobs waited {MNC_MAX_HOLD_HOURS}h+ and post after them; "
              f"holding {len(still_waiting)} MNC jobs.")
    else:
        waited = []
        to_post, to_hold = mnc, []
        print(f"\nNo startup/mid-size jobs qualified; posting {len(mnc)} MNC jobs.")

    # Startups (HIGH, then CHECK) first; MNC jobs that waited long enough last.
    to_post.sort(key=lambda c: DECISION_ORDER.get(c[2]["decision"], 9))
    waited.sort(key=lambda c: DECISION_ORDER.get(c[2]["decision"], 9))
    to_post = to_post + waited

    hunter = HunterBudget()
    if hunter.enabled:
        print(f"Hunter contacts on ({int(hunter.remaining)} credits left this month)")

    for i, (tier, job, score, key) in enumerate(to_post):
        if total_posted >= MAX_POSTS_PER_RUN:
            to_hold.extend(to_post[i:])
            break

        if total_posted > 0:
            time.sleep(SECONDS_BETWEEN_POSTS)

        # Contacts are looked up only for jobs actually being posted, and are
        # never printed or saved (public repo + public Actions logs).
        contacts = find_contacts(job, score["decision"], hunter)
        named = named_in_posting(job)
        # Role hints for CHECK jobs, and for HIGH jobs where Hunter found no one.
        hints = role_hints(job, score) if not contacts else []

        try:
            post_job_to_slack(job, channel_type="all", score=score, tier=tier,
                              contacts=contacts, named=named, hints=hints)
        except Exception as e:
            print(f"Slack post failed for {job['title']}: {e}")
            log(f"ERROR | slack | {job['company']} | {job['title']} | {e}")
            to_hold.append((tier, job, score, key))
            continue

        save_job(job["company"], job["title"], job["location"], job["url"], key, job["source"])
        delete_evaluation(key)
        total_posted += 1
        any_new_jobs = True
        log(f"POSTED {score['decision'].upper()} | {tier} | {job['company']} | {job['title']} | {job['location']}")

    # Held jobs keep their score so the next run does not re-fetch them.
    now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds")
    for tier, job, score, key in to_hold:
        score.setdefault("held_since", now_iso)
        set_evaluation(key, score)
        held += 1

    print("\nRun summary")
    print("-----------")
    print("Total fetched:", total_fetched)
    print("Title matched (new + old):", total_title_matched)
    print("Qualified:", total_qualified)
    print("Posted:", total_posted)
    print("Held for a later run:", held)

    if total_posted == 0:
        msg = "No new jobs in this run."
        print(msg)
        post_status_to_slack(msg)

    if any_new_jobs:
        state["last_new_job_time"] = datetime.datetime.now().isoformat()
        save_state(state)

    log(f"Run finished | fetched={total_fetched} title_matched={total_title_matched} "
        f"qualified={total_qualified} posted={total_posted} held={held}")


if __name__ == "__main__":
    main()
