"""Collect CGU open amendments, preserving individual financial stages.
Editorial leads only: no automatic publication, no personal beneficiary data."""
import csv
import datetime as dt
import hashlib
import io
import json
import re
import tempfile
import unicodedata
import zipfile
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from public_transport import public_get

SOURCE="https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares/UNICO"
DOC="https://portaldatransparencia.gov.br/dicionario-de-dados/emendas-parlamentares"
HOSTS={"portaldatransparencia.gov.br","www.portaldatransparencia.gov.br","dadosabertos-download.cgu.gov.br"}
MAX_DOWNLOAD=150*1024*1024
MAX_UNPACKED=1200*1024*1024
YEAR=dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).year
FIELDS=("codigo da emenda","ano da emenda","tipo da emenda","nome do autor da emenda","municipio","codigo municipio ibge","codigo uf ibge","uf","nome funcao","nome subfuncao","nome acao","valor empenhado","valor liquidado","valor pago","valor restos a pagar pagos")
MONEY=("valor empenhado","valor liquidado","valor pago","valor restos a pagar pagos")
REGION={"arcoverde","ibimirim","pesqueira","tupanatinga","custodia","buique","pedra","venturosa","sertania","belem de sao francisco"}
def norm(s):
    return " ".join(unicodedata.normalize("NFKD",str(s or "")).encode("ascii","ignore").decode().lower().strip().split())
def money(s):
    v=str(s or "").strip()
    if not v:return Decimal(0)
    if not re.fullmatch(r"-?[\d.]+,\d{2}",v):raise ValueError("unrecognized monetary format")
    return Decimal(v.replace(".","").replace(",","."))
def download(file):
    url=SOURCE
    for _ in range(5):
        p=urlsplit(url)
        if p.scheme!="https" or p.hostname not in HOSTS or p.username:raise ValueError("unexpected download origin")
        with public_get(url,timeout=(15,80),headers={"User-Agent":"O Estopim public data monitor/1.0"},allow_redirects=False,stream=True) as resp:
            if resp.is_redirect:url=urljoin(url,resp.headers["Location"]);continue
            resp.raise_for_status()
            sha=hashlib.sha256();size=0
            for chunk in resp.iter_content(1024*1024):
                size+=len(chunk)
                if size>MAX_DOWNLOAD:raise ValueError("download limit exceeded")
                file.write(chunk);sha.update(chunk)
            file.seek(0)
            return {"download_url":url,"last_modified":resp.headers.get("Last-Modified"),"sha256":sha.hexdigest(),"bytes":size}
    raise ValueError("too many redirects")
def collect(file):
    with zipfile.ZipFile(file) as z:
        candidates=[m for m in z.infolist() if norm(Path(m.filename).name)=="emendasparlamentares.csv"]
        if len(candidates)!=1:raise ValueError("expected exactly one EmendasParlamentares.csv")
        member=candidates[0]
        if member.file_size>MAX_UNPACKED:raise ValueError("CSV size limit exceeded")
        with z.open(member) as raw:
            # CGU historically distributes semicolon-separated Latin-1 CSV.
            sample=raw.read(65536)
            try:sample.decode("utf-8-sig");encoding="utf-8-sig"
            except UnicodeDecodeError:encoding="latin-1"
        with z.open(member) as raw:
            reader=csv.DictReader(io.TextIOWrapper(raw,encoding=encoding,newline=""),delimiter=";")
            columns={norm(k):k for k in (reader.fieldnames or [])}
            required={"codigo da emenda","ano da emenda","uf","municipio",*MONEY}
            if not required.issubset(columns):raise ValueError("missing required fields: "+str(sorted(required-columns.keys())))
            counts={"scanned":0,"pe_current_year":0,"regional_current_year":0}
            leads=[];public_rows=[]
            for row in reader:
                counts["scanned"]+=1
                def get(k):return (row.get(columns.get(k,"")) or "").strip()
                if get("ano da emenda")!=str(YEAR):continue
                if norm(get("uf")) not in {"pe","pernambuco"} and get("codigo uf ibge")!="26":continue
                counts["pe_current_year"]+=1
                city=norm(get("municipio"))
                regional=city in REGION
                if regional:counts["regional_current_year"]+=1
                # Preserve source rows instead of summing overlapping classifications.
                values={k:str(money(get(k))) for k in MONEY}
                rec={k:get(k) for k in FIELDS if k in columns and k not in MONEY}
                rec.update(values)
                rec["regional_priority"]=regional
                rec["source_url"]="https://portaldatransparencia.gov.br/emendas"
                rank=(regional,Decimal(values["valor pago"]),Decimal(values["valor empenhado"]))
                leads.append((rank,rec))
                public_rows.append(rec)
                if len(leads)>200:leads=sorted(leads,key=lambda x:x[0],reverse=True)[:50]
            return dict(counts,year=YEAR,encoding=encoding,public_rows=public_rows,leads=[r for _,r in sorted(leads,key=lambda x:x[0],reverse=True)[:30]])
def main():
    report={"checked_at":dt.datetime.now(dt.timezone.utc).isoformat(),"source":SOURCE,"dictionary":DOC,"purpose":"editorial leads; amendment year is not payment date"}
    try:
        with tempfile.TemporaryFile() as f:
            report.update(download(f));report.update(collect(f))
        report["status"]="ok"
        print("CGU emendas OK",json.dumps({k:v for k,v in report.items() if k not in ("leads","public_rows")},ensure_ascii=False),flush=True)
        for row in report["leads"][:10]:print("CGU LEAD",json.dumps(row,ensure_ascii=False),flush=True)
    except Exception as e:
        report["status"]="error";report["error"]=str(e)[:250]
        print("CGU ERROR",report["error"],flush=True)
    Path("cgu-emendas-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    if report["status"]!="ok":raise SystemExit(1)
if __name__=="__main__":main()
