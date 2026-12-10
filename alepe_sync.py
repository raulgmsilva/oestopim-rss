"""Independent ALEPE public data collector. No Wix writes or raw personal data."""
import csv, datetime as dt, hashlib, io, json, os, re, socket, ssl, time
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from lxml import etree
import requests

HOST="dadosabertos.alepe.pe.gov.br"
BASE="https://"+HOST+"/api/v1/"
UA="O Estopim - public legislative data monitor/1.0"
NOW=dt.datetime.now(dt.timezone.utc)
YEAR=NOW.astimezone(dt.timezone(dt.timedelta(hours=-3))).year
CACHE=Path(".alepe-cache")
MAX=32*1024*1024
KINDS={"projetos":"projeto","indicacoes":"indicacao","requerimentos":"requerimento"}
SCHEMAS={"projetos":"ProjetoXML.xsd","indicacoes":"IndicacaoXML.xsd","requerimentos":"RequerimentoLegislativoXML.xsd"}
PROPS={"docid","numero","ano","legislatura","tipo","subtipo","ementa","datapublicacao","regimetramitacao","impactoorcamentario","resultadofinal","numerodpl","lotacaoatual","materia","justificativa"}
PUBLIC={"nome","nomeparlamentar","partido","siglapartido","numeroprocesso","ano","numeromodalidade","modalidade","objeto","valorestimado","valoradjudicado","status","valor","numerolicitacao","anolicitacao","numerocontrato","vigenciainicio","vigenciafim","dataemissaoedital"}
def key(s):return re.sub(r"[^a-z0-9]","",str(s).lower())
def local(s):return s.rsplit("}",1)[-1] if isinstance(s,str) else ""
def plain(s):
    return " ".join(re.sub(r"<[^>]*>"," ",str(s or "")).split())[:5000]
def diagnostics():
    result={}
    try:addresses=socket.getaddrinfo(HOST,443,type=socket.SOCK_STREAM)
    except OSError as e:return {"dns_error":str(e)}
    for family,label in ((socket.AF_INET,"ipv4"),(socket.AF_INET6,"ipv6")):
        subset=[x for x in addresses if x[0]==family]
        if not subset:result[label]={"dns":"no address"};continue
        fam,typ,proto,_,addr=subset[0];info={"dns":"ok"}
        try:
            with socket.socket(fam,typ,proto) as sock:
                sock.settimeout(8);sock.connect(addr);info["tcp"]="ok"
                with ssl.create_default_context().wrap_socket(sock,server_hostname=HOST) as tls:
                    info["tls"]=tls.version()
        except OSError as e:info["error"]=str(e)[:200]
        result[label]=info
    return result
def get(path,params,fmt):
    url=BASE+path
    accept={"csv":"text/csv, application/xml;q=0.8","xml":"application/xml, text/xml;q=0.9","json":"application/json","xsd":"application/xml, text/xml"}[fmt]
    for attempt in range(2):
        try:
            for redirect in range(3):
                p=urlsplit(url)
                if p.scheme!="https" or p.hostname!=HOST or p.username or p.port not in (None,443):raise ValueError("unapproved redirect")
                with requests.get(url,params=params,headers={"User-Agent":UA,"Accept":accept},timeout=(12,65),allow_redirects=False,stream=True) as r:
                    if r.is_redirect:
                        url=urljoin(r.url,r.headers["Location"]);params=None;continue
                    if r.status_code in (401,403,429):raise PermissionError("HTTP "+str(r.status_code)+"; deferred")
                    r.raise_for_status()
                    if r.status_code!=200:raise ValueError("unexpected HTTP status "+str(r.status_code))
                    data=bytearray()
                    for chunk in r.iter_content(65536):
                        data.extend(chunk)
                        if len(data)>MAX:raise ValueError("response too large")
                    return bytes(data)
            raise ValueError("redirect limit")
        except (requests.exceptions.Timeout,requests.exceptions.ConnectionError,requests.exceptions.HTTPError) as e:
            if isinstance(e,requests.exceptions.HTTPError) and e.response is not None and e.response.status_code not in (500,502,503,504):raise
            if attempt:raise
            time.sleep(2)
def xml(raw):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise ValueError("DTD not allowed")
    return etree.fromstring(raw,parser=etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))
