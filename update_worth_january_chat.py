"""Refresh the data behind the Worth "January has entered the chat" report.

Started every hour by cron-job.org (GitHub schedule as backup). Pulls Meta Ads and Instant Form data
from Windsor.ai and rewrites the worth-january-chat-*.json files the page reads.
Needs the repository secret WINDSOR_API_KEY. Uses no Claude usage.
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

CAMPAIGN = "January has entered the chat"
AD_ACCOUNT = "2053920918009967"      # Meta ad account "Worth"
LEAD_PAGE = "533576547001424"        # Facebook Page "Worth Financial Education"
START = "2026-11-27"
END = "2026-12-13"
START_TS = "2026-11-27T00:00:00+02:00"
END_TS = "2026-12-13T23:00:00+02:00"
STOP_AFTER = "2026-12-14"            # no more updates after the campaign has ended
SAST = timezone(timedelta(hours=2))
# Lead stages Worth's Zoho CRM sends back to Meta (Conversions API). Meta ties each one to the ad
# that brought the lead in. Add a stage here once it starts arriving: (Windsor event key, label).
CRM_START = "2026-12-02"             # first day CRM events reached Meta
CRM_STAGES = [("general", "General"), ("welcome_call", "Welcome Call")]

KEY = os.environ.get("WINDSOR_API_KEY", "").strip()
if not KEY:
    sys.exit("WINDSOR_API_KEY secret is missing.")

now = datetime.now(SAST)
today = now.strftime("%Y-%m-%d")
if today > STOP_AFTER:
    print("Campaign has ended; nothing to update.")
    sys.exit(0)
date_to = min(today, END)


def windsor(connector, fields, account, date_from=START):
    params = {
        "api_key": KEY,
        "fields": ",".join(fields),
        "date_from": date_from,
        "date_to": date_to,
        "select_accounts": account,
        # Make Windsor re-fetch the last 3 days from Meta instead of serving its cached copy
        "refresh_since": "3d",
        "refresh_interval": "1h",
    }
    url = "https://connectors.windsor.ai/" + connector + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=600) as res:
        body = json.load(res)
    rows = body.get("data", body) if isinstance(body, dict) else body
    if not isinstance(rows, list):
        sys.exit("Unexpected Windsor answer for " + connector + ": " + str(body)[:300])
    return [r for r in rows if r.get("campaign") == CAMPAIGN]


def num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


# Meta Ads: campaign totals, by day, by ad
totals = windsor("facebook", ["campaign", "spend", "impressions", "reach", "frequency", "clicks", "actions_lead", "campaign_lifetime_budget"], AD_ACCOUNT)
by_day = windsor("facebook", ["campaign", "date", "spend", "impressions", "clicks", "actions_lead"], AD_ACCOUNT)
by_ad = windsor("facebook", ["campaign", "ad_name", "spend", "impressions", "clicks", "actions_lead"], AD_ACCOUNT)
# Same by ad for the last 3 days (today and the 2 days before), to show where Meta is moving spend now
from_3d = max(START, (now - timedelta(days=2)).strftime("%Y-%m-%d"))
by_ad_3d = windsor("facebook", ["campaign", "ad_name", "spend", "actions_lead"], AD_ACCOUNT, from_3d)
recent = {r["ad_name"]: r for r in by_ad_3d}
# Instant Form leads (campaign filter also drops Meta's test lead)
leads = windsor("facebook_leads", ["campaign", "id", "ad_name", "which_course_would_you_like", "do_you_have_a_discovery_bank_account"], LEAD_PAGE)

# CRM lead stages by ad since the CRM link went live. Optional: a failure here never blocks the update.
crm = {"since": CRM_START, "stages": [], "ads": [], "leads_since": 0}
try:
    stage_fields = ["conversions_offsite_conversion_fb_pixel_custom_" + k for k, _ in CRM_STAGES]
    crm_rows = windsor("facebook", ["campaign", "ad_name", "actions_lead"] + stage_fields, AD_ACCOUNT, CRM_START)
    crm["leads_since"] = int(sum(num(r.get("actions_lead")) for r in crm_rows))
    crm["stages"] = [{"key": k, "label": lab, "count": int(sum(num(r.get(f)) for r in crm_rows))}
                     for (k, lab), f in zip(CRM_STAGES, stage_fields)]
    crm["ads"] = sorted([dict({"ad": r["ad_name"], "leads": int(num(r.get("actions_lead")))},
                              **{k: int(num(r.get(f))) for (k, _), f in zip(CRM_STAGES, stage_fields)})
                         for r in crm_rows if num(r.get("actions_lead")) or any(num(r.get(f)) for f in stage_fields)],
                        key=lambda a: -a["leads"])
except Exception as e:  # keep the rest of the report updating
    print("CRM stages skipped:", e)

if not totals or not by_day or not by_ad:
    sys.exit("Windsor returned no Meta Ads rows; keeping the previous data.")

t = totals[0]
campaign = [{
    "campaign": CAMPAIGN,
    "start": START_TS,
    "end": END_TS,
    "as_of": now.strftime("%Y-%m-%dT%H:%M:00+02:00"),
    "as_of_label": now.strftime("%-d %b %Y, %H:%M"),
    "lifetime_budget": num(t.get("campaign_lifetime_budget")) or 50000,
    "spend": round(num(t.get("spend")), 2),
    "impressions": int(num(t.get("impressions"))),
    "reach": int(num(t.get("reach"))),
    "frequency": round(num(t.get("frequency")), 4),
    "clicks": int(num(t.get("clicks"))),
    "leads": int(num(t.get("actions_lead"))),
}]

day_map = {r["date"]: r for r in by_day}
daily = []
d = datetime.strptime(START, "%Y-%m-%d")
while d.strftime("%Y-%m-%d") <= date_to:
    key = d.strftime("%Y-%m-%d")
    r = day_map.get(key, {})
    daily.append({"date": key, "spend": round(num(r.get("spend")), 2), "impressions": int(num(r.get("impressions"))),
                  "clicks": int(num(r.get("clicks"))), "leads": int(num(r.get("actions_lead")))})
    d += timedelta(days=1)

ads = sorted(
    [{"ad": r["ad_name"], "spend": round(num(r.get("spend")), 2), "impressions": int(num(r.get("impressions"))),
      "clicks": int(num(r.get("clicks"))), "leads": int(num(r.get("actions_lead"))),
      "spend_3d": round(num(recent.get(r["ad_name"], {}).get("spend")), 2),
      "leads_3d": int(num(recent.get(r["ad_name"], {}).get("actions_lead")))} for r in by_ad if num(r.get("spend")) > 0],
    key=lambda a: -a["spend"])

seen = {}
for r in leads:
    seen[r.get("id")] = r
leads = list(seen.values())
total = len(leads)
no = sum(1 for r in leads if str(r.get("do_you_have_a_discovery_bank_account", "")).lower() == "no")
couples = sum(1 for r in leads if str(r.get("which_course_would_you_like", "")).startswith("wealthy_couples"))
form_by_ad = Counter(r.get("ad_name") for r in leads)
no_by_ad = Counter(r.get("ad_name") for r in leads if str(r.get("do_you_have_a_discovery_bank_account", "")).lower() == "no")

ad_quality = [{"ad": a["ad"], "form_leads": form_by_ad.get(a["ad"], 0),
               "discovery_yes": form_by_ad.get(a["ad"], 0) - no_by_ad.get(a["ad"], 0)} for a in ads]
answers = [
    {"question": "Discovery Bank account", "answer": "Yes", "leads": total - no},
    {"question": "Discovery Bank account", "answer": "No", "leads": no},
    {"question": "Course", "answer": "Wealthy Me", "leads": total - couples},
    {"question": "Course", "answer": "Wealthy Couples", "leads": couples},
]

# Sanity checks before overwriting anything
if abs(sum(x["spend"] for x in daily) - campaign[0]["spend"]) > 5:
    sys.exit("Daily spend does not add up to the campaign total; keeping the previous data.")
if total == 0 and campaign[0]["leads"] > 0:
    sys.exit("No form leads came back; keeping the previous data.")

for name, data in [("campaign", campaign), ("daily", daily), ("ads", ads), ("ad_quality", ad_quality), ("answers", answers), ("crm", [crm])]:
    with open("worth-january-chat-" + name + ".json", "w") as f:
        json.dump(data, f, indent=1)
print("Updated: %d Meta leads, R%.2f spent, %d form leads (%d no Discovery Bank)." % (campaign[0]["leads"], campaign[0]["spend"], total, no))
