"""Monitor official public data for editorial leads; never publishes raw records."""
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser
from html.parser import HTMLParser
from html import unescape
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
    ("pncp_contratos_pe",PNCP+"contratos",{"dataInicial":START.strftime("%Y%m%d"),"dataFinal":END.strftime("%Y%m%d"),"pagina":1,"tamanhoPagina":500},"json"),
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
FIELDS.update({"dataultimaatualizacao","siglacasaidentificacaomateria","descricaosubtipomateria","indicadortramitando","valor","vigenciainicio","vigenciafim","date","numerolicitacao","anolicitacao","dataemissaoedital","numeromodalidade","unidadeexecutora","uf","titulo","fonte"})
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
def senate_rows(raw):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise ValueError("unexpected XML declaration")
    root=ET.fromstring(raw)
    if root.tag.rsplit("}",1)[-1]!="ListaMateriasTramitando":
        raise ValueError("unexpected Senado XML root: "+root.tag.rsplit("}",1)[-1])
    rows=[]
    for node in root.iter():
        if node.tag.rsplit("}",1)[-1]!="Materia":continue
        row={}
        for leaf in node.iter():
            if len(leaf)==0:
                field=leaf.tag.rsplit("}",1)[-1]
                if key(field) in FIELDS and leaf.text:row[field]=leaf.text.strip()
        if any(key(k)=="codigomateria" for k in row):rows.append(row)
    if not rows and any(n.tag.rsplit("}",1)[-1]=="Materia" for n in root.iter()):
        raise ValueError("Senado records without identifiers")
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
def get_raw(url,params,fmt):
    accept={"xml":"application/xml","json":"application/json","html":"text/html"}[fmt]
    with public_get(url,params=params,headers={"User-Agent":UA,"Accept":accept},timeout=(12,35),allow_redirects=False,stream=True) as resp:
        if resp.status_code==204:return None
        resp.raise_for_status()
        if resp.is_redirect:raise ValueError("unexpected redirect")
        raw=bytearray()
        for chunk in resp.iter_content(65536):
            raw.extend(chunk)
            if len(raw)>24_000_000:raise ValueError("response exceeds 24 MB")
        return bytes(raw)

def pe_contract(row):
    # The contracts endpoint does not support a state filter.
    unit=row.get("unidadeOrgao")
    return isinstance(unit,dict) and str(unit.get("ufSigla","")).upper()=="PE"

def pncp_collect(url,params):
    rows=[]; seen=set(); scanned=0; total_pages=None
    for page in range(1,11):
        raw=get_raw(url,dict(params,pagina=page),"json")
        if raw is None:break
        obj=json.loads(raw)
        batch=rows_json(raw)
        if not all(isinstance(r,dict) for r in batch):raise ValueError("invalid PNCP row")
        scanned+=len(batch)
        total_pages=obj.get("totalPaginas") if isinstance(obj,dict) else None
        for row in batch:
            ident=row.get("numeroControlePNCP")
            if pe_contract(row) and ident and ident not in seen:
                seen.add(ident);rows.append(row)
        if not batch or (isinstance(total_pages,int) and page>=total_pages):break
        if not isinstance(total_pages,int) and len(batch)<params["tamanhoPagina"]:break
    return rows,{"scanned":scanned,"pages_read":page,"total_pages":total_pages,
        "coverage_complete":isinstance(total_pages,int) and page>=total_pages}

class NewsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.current=None;self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=="a":self.current=[dict(attrs).get("href",""),[]]
    def handle_data(self,data):
        if self.current:self.current[1].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.current:
            href,parts=self.current;self.links.append((href," ".join(" ".join(parts).split())));self.current=None

