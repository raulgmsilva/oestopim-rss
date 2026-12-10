"""Monitor official public data for editorial leads; never publishes raw records."""
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
from public_transport import public_get

NOW=dt.datetime.now(dt.timezone.utc)
LOCAL=NOW.astimezone(dt.timezone(dt.timedelta(hours=-3)))
YEAR=LOCAL.year
START=(LOCAL.date()-dt.timedelta(days=2))
END=LOCAL.date()
ALEPE="https://dadosabertos.alepe.pe.gov.br/api/v1/"
CAMARA="https://dadosabertos.camara.leg.br/api/v2/"
SENADO="https://legis.senado.leg.br/dadosabertos/"
PNCP="https://pncp.gov.br/api/consulta/v1/"
UA="O Estopim - monitor de dados publicos/1.0"
SOURCES=[
    (f"alepe_{kind}", ALEPE+"proposicoes/"+kind+"/", {"ano":YEAR,"formato":"xml"}, "xml")
    for kind in ("projetos","indicacoes","requerimentos")
]
SOURCES += [
    ("alepe_parlamentares",ALEPE+"parlamentares/",{"formato":"json"},"json"),
    ("alepe_licitacoes",ALEPE+"licitacoes/",{"ano":YEAR,"formato":"json"},"json"),
    ("alepe_contratos",ALEPE+"contratos/",{"ano":YEAR,"formato":"json"},"json"),
    ("camara_proposicoes",CAMARA+"proposicoes",{"dataInicio":START.isoformat(),"dataFim":END.isoformat(),"ordem":"DESC","ordenarPor":"id","itens":100},"json"),
    ("camara_votacoes",CAMARA+"votacoes",{"dataInicio":START.isoformat(),"dataFim":END.isoformat(),"ordem":"DESC","ordenarPor":"dataHoraRegistro","itens":100},"json"),
    ("camara_agenda",CAMARA+"eventos",{"dataInicio":END.isoformat(),"dataFim":(END+dt.timedelta(days=1)).isoformat(),"itens":100},"json"),
    ("senado_materias",SENADO+"materia/lista/tramitacao",{},"xml"),
    ("pncp_contratos_pe",PNCP+"contratos",{"dataInicial":START.strftime("%Y%m%d"),"dataFinal":END.strftime("%Y%m%d"),"uf":"PE","pagina":1,"tamanhoPagina":50},"json"),
]
# Publish only selected public, non-personal fields in editorial reports.
FIELDS={"id","uri","numero","ano","siglatipo","ementa","descricao","descricaoementa",
"ementamateria","ementaprojeto","identificacao","identificacaomateria","codigomateria",
"codigoprocesso","numeromateria","anomateria","siglasubtipomateria","tipo","tipoproposicao",
"datapublicacao","dataapresentacao","datapublicacaopncp","dataassinatura","datainicio","datafim",
"datahoraregistro","datahorainicio","data","situacao","status","statusproposicao","tramitando",
"numeroprocesso","numerocontrato","numerocontratoempenho","numerocontrolepncp",
"objeto","objetocontrato","objetocompra","valorestimado","valoradjudicado","valorglobal",
"valorinicial","valorcontratado","modalidade","nomeparlamentar","nome","partido",
"siglapartido","siglauf","razaosocial","orgaoentidade","unidadeorgao","municipionome",
"ufsigla","url","urldocumento","urlinteiroteor","resultado","aprovacao","descricaoresultado",
"autor","autoria","nomeautor","dataatualizacao","dataatualizacaoglobal","codigoproposicao"}
def key(s):
    return re.sub(r"[^a-z0-9]","",str(s).lower())
def clean(v):
    if isinstance(v,(str,int,float,bool)):
        return str(v)[:1200]
    if isinstance(v,dict):
        return {k:clean(x) for k,x in v.items() if key(k) in FIELDS}
    if isinstance(v,list):
        return [clean(x) for x in v[:20]]
    return None
