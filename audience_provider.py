"""Optional publisher-authorized lifetime article page views. Never generate visits.
Credentials and partner reports are supplied as GitHub Actions secrets, not public files.
"""
import json, os, re, logging
from datetime import datetime, date, timezone, timedelta
from urllib.parse import urlsplit
from functools import lru_cache

REPORT_EVIDENCE="Publisher authorized lifetime report"
GA4_EVIDENCE="GA4 authorized page_view"
MAX=9007199254740991

def integer(n):
    if isinstance(n,str) and re.fullmatch(r"[0-9]+",n):n=int(n)
    return n if type(n) is int and 0<=n<=MAX else None

def valid_date(value):
    try:
        if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):return None
        return date.fromisoformat(value)
    except ValueError:return None

def timestamp(value):
    try:
        d=datetime.fromisoformat(value.replace("Z","+00:00"))
        if d.tzinfo is None or d>datetime.now(timezone.utc)+timedelta(minutes=5):return None
        return d.astimezone(timezone.utc)
    except (ValueError,TypeError,AttributeError):return None

def parse_secret(name, default):
    raw=os.environ.get(name,"").strip()
    if not raw:return default
    try:return json.loads(raw)
    except (ValueError,TypeError):
        logging.warning("Configuração de audiência autorizada inválida (%s)",name)
        return default

def report_rows(raw,allowed,canonical):
    out={};conflicts=set()
    if not isinstance(raw,list):return out
    for row in raw:
        if not isinstance(row,dict) or row.get("publishAuthorized") is not True or row.get("scope")!="lifetime_article_pageviews":continue
        prefix=row.get("source");url=row.get("url");n=integer(row.get("views"));t=timestamp(row.get("asOf"))
        try:
            if not isinstance(prefix,str) or not allowed(url,prefix) or not canonical(url) or n is None or t is None:continue
        except (KeyError,ValueError,TypeError):continue
        key=(prefix,canonical(url))
        value=(n,t.isoformat(),REPORT_EVIDENCE)
        if key in out and out[key]!=value:conflicts.add(key)
        else:out[key]=value
    for key in conflicts:out.pop(key,None)
    return out

def ga4_config(raw):
    out={}
    if not isinstance(raw,dict):return out
    for prefix,row in raw.items():
        if not isinstance(row,dict) or row.get("publishAuthorized") is not True:continue
        pid=row.get("propertyId");start=valid_date(row.get("coverageStart"));articles=row.get("articles")
        if not isinstance(pid,str) or not re.fullmatch(r"[0-9]+",pid) or not start or not isinstance(articles,dict):continue
        # The publisher must attest to coverage from original publication for
        # each exact source URL. No guessing from republication dates.
        out[prefix]={"propertyId":pid,"coverageStart":start,"articles":articles}
    return out

def report_request(url,start):
    p=urlsplit(url)
    # Exact URL, with or without trailing slash. No other articles, app screens,
    # ad events, social views or site-wide traffic are included.
    urls=list(dict.fromkeys([url,url.rstrip("/") if not p.query else url,url.rstrip("/")+"/" if not p.query else url]))
    return {"dateRanges":[{"startDate":start.isoformat(),"endDate":"yesterday"}],
            "metrics":[{"name":"eventCount"}],
            "dimensionFilter":{"andGroup":{"expressions":[
              {"filter":{"fieldName":"eventName","stringFilter":{"matchType":"EXACT","value":"page_view","caseSensitive":True}}},
              {"filter":{"fieldName":"pageLocation","inListFilter":{"values":urls,"caseSensitive":True}}}
            ]}},"limit":"1","keepEmptyRows":False}

def response_count(data):
    if not isinstance(data,dict):return None
    meta=data.get("metadata") or {}
    if meta.get("subjectToThresholding") or meta.get("dataLossFromOtherRow") or meta.get("samplingMetadatas"):return None
    rows=data.get("rows") or []
    if data.get("rowCount")!=1 or len(rows)!=1:return None
    if [m.get("name") for m in data.get("metricHeaders",[])]!=["eventCount"]:return None
    vals=rows[0].get("metricValues",[])
    return integer(vals[0].get("value")) if len(vals)==1 else None