def alepe_news():
    url="https://www.alepe.pe.gov.br/noticias/"
    base={"source":"alepe_noticias","endpoint":url,"parameters":{},"scope":"official headlines for verification; not API replacement"}
    try:
        robots=public_get("https://www.alepe.pe.gov.br/robots.txt",timeout=10,headers={"User-Agent":UA},allow_redirects=False)
        if robots.status_code!=404:
            robots.raise_for_status()
            if robots.is_redirect:raise ValueError("robots redirect")
            policy=RobotFileParser();policy.parse(robots.text.splitlines())
            if not policy.can_fetch(UA,url):raise ValueError("robots restricted")
        raw=get_raw(url,{},"html")
        if not raw:raise ValueError("empty news page")
        parser=NewsParser();parser.feed(raw.decode("utf-8",errors="replace"))
        seen=set();leads=[]
        for href,title in parser.links:
            target=urljoin(url,href);p=urlsplit(target)
            m=re.fullmatch(r"/(20\d\d)/(\d\d)/(\d\d)/[^/]+/?",p.path)
            if p.scheme!="https" or p.hostname!="www.alepe.pe.gov.br" or not m:continue
            date="-".join(m.groups())
            try:day=dt.date.fromisoformat(date)
            except ValueError:continue
            title=re.sub(r"^\d{2}/\d{2}/\d{4}\s*[-–:]?\s*","",title)
            if len(title)<20 or not START<=day<=END or target in seen:continue
            seen.add(target);leads.append({"titulo":title[:240],"url":target,"dataPublicacao":date})
        if not leads:raise ValueError("no dated recent article links recognized")
        leads.sort(key=lambda r:r["dataPublicacao"],reverse=True)
        return dict(base,status="ok",count=len(leads),latest=leads[0]["dataPublicacao"],leads=leads[:15])
    except Exception as exc:return dict(base,status="error",error=str(exc)[:240],count=0,leads=[])

# Alternate official financial sources. They do not replace the ALEPE
# legislative API and are never reported as a successful ALEPE API call.
ALEPE_CNPJ="11426103000134"
TCE="https://sistemas.tce.pe.gov.br/DadosAbertos/"
TCE_CODE="778"
def fiscal_alternatives():
    start=(END-dt.timedelta(days=30)).strftime("%Y%m%d")
    return [
        ("alepe_pncp_contratos",PNCP+"contratos",{"dataInicial":start,"dataFinal":END.strftime("%Y%m%d"),"cnpjOrgao":ALEPE_CNPJ,"pagina":1,"tamanhoPagina":100},"json"),
        ("alepe_tce_contratos",TCE+"Contratos!json",{"CodigoUG":TCE_CODE,"AnoContrato":YEAR,"Esfera":"E"},"json"),
        ("alepe_tce_licitacoes",TCE+"LicitacoesDetalhes!json",{"CODIGOUG":TCE_CODE,"ANOMODALIDADE":YEAR},"json"),
    ]
FISCAL_FIELDS={"numerocontrolepncp","numerocontrolepncpcompra","numerocontratoempenho","objetocontrato","valorglobal","valorinicial","dataassinatura","datapublicacaopncp","dataatualizacao","datavigenciainicio","datavigenciafim","sequencialcontrato","anocontrato","numerocontrato","tipoprocesso","anoprocesso","objeto","vigencia","valor","estagio","situacao","siglaug","codigoug","codigoefiscoug","codigocontrato","codigopl","linkarquivo","ug","unidadegestora","unidadeorcamentaria","nomemodalidade","codigomodalidade","anomodalidade","situacaolicitacao","estagiolicitacao","datapublicacaohomologacao","totaladjudicadolicitacao","descricaoobjeto","especificacaoobjeto","dataemissaoedital","objetoconformeedital","valororcamentoestimativo","datasessaoabertura","fundamentolegal"}
def fiscal_fields(row):
    # No individual bidder names or CPF/CNPJ; preserve the distinction between
    # estimate, award and contract amount.
    return {k:str(v)[:1800] for k,v in row.items() if key(k) in FISCAL_FIELDS and isinstance(v,(str,int,float))}