def public_fields(row):
    return {k:clean(v) for k,v in row.items() if key(k) in FIELDS}
def xml_dict(node):
    d={}
    for c in node:
        k=c.tag.rsplit("}",1)[-1]
        v=xml_dict(c) if len(c) else (c.text or "").strip()
        if k in d:
            if not isinstance(d[k],list):d[k]=[d[k]]
            d[k].append(v)
        else:d[k]=v
    return d
def rows_xml(raw):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unexpected XML declaration")
    root=ET.fromstring(raw)
    if key(root.tag) in {"erro","error","fault"}:raise ValueError("API error XML")
    names={"projeto","proposicao","indicacao","requerimento","materia","processo"}
    rows=[xml_dict(n) for n in root.iter() if key(n.tag.rsplit("}",1)[-1]) in names and len(n)]
    if not rows:
        if len(root) and all(len(n) for n in root):rows=[xml_dict(n) for n in root]
        elif len(root):raise ValueError("unknown XML structure")
    return rows
def rows_json(raw):
    obj=json.loads(raw)
    if isinstance(obj,list):return obj
    if isinstance(obj,dict):
        for k in ("dados","data","items","results"):
            if isinstance(obj.get(k),list):return obj[k]
    raise ValueError("unknown JSON structure")
def relevant(r):
    s=json.dumps(r,ensure_ascii=False).lower()
    return int(any(x in s for x in ("pernambuco","arcoverde","sertão","moxotó","ipanema","pesqueira","ibimirim","tupanatinga","custódia","petrolina","recife")))
def date_hint(row):
    vals=[str(v) for k,v in row.items() if key(k).startswith("data") and isinstance(v,str)]
    iso=[v for v in vals if re.match(r"^20\d\d-\d\d-\d\d",v)]
    return max(iso,default="")
def fetch(spec):
    name,url,params,fmt=spec
    base={"source":name,"endpoint":url,"parameters":params}
    try:
        with public_get(url,params=params,headers={"User-Agent":UA,"Accept":"application/xml" if fmt=="xml" else "application/json"},timeout=(8,35),allow_redirects=False,stream=True) as resp:
            if resp.status_code==204:return dict(base,status="ok",count=0,leads=[])
            resp.raise_for_status()
            if resp.is_redirect:raise ValueError("unexpected redirect")
            raw=bytearray()
            for chunk in resp.iter_content(65536):
                raw.extend(chunk)
                if len(raw)>24_000_000:raise ValueError("response exceeds 24 MB")
        rows=rows_xml(bytes(raw)) if fmt=="xml" else rows_json(bytes(raw))
        if not all(isinstance(r,dict) for r in rows):raise ValueError("invalid row type")
        selected=[public_fields(r) for r in rows]
        if rows and not any(selected):raise ValueError("no recognized editorial fields")
        selected=[r for r in selected if r]
        selected.sort(key=lambda r:(relevant(r),date_hint(r)),reverse=True)
        return dict(base,status="ok",count=len(rows),latest=max(map(date_hint,selected),default=""),
                    digest=hashlib.sha256(raw).hexdigest(),leads=selected[:15])
    except Exception as exc:
        # Never include response body or credentials in logs.
        return dict(base,status="error",error=str(exc)[:240],count=0,leads=[])
def run():
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(fetch,SOURCES))
    report={"checked_at":NOW.isoformat(),"purpose":"editorial leads; not verified news", "sources":results}
    Path("public-data-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for r in results:
        print("DATA",r["source"],r["status"],r["count"],r.get("latest",""),r.get("error",""),flush=True)
        # Only selected fields; no raw staff or remuneration records.
        for lead in r["leads"][:5]:
            print("LEAD",r["source"],json.dumps(lead,ensure_ascii=False),flush=True)
    if any(r["status"]=="error" for r in results):raise SystemExit(1)
if __name__=="__main__":run()
