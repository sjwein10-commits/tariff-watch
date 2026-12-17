"""Tell the website to refresh right after the pipeline saves new events.

The site caches pages for up to 5 minutes. When REVALIDATE_URL and REVALIDATE_SECRET are set,
this POSTs to the site's /api/revalidate endpoint so new events show up immediately.
If either is unset, or the call fails, the pipeline carries on: pages still refresh on their
own timer, so this can never break a run.
"""
import os

import requests


def revalidate_site():
    url = os.environ.get("REVALIDATE_URL")        # e.g. https://tariff-watch-web.vercel.app/api/revalidate
    secret = os.environ.get("REVALIDATE_SECRET")  # must match REVALIDATE_SECRET in Vercel
    if not url or not secret:
        print("Site refresh skipped (REVALIDATE_URL / REVALIDATE_SECRET not set)")
        return False
    try:
        resp = requests.post(url, headers={"Authorization": f"Bearer {secret}"}, timeout=15)
        resp.raise_for_status()
        print("Site refreshed")
        return True
    except Exception as e:
        # Never print the secret; the status code says enough (401 = secrets don't match)
        status = getattr(getattr(e, "response", None), "status_code", None)
        print(f"Site refresh failed ({type(e).__name__}{f' {status}' if status else ''}); pages will update within 5 minutes")
        return False