def csv_xml(raw):
    content=raw.decode("utf-8-sig")
    csv.field_size_limit(MAX)
    fragments=[]
    for row in csv.reader(io.StringIO(content),strict=True):
        if not row or all(not x.strip() for x in row):continue
        if len(row)!=1:raise ValueError("expected single CSV column")
        cell=row[0].strip()
        if not cell.startswith("<"):
            if not fragments and key(cell) in {"dados","dadosresumo","xml","projeto","indicacao","requerimento","proposicao"}:continue
            raise ValueError("unexpected CSV content")
        fragments.append(xml(cell.encode()))
    if not fragments:raise ValueError("no XML fragments")
    return fragments
def proposition_rows(raw,kind,fmt):
    roots=csv_xml(raw) if fmt=="csv" else [xml(raw)]
    rows=[]
    for root in roots:
        nodes=[n for n in root.iter() if local(n.tag).lower() in (KINDS[kind],"proposicao")]
        if not nodes and local(root.tag).lower()!=kind:raise ValueError("unexpected XML root "+local(root.tag))
        for n in nodes:
            rec={key(k):plain(v) for k,v in n.attrib.items() if key(k) in PROPS}
            for c in n:
                k=key(local(c.tag))
                if k in PROPS:rec[k]=plain(" ".join(c.itertext()))
            authors=[plain(a.get("nome") or " ".join(a.itertext())) for a in n.iter() if local(a.tag).lower()=="autor"]
            if authors:rec["autores"]=list(dict.fromkeys(x for x in authors if x))
            if not rec.get("numero") or not rec.get("ano"):raise ValueError("missing proposition identity")
            if not rec.get("docid") and fmt=="csv":raise ValueError("missing listing docid")
            rows.append(rec)
    return rows
def json_rows(raw):
    data=json.loads(raw)
    if not isinstance(data,list) or not all(isinstance(r,dict) for r in data):raise ValueError("unexpected JSON")
    selected=[]
    for r in data:
        rec={}
        for k,v in r.items():
            if key(k) not in PUBLIC:continue
            if isinstance(v,dict):v=v.get("date")
            if isinstance(v,(str,int,float)):rec[k]=plain(v)
        if not rec:raise ValueError("no recognized public fields")
        selected.append(rec)
    return selected
def cache_name(name):return CACHE/(name+"-"+str(YEAR)+".json")
def read_cache(name):
    try:return json.loads(cache_name(name).read_text(encoding="utf-8"))
    except (OSError,ValueError):return None
def save_cache(name,data):
    CACHE.mkdir(exist_ok=True)
    p=cache_name(name);temp=p.with_suffix(".tmp")
    temp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8");temp.replace(p)
def date_value(r):
    s=r.get("datapublicacao","")
    for fmt in ("%Y-%m-%d","%d/%m/%Y","%Y-%m-%dT%H:%M:%S"):
        try:return dt.datetime.strptime(s,fmt).isoformat()
        except ValueError:pass
    return ""