class Provider:
    def __init__(self,allowed,canonical):
        self.allowed=allowed;self.canonical=canonical
        self.reports=report_rows(parse_secret("AGENCY_AUDIENCE_REPORTS_JSON",[]),allowed,canonical)
        self.ga4=ga4_config(parse_secret("AGENCY_GA4_CONFIG_JSON",{}))
        self.credentials=parse_secret("AGENCY_GA4_SERVICE_ACCOUNT_JSON",{})
        self.session=None
        logging.info("Relatórios autorizados: %d URLs; GA4: %d fontes configuradas",len(self.reports),len(self.ga4))
    def enabled(self,prefix):
        return prefix in self.ga4 and bool(self.credentials) or any(k[0]==prefix for k in self.reports)
    def has_report(self,prefix,url):
        return (prefix,self.canonical(url)) in self.reports
    def read(self,prefix,url):
        if not self.allowed(url,prefix):return None
        row=self.reports.get((prefix,self.canonical(url)))
        if row:return row
        cfg=self.ga4.get(prefix)
        if not cfg or not self.credentials:return None
        original=valid_date(cfg["articles"].get(url))
        if original is None:
            original=valid_date(cfg["articles"].get(self.canonical(url)))
        if original is None or original<cfg["coverageStart"] or original>=datetime.now(timezone.utc).date():return None
        try:
            if self.session is None:
                from google.oauth2.service_account import Credentials
                from google.auth.transport.requests import AuthorizedSession
                creds=Credentials.from_service_account_info(self.credentials,scopes=["https://www.googleapis.com/auth/analytics.readonly"])
                self.session=AuthorizedSession(creds)
            endpoint="https://analyticsdata.googleapis.com/v1beta/properties/"+cfg["propertyId"]+":runReport"
            resp=self.session.post(endpoint,json=report_request(url,original),timeout=15,allow_redirects=False)
            if resp.status_code!=200:
                logging.info("GA4 %s: HTTP %s",prefix,resp.status_code)
                return None
            n=response_count(resp.json())
            if n is None:return None
            return n,datetime.now(timezone.utc).isoformat(),GA4_EVIDENCE
        except Exception as e:
            logging.info("GA4 %s indisponível: %s",prefix,type(e).__name__)
            return None

def self_test(allowed,canonical):
    url="https://agenciabrasil.ebc.com.br/teste/"
    row={"source":"brasil","url":url,"views":123,"asOf":"2026-01-01T00:00:00Z","scope":"lifetime_article_pageviews","publishAuthorized":True}
    assert report_rows([row],allowed,canonical)[("brasil",canonical(url))][0]==123
    assert not report_rows([{**row,"publishAuthorized":False}],allowed,canonical)
    assert not report_rows([{**row,"scope":"monthly"}],allowed,canonical)
    assert not report_rows([{**row,"views":True}],allowed,canonical)
    assert not report_rows([{**row,"source":"cnj"}],allowed,canonical)
    assert not report_rows([row,{**row,"views":456}],allowed,canonical)
    response={"rowCount":1,"metricHeaders":[{"name":"eventCount"}],"rows":[{"metricValues":[{"value":"321"}]}]}
    assert response_count(response)==321
    assert response_count({**response,"metadata":{"subjectToThresholding":True}}) is None
    assert response_count({**response,"metadata":{"samplingMetadatas":[{}]}}) is None
    assert response_count({**response,"rows":[],"rowCount":0}) is None
    assert report_request(url,date(2026,1,1))["dateRanges"][0]["endDate"]=="yesterday"
    assert not ga4_config({"brasil":{"propertyId":"123","coverageStart":"2025-01-01","articles":{url:"2026-01-01"}}})