def fiscal_fetch(spec):
    name,url,params,fmt=spec
    base={"source":name,"endpoint":url,"parameters":params,"scope":"official fiscal alternative; not legislative API"}
    try:
        if name=="alepe_pncp_contratos":
            rows=[];seen=set();complete=False;scanned=0
            for page in range(1,6):
                raw=get_raw(url,dict(params,pagina=page),fmt)
                if raw is None:complete=True;break
                obj=json.loads(raw)
                batch=rows_json(raw);scanned+=len(batch)
                for row in batch:
                    org=row.get("orgaoEntidade") or {}
                    ident=str(row.get("numeroControlePNCP") or "")
                    if str(org.get("cnpj",""))!=ALEPE_CNPJ or not ident.startswith(ALEPE_CNPJ+"-"):raise ValueError("PNCP returned a different institution or unverified identifier")
                    if ident not in seen:seen.add(ident);rows.append(row)
                pages=obj.get("totalPaginas") if isinstance(obj,dict) else None
                if not batch or (isinstance(pages,int) and page>=pages):complete=True;break
            coverage={"scanned":scanned,"coverage_complete":complete}
        else:
            raw=get_raw(url,params,fmt)
            if raw is None:raise ValueError("missing TCE response")
            obj=json.loads(raw)
            envelope=obj.get("resposta",{})
            if envelope.get("status")!="OK":raise ValueError("TCE response status not OK")
            rows=envelope.get("conteudo")
            if not isinstance(rows,list):raise ValueError("unexpected TCE data shape")
            for row in rows:
                org=next((str(v) for k,v in row.items() if key(k) in {"ug","unidadegestora"}),"").lower()
                code=next((str(v) for k,v in row.items() if key(k)=="codigoug"),"")
                if code.lstrip("0")!=TCE_CODE and "assembleia legislativa" not in org:raise ValueError("unverified ALEPE organization")
            coverage={"coverage_complete":len(rows)<int(envelope.get("limiteResultado",10000))}
        selected=[fiscal_fields(row) for row in rows]
        if rows and not any(selected):raise ValueError("unrecognized fiscal fields")
        # LicitacoesDetalhes can have one row per bidder: do not aggregate.
        if name=="alepe_tce_licitacoes":
            unique={}
            for row in selected:
                ident=next((v for k,v in row.items() if key(k)=="codigopl"),None)
                if ident:unique.setdefault(ident,row)
            if selected and not unique:raise ValueError("missing tender identifiers")
            selected=list(unique.values())
        selected.sort(key=date_hint,reverse=True)
        return dict(base,status="ok",count=len(selected),latest=max(map(date_hint,selected),default=""),leads=selected[:20],**coverage)
    except Exception as exc:return dict(base,status="error",error=str(exc)[:240],count=0,leads=[])

def fetch(spec):
    name,url,params,fmt=spec
    base={"source":name,"endpoint":url,"parameters":params}
    try:
        coverage={}
        if name=="pncp_contratos_pe":
            rows,coverage=pncp_collect(url,params)
            raw=json.dumps(rows,ensure_ascii=False,sort_keys=True).encode()
        else:
            raw=get_raw(url,params,fmt)
            if raw is None:return dict(base,status="ok",count=0,leads=[])
            rows=senate_rows(raw) if name=="senado_materias" else (rows_xml(raw) if fmt=="xml" else rows_json(raw))
        if not all(isinstance(r,dict) for r in rows):raise ValueError("invalid row type")
        selected=[public_fields(r) for r in rows]
        if rows and not any(selected):raise ValueError("no recognized editorial fields")
        selected=[r for r in selected if r]
        selected.sort(key=lambda r:(relevant(r),date_hint(r)),reverse=True)
        return dict(base,status="ok",count=len(rows),latest=max(map(date_hint,selected),default=""),
                    digest=hashlib.sha256(raw).hexdigest(),leads=selected[:15],**coverage)
    except Exception as exc:
        # Never include response body or credentials in logs.
        return dict(base,status="error",error=str(exc)[:240],count=0,leads=[])
def run():
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        extras=[pool.submit(fiscal_fetch,spec) for spec in fiscal_alternatives()]
        alternative=pool.submit(alepe_news)
        futures=[pool.submit(fetch,spec) for spec in SOURCES]
        results=[f.result() for f in futures]+[alternative.result()]+[f.result() for f in extras]
    report={"checked_at":NOW.isoformat(),"purpose":"editorial leads; not verified news", "sources":results}
    Path("public-data-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for r in results:
        print("DATA",r["source"],r["status"],r["count"],r.get("latest",""),r.get("error",""),"coverage",json.dumps({k:r[k] for k in ("scanned","pages_read","total_pages","coverage_complete") if k in r}),flush=True)
        # Only selected fields; no raw staff or remuneration records.
        for lead in r["leads"][:5]:
            print("LEAD",r["source"],json.dumps(lead,ensure_ascii=False),flush=True)
    if any(r["status"]=="error" for r in results):raise SystemExit(1)
if __name__=="__main__":run()
