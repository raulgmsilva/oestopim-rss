"""Bounded retries for public GET requests only. Never retry access denial."""
import requests
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

def public_get(url,**kwargs):
    # Retry DNS/connect failures and temporary server overload. Defer rate-limited requests to the next scheduled run.
    retry=Retry(total=2,connect=2,read=1,status=2,backoff_factor=1,
        status_forcelist=(500,502,503,504),allowed_methods=frozenset(("GET","HEAD")),
        respect_retry_after_header=False,raise_on_status=False)
    with requests.Session() as session:
        session.mount("https://",HTTPAdapter(max_retries=retry))
        # Never retry 401, 403 or 429; leave those for a later scheduled run.
        return session.get(url,**kwargs)
