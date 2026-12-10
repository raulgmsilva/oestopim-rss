"""Collect factual agenda and headline metadata from official ALEPE pages."""
import datetime as dt,re
from urllib.parse import urljoin,urlsplit
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup
import requests
from legislative_public import dataset,save
BASE="https://www.alepe.pe.gov.br/"
UA="O Estopim - public legislative data monitor/1.0"
NOW=dt.datetime.now(dt.timezone.utc)
TODAY=NOW.astimezone(dt.timezone(dt.timedelta(hours=-3))).date()
def fetch(path,robots):
    url=BASE+path
    if not robots.can_fetch(UA,url):raise PermissionError("robots restricted")
    r=requests.get(url,headers={"User-Agent":UA,"Accept":"text/html"},timeout=(12,35),allow_redirects=False)
    r.raise_for_status()
    if r.status_code!=200 or len(r.content)>5_000_000:raise ValueError("unexpected page response")
    return BeautifulSoup(r.content,"html.parser")
def news(soup):
    rows=[];seen=set()
    for a in soup.select("a[href]"):
        u=urljoin(BASE,a["href"]);p=urlsplit(u)
        m=re.fullmatch(r"/(20\d\d)/(\d\d)/(\d\d)/[^/]+/?",p.path)
        if p.scheme!="https" or p.hostname!="www.alepe.pe.gov.br" or not m:continue
        date="-".join(m.groups())
        try:d=dt.date.fromisoformat(date)
        except ValueError:continue
        if not TODAY-dt.timedelta(days=14)<=d<=TODAY:continue
        title=" ".join(a.stripped_strings)
        title=re.sub(r"^\d{2}/\d{2}/\d{4}\s*[-–:]?\s*","",title).strip()
        if len(title)<20 or len(title)>280 or u in seen:continue
        seen.add(u);rows.append({"titulo":title,"dataPublicacao":date,"url":u})
    if not rows:raise ValueError("no dated news links recognized")
    return sorted(rows,key=lambda x:x["dataPublicacao"],reverse=True)
def agenda(soup):
    for x in soup.select("script,style,noscript"):x.decompose()
    lines=[" ".join(x.split()) for x in soup.stripped_strings]
    start=next((i for i,x in enumerate(lines) if x=="Selecione uma Data"),None)
    if start is None:raise ValueError("agenda controls not recognized")
    end=next((i for i in range(start,len(lines)) if lines[i]=="Veja ainda"),len(lines))
    lines=lines[start:end]
    rows=[];day=None;hour=None;parts=[]
    def flush():
        if not day or not hour or not parts:return
        text=" ".join(parts)
        if not re.search(r"\b(reunião|audiência|sessão|seminário|visita|evento|solenidade)\b",text,re.I):return
        title=parts[0]
        if len(title)<5:return
        rows.append({"titulo":title[:240],"dataHoraInicio":day+"T"+hour+":00-03:00","descricao":text[:1500],"situacao":"Previsto na agenda oficial; sujeito a alteração","url":BASE+"agenda/"})
    for x in lines:
        m=re.fullmatch(r"(?:[a-zçãéí-]+,\s*)?(\d\d)/(\d\d)/(20\d\d)",x,re.I)
        h=re.fullmatch(r"(\d\d):(\d\d)",x)
        if m:
            flush();parts=[];hour=None;day="-".join((m[3],m[2],m[1]))
        elif h and day:
            flush();parts=[];hour=x
        elif hour:parts.append(x)
    flush()
    if not rows:raise ValueError("no dated agenda events recognized; no invented empty agenda")
    return rows
def run():
    at=NOW.isoformat();out={}
    robots=RobotFileParser()
    try:
        r=requests.get(BASE+"robots.txt",timeout=10,headers={"User-Agent":UA},allow_redirects=False)
        if r.status_code==404:robots.parse(["User-agent: *","Disallow:"])
        elif r.status_code==200:robots.parse(r.text.splitlines())
        else:raise ValueError("robots unavailable")
        for key,path,parse,scope in [
            ("alepe_noticias","noticias/",news,"Manchetes e datas da página oficial; não é republicação integral."),
            ("alepe_agenda","agenda/",agenda,"Compromissos exibidos na agenda oficial. Horários sujeitos a alteração.")]:
            try:
                rows=parse(fetch(path,robots))
                out[key]=dataset({"status":"ok","count":len(rows)},at,BASE+path,rows,scope,"consulta")
            except Exception as e:
                print("PORTAL ERROR",key,str(e)[:200],flush=True)
                out[key]=dataset({"status":"error","count":None},at,BASE+path,[],scope,"consulta")
    except Exception as e:
        print("PORTAL ERROR",str(e)[:200],flush=True)
        for key,path in (("alepe_noticias","noticias/"),("alepe_agenda","agenda/")):out[key]=dataset({"status":"error","count":None},at,BASE+path,[],"Fonte temporariamente indisponível.","consulta")
    save("legislative-state-portal.json",at,out)
    if any(v["status"]!="ok" for v in out.values()):raise SystemExit(1)
if __name__=="__main__":run()