def collect(name,path,params,fmt,previous):
    if name in KINDS:
        try:
            raw=get(path,params,fmt);rows=proposition_rows(raw,name,fmt)
        except (ValueError,etree.XMLSyntaxError,csv.Error) as e:
            print("ALEPE FORMAT",name,"CSV unavailable:",str(e)[:150],flush=True)
            fmt="xml";params=dict(params,formato=fmt)
            raw=get(path,params,fmt);rows=proposition_rows(raw,name,fmt)
        rows.sort(key=date_value,reverse=True)
    else:
        raw=get(path,params,fmt);rows=json_rows(raw)
    # Cache only normalized public records, never raw personal data.
    old=previous.get("rows",[]) if previous else []
    digest=lambda r:hashlib.sha256(json.dumps(r,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    oldhash={digest(x) for x in old}
    changed=[x for x in rows if digest(x) not in oldhash] if previous else []
    status={"source":name,"status":"ok","count":len(rows),"format":fmt,"collected_at":NOW.isoformat(),"initial_baseline":previous is None,"changed_count":len(changed),"leads":(changed if previous else rows)[:10]}
    save_cache(name,{"at":NOW.isoformat(),"rows":rows})
    return status,rows,changed
def detail(kind,row):
    number=int(row["numero"]);year=int(row["ano"])
    raw=get("proposicoes/"+kind+"/",{"numero":number,"ano":year,"formato":"xml"},"xml")
    root=xml(raw)
    schema=xml(get("xsds/get.php",{"arquivo":SCHEMAS[kind]},"xsd"))
    # no external schema resolution, no relaxed validation
    validator=etree.XMLSchema(schema)
    records=proposition_rows(raw,kind,"xml")
    if len(records)!=1 or int(records[0]["numero"])!=number or int(records[0]["ano"])!=year:raise ValueError("detail identity mismatch")
    result={"status":"ok","xsd_validated":True,"record":records[0],"source":BASE+"proposicoes/"+kind+"/?numero="+str(number)+"&ano="+str(year)}
    if not validator.validate(root):
        # The observed 2026 payload includes extra HTML representations absent
        # from the published XSD. Never label the original as schema-valid.
        errors=[str(e.message)[:250] for e in validator.error_log][:8]
        projected=xml(raw);removed=[]
        for child in list(projected):
            if local(child.tag) in {"materiaHtml","justificativaHtml"}:
                removed.append(local(child.tag));projected.remove(child)
        compatible=bool(removed) and validator.validate(projected)
        projected_errors=[str(e.message)[:250] for e in validator.error_log][:8] if removed and not compatible else []
        # Keep incompatible detail out of automated editorial consumption.
        # This is an explicit validation warning, never a successful XSD check.
        result.pop("record",None)
        result.update(status="schema_drift",xsd_validated=False,
                      projected_xsd_validated=compatible,extra_html_fields=removed,
                      xsd_errors=errors,projected_xsd_errors=projected_errors,
                      editorial_eligible=False,requires_source_verification=True)
    return result
def run():
    report={"checked_at":NOW.isoformat(),"diagnostics":diagnostics(),"sources":[]}
    print("ALEPE NETWORK",json.dumps(report["diagnostics"]),flush=True)
    specs=[("parlamentares","parlamentares/",{"formato":"json"},"json")]
    specs += [(k,"proposicoes/"+k+"/",{"ano":YEAR,"formato":"csv"},"csv") for k in KINDS]
    specs += [(k,k+"/",{"ano":YEAR,"formato":"json"},"json") for k in ("licitacoes","contratos")]
    host_unavailable=False
    for name,path,params,fmt in specs:
        previous=read_cache(name)
        try:
            if host_unavailable:raise RuntimeError("deferred after host connectivity failure; not queried")
            status,rows,changed=collect(name,path,params,fmt,previous)
            if name in KINDS and rows:
                try:status["detail"]=detail(name,(changed or rows)[0])
                except Exception as e:status["detail"]={"status":"error","error":str(e)[:180]}
        except Exception as e:
            if isinstance(e,(requests.exceptions.ConnectTimeout,requests.exceptions.ConnectionError)):host_unavailable=True
            status={"source":name,"status":"error","error":str(e)[:220],"count":None}
            if previous:status["stale_cache"]={"collected_at":previous["at"],"count":len(previous["rows"])}
        report["sources"].append(status)
        print("ALEPE DATA",json.dumps(status,ensure_ascii=False),flush=True)
        Path("alepe-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    # Listing acquisition and detail validation are independent. Incompatible
    # XML detail is quarantined, but verified list records are still available.
    # Actual collection failures and detail transport/identity errors remain fatal.
    failed=[x["source"] for x in report["sources"] if x["status"]!="ok"]
    detail_errors=[x["source"] for x in report["sources"] if x.get("detail",{}).get("status","ok") not in {"ok","schema_drift"}]
    drift=[x["source"] for x in report["sources"] if x.get("detail",{}).get("status")=="schema_drift"]
    report["summary"]={"collection_status":"error" if failed else "ok",
        "detail_validation_status":"error" if detail_errors else ("schema_drift" if drift else "ok"),
        "successful_sources":len(report["sources"])-len(failed),
        "failed_sources":failed,"detail_errors":detail_errors,"quarantined_details":drift,
        "records":sum(x.get("count") or 0 for x in report["sources"] if x["status"]=="ok")}
    Path("alepe-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print("ALEPE SUMMARY",json.dumps(report["summary"],ensure_ascii=False),flush=True)
    if drift:print("::warning title=ALEPE XSD incompatível::Detalhes XML em quarentena: "+", ".join(drift)+". Conferência da fonte obrigatória; listagens coletadas separadamente.",flush=True)
    summary=os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as out:
            out.write("## ALEPE — resultado editorial\n\n")
            out.write("Fontes coletadas: "+str(report["summary"]["successful_sources"])+"/"+str(len(report["sources"]))+"; registros: "+str(report["summary"]["records"])+".\n\n")
            out.write("Validação dos detalhes: "+report["summary"]["detail_validation_status"]+".\n\n")
            if drift:out.write("⚠️ XML detalhado em quarentena: "+", ".join(drift)+". XSD oficial incompatível; não usar detalhes automaticamente.\n\n")
            if failed or detail_errors:out.write("Falhas reais: "+", ".join(failed+detail_errors)+".\n")
    if failed or detail_errors:raise SystemExit(1)
if __name__=="__main__":run()
