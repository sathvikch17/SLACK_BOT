import json
import datetime
import os
import re
import time

from db import init_db, job_exists, save_job, get_last_source_run, set_last_source_run
from slack_notifier import post_job_to_slack, post_status_to_slack
from filters import is_relevant_role, get_seniority_bucket, is_us_location, TITLE_PATTERNS
from sources import (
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


_TITLE_REGEXES = [re.compile(p) for p in TITLE_PATTERNS]


def is_relevant_title_fast(title):
    t = (title or "").lower()
    return any(rx.search(t) for rx in _TITLE_REGEXES)


# Sources where a blank location usually means "remote / not specified"
# rather than "outside the US", so we let those through.
LENIENT_LOCATION_SOURCES = {
    "smartrecruiters", "workday", "applejobs", "qualcomm",
    "remoteok", "hn_whoishiring",
}

# Slack incoming webhooks allow ~1 message/second. Cap posts per run so a
# big backlog (e.g. the first run after adding new keywords/sources) does not
# get rate-limited. Jobs over the cap are NOT saved to the DB, so they are
# simply posted on the next hourly run.
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN", "150"))
SECONDS_BETWEEN_POSTS = 1.1

TECHNICAL_ASSOCIATE_TERMS = [
    "verification", "rtl", "asic", "embedded", "hardware", "soc", "cpu",
    "formal", "firmware", "rtos", "fpga", "software",
]


def main():
    log("=== RUN STARTED ===")

    init_db()
    companies = load_companies()
    state = load_state()

    seen_runtime = set()

    total_fetched = 0
    total_matched = 0
    total_posted = 0
    deferred = 0
    any_new_jobs = False

    for company_record in companies:
        company_name = company_record["company"]

        if company_record.get("enabled") is False:
            continue

        if not should_run_now(company_record):
            print(f"{company_name}: skipped this hour (run_every_hours)")
            continue

        try:
            jobs = fetch_jobs_for_company(company_record)
            mark_source_run(company_record)
            print(f"{company_name}: {len(jobs)} jobs fetched")
            log(f"{company_name}: fetched={len(jobs)}")
            total_fetched += len(jobs)

            for job in jobs:
                title_lower = job["title"].lower()

                # Fast title filter
                if not is_relevant_title_fast(job["title"]):
                    continue

                # Block weak associate noise unless clearly technical
                if "associate" in title_lower and not any(
                    x in title_lower for x in TECHNICAL_ASSOCIATE_TERMS
                ):
                    continue

                role_ok = is_relevant_role(job["title"], job.get("description", ""))
                seniority = get_seniority_bucket(job["title"], job.get("description", ""))
                us_ok = is_us_location(job["location"])

                source_type = job.get("source", "")

                if source_type in LENIENT_LOCATION_SOURCES:
                    passes_location = us_ok or job["location"] == ""
                else:
                    passes_location = us_ok

                if not (role_ok and passes_location):
                    continue

                total_matched += 1

                key = make_key(job)

                if job_exists(key):
                    continue

                runtime_key = (
                    job["company"].strip().lower(),
                    job["title"].strip().lower(),
                    job["location"].strip().lower()
                )

                if runtime_key in seen_runtime:
                    continue

                seen_runtime.add(runtime_key)

                if total_posted >= MAX_POSTS_PER_RUN:
                    deferred += 1
                    continue

                if total_posted > 0:
                    time.sleep(SECONDS_BETWEEN_POSTS)

                if seniority in ["intern", "entry_level"]:
                    print("MATCHED FRESHER:", job["title"], "|", seniority, "|", job["location"])
                    post_job_to_slack(job, channel_type="fresher")
                    log(f"POSTED FRESHER | {job['company']} | {job['title']} | {job['location']}")
                else:
                    print("MATCHED ALL:", job["title"], "|", seniority, "|", job["location"])
                    post_job_to_slack(job, channel_type="all")
                    log(f"POSTED ALL | {job['company']} | {job['title']} | {job['location']}")

                save_job(
                    job["company"],
                    job["title"],
                    job["location"],
                    job["url"],
                    key,
                    job["source"]
                )

                total_posted += 1
                any_new_jobs = True
                print("Posted:", job["title"])

        except Exception as e:
            print(f"{company_name} failed: {e}")
            log(f"ERROR | {company_name} | {e}")

    print("\nRun summary")
    print("-----------")
    print("Total fetched:", total_fetched)
    print("Total matched:", total_matched)
    print("Total posted:", total_posted)
    if deferred:
        print(f"Deferred to next run (MAX_POSTS_PER_RUN={MAX_POSTS_PER_RUN}):", deferred)
        log(f"DEFERRED | {deferred} jobs over per-run cap, will post next run")

    if total_posted == 0:
        msg = "No new jobs in this run."
        print(msg)
        post_status_to_slack(msg)

    if any_new_jobs:
        state["last_new_job_time"] = datetime.datetime.now().isoformat()
        save_state(state)
    else:
        hrs = hours_since(state.get("last_new_job_time"))

        if hrs is not None and hrs >= 6:
            status_job = {
                "company": "SYSTEM",
                "title": "No new relevant jobs found in the last 6 hours",
                "location": "",
                "url": ""
            }

            post_job_to_slack(status_job, channel_type="all")
            # Only post twice when a separate fresher channel exists.
            if os.getenv("SLACK_WEBHOOK_FRESHER"):
                post_job_to_slack(status_job, channel_type="fresher")
            log("STATUS | No new relevant jobs found in the last 6 hours")

            # reset timer so it does not notify every hour after threshold
            state["last_new_job_time"] = datetime.datetime.now().isoformat()
            save_state(state)

    log(f"Run finished | fetched={total_fetched} matched={total_matched} posted={total_posted}")


if __name__ == "__main__":
    main()