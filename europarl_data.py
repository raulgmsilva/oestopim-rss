"""Independent official EP Open Data API probe, not a bypass of press-room restrictions."""
import datetime as dt, json
from pathlib import Path
from urllib.parse import urlsplit,urljoin
from urllib.robotparser import RobotFileParser
import requests
BASE="https://data.europarl.europa.eu"
UA="O Estopim editorial reader/1.0 (https://www.oestopim.com.br)"
NOW=dt.datetime.now(dt.timezone.utc)
ENDPOINTS=("adopted-texts","plenary-session-documents","parliamentary-questions")
def read(url,accept,limit):
    with requests.get(url,headers={"User-Agent":UA,"Accept":accept},allow_redirects=False,timeout=(8,20),stream=True) as r:
        if r.status_code!=200:raise ValueError("HTTP "+str(r.status_code)+"; no bypass")
        b=bytearray()
        for c in r.iter_content(65536):
            b.extend(c)
            if len(b)>limit:raise ValueError("response too large")
        return bytes(b)
def main():
    report={"checkedAt":NOW.isoformat(),"source":BASE+"/en/developer-corner/opendata-api","results":[],"purpose":"official documents for original editorial coverage, not republished news"}
    try:
        try:b=read(BASE+"/robots.txt","text/plain",512000)
        except ValueError as ex:
            if str(ex).startswith("HTTP 404;"):b=b"User-agent: *\nDisallow:\n"
            else:raise
        robots=RobotFileParser();robots.parse(b.decode("utf-8",errors="replace").splitlines())
        for name in ENDPOINTS:
            u=BASE+"/api/v2/"+name+"?limit=10"
            try:
                if not robots.can_fetch(UA,u):raise PermissionError("robots restricted")
                obj=json.loads(read(u,"application/ld+json, application/json;q=0.9",4_000_000))
                rows=obj.get("data") if isinstance(obj,dict) else None
                if not isinstance(rows,list) or not all(isinstance(x,dict) for x in rows):raise ValueError("unexpected data envelope")
                ids=[str(x.get("id") or x.get("@id") or x.get("identifier") or "")[:250] for x in rows]
                if not rows or not all(ids):raise ValueError("official identifiers unavailable")
                # Include only public document identifiers; no personal record ingestion.
                out={"name":name,"url":u,"status":"ok","count":len(rows),"ids":ids,"fields":sorted({k for x in rows for k in x})[:40]}
            except Exception as e:out={"name":name,"url":u,"status":"error","error":str(e)[:200]}
            report["results"].append(out)
    except Exception as e:
        report["results"]=[{"name":n,"status":"error","error":str(e)[:200]} for n in ENDPOINTS]
    Path("europarl-data-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for x in report["results"]:print("EUROPARL DATA",json.dumps(x,ensure_ascii=False),flush=True)
    if any(x["status"]!="ok" for x in report["results"]):raise SystemExit(1)
if __name__=="__main__":main()
