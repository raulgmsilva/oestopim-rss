"""Official gazettes: resolve the publication, not an unrelated AI search.

An identified and verified edition PDF has priority. Otherwise preserve the
publisher's official act URL, or link to its official consultation portal.
Never invent a date or confuse the Executive with the Legislative gazette.
"""
import re,copy,unicodedata,logging
from datetime import date,timedelta
from functools import lru_cache
from urllib.parse import urlsplit
from public_transport import public_get

DOU="https://www.in.gov.br/leiturajornal"
PE="https://diariooficial.cepe.com.br/diariooficialweb/"
ALEPE="https://www.alepe.pe.gov.br/do/"
MPPE="https://portal.mppe.mp.br/diario-oficial"
AMUPE="https://www.diariomunicipal.com.br/amupe/pesquisar"
TCE="https://portal.tcepe.tc.br/diario-publico/"
DIRECTORY="https://www.mpm.mp.br/diarios-online"
JUSTICE="https://www.cnj.jus.br/dje/"
USA="https://www.federalregister.gov/"
STATES={
"acre":"https://www.diario.ac.gov.br/","alagoas":"https://www.imprensaoficial.al.gov.br/",
"amapa":"https://diofe.portal.ap.gov.br/","amazonas":"https://diario.imprensaoficial.am.gov.br/",
"bahia":"https://dool.egba.ba.gov.br/","ceara":"https://pesquisa.doe.seplag.ce.gov.br/",
"distrito federal":"https://www.dodf.df.gov.br/","espirito santo":"https://ioes.dio.es.gov.br/",
"goias":"https://diariooficial.abc.go.gov.br/","maranhao":"https://www.diariooficial.ma.gov.br/",
"mato grosso":"https://www.iomat.mt.gov.br/","mato grosso do sul":"https://www.imprensaoficial.ms.gov.br/",
"minas gerais":"https://www.jornalminasgerais.mg.gov.br/","para":"https://www.ioepa.com.br/portal/",
"paraiba":"https://auniao.pb.gov.br/doe","parana":"https://www.documentos.dioe.pr.gov.br/",
"pernambuco":PE,"piaui":"https://www.diariooficial.pi.gov.br/","rio de janeiro":"https://www.ioerj.com.br/",
"rio grande do norte":"https://www.diariooficial.rn.gov.br/","rio grande do sul":"https://www.diariooficial.rs.gov.br/",
"rondonia":"https://diof.ro.gov.br/","roraima":"https://imprensaoficial.rr.gov.br/",
"santa catarina":"https://doe.sea.sc.gov.br/","sao paulo":"https://www.doe.sp.gov.br/",
"sergipe":"https://segrase.se.gov.br/diario-oficial","tocantins":"https://diariooficial.to.gov.br/"}
PORTALS={DOU,PE,ALEPE,MPPE,AMUPE,TCE,DIRECTORY,JUSTICE,USA,*STATES.values()}
def norm(s):return unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().casefold()
STATE_RX="|".join(s.replace(" ","\\s+") for s in sorted(STATES,key=len,reverse=True))
# Unicode spelling variants, kept separate from upper-case acronyms.
STATE_NAMES="Acre|Alagoas|Amapá|Amazonas|Bahia|Ceará|Distrito Federal|Espírito Santo|Goiás|Maranhão|Mato Grosso do Sul|Mato Grosso|Minas Gerais|Paraíba|Paraná|Pará|Pernambuco|Piauí|Rio de Janeiro|Rio Grande do Norte|Rio Grande do Sul|Rondônia|Roraima|Santa Catarina|São Paulo|Sergipe|Tocantins"
FULL=re.compile(r"(?<![\w-])(?:di[aá]rios?\s+oficia(?:l|is)(?:\s+eletr[oô]nico)?(?:\s+(?:da\s+Uni[aã]o|da\s+Assembleia Legislativa(?:\s+d[eo]\s+(?:Estado\s+de\s+)?Pernambuco)?|da\s+Alepe|do\s+(?:Poder\s+)?Legislativo|do\s+MPPE|do\s+Minist[eé]rio P[uú]blico(?:\s+de Pernambuco)?|do\s+TCE(?:-PE)?|dos\s+Munic[ií]pios(?:\s+de Pernambuco)?|do\s+Munic[ií]pio(?:\s+de Arcoverde)?|de Arcoverde|d[eo]\s+(?:Estado\s+d[eo]\s+)?(?:"+STATE_NAMES+r")|do\s+Estado|norte-americano|dos\s+Estados Unidos))?|di[aá]rio\s+da\s+justi[cç]a(?:\s+eletr[oô]nico(?:\s+nacional)?)?|Federal Register)(?![\w-])",re.I)
ACR=re.compile(r"(?<![\w-])(?:DOU|DOE-PE|DOE|D\.O\.U\.?)(?![\w-])")
CREDIT=re.compile(r"^(?:créditos e fontes(?: originais)?|autoria original:|curadoria:|publicação original:|imagem de capa:|crédito da imagem:|imagem interna:|licença de|observação editorial:|observação sobre a imagem:|áudio original|assistir ao vídeo original|foto da autoria:)",re.I)
MONTHS={x:i+1 for i,x in enumerate("janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro".split())}
def text(n):return n.get("textData",{}).get("text") or "".join(text(x) for x in n.get("nodes",[]))
def link(ds):return next((d.get("linkData",{}).get("link",{}).get("url","") for d in ds if d.get("type")=="LINK"),"")
def editorial(ds):return any(d.get("type")=="COLOR" and d.get("colorData",{}).get("foreground","").lower()=="#d20000" for d in ds) and any(d.get("type")=="LINK" for d in ds)
def official_gazette_url(u):
    try:
        p=urlsplit(u);h=p.hostname or "";path=p.path.lower()
        if p.scheme not in ("https","http") or p.username or p.password:return False
        if u.rstrip("/") in {x.rstrip("/") for x in PORTALS}:return True
        if h in ("diariooficial.cepe.com.br","portal.cepe.com.br") and (path.startswith("/1/arquivos/") or path.startswith("/diariooficialweb") or path=="/diario-oficial"):return True
        if h in ("www.diariomunicipal.com.br","diariomunicipal.com.br") and path.startswith("/amupe/"):return True
        if h=="www.federalregister.gov" and (path.startswith("/documents/") or path=="/"):return True
        if h.endswith(".in.gov.br") or h=="in.gov.br":return bool(re.search(r"/leiturajornal|/web/dou(?:/|$)|/imprensa/servlet/inpdfviewer|/servicos/diario-oficial-da-uniao",path))
        if h in ("www.alepe.pe.gov.br","alepe.pe.gov.br") and (path=="/servicos/download.php" and "diario-oficial-" in p.query.lower() or path.rstrip("/")=="/do" or "/diario-oficial" in path or "/flip/pubs/diario-oficial-" in path):return True
        if h.endswith((".gov.br",".leg.br",".jus.br",".mp.br",".tc.br")) and re.search(r"/diario[-_]?oficial|/diario[-_]?publico|/diario[-_]?da[-_]?justica|/djen(?:/|$)",path):return True
        return False
    except (ValueError,TypeError):return False
def journal(mention,local,whole,slug):
    t=norm(mention);p=norm(local);w=norm(whole)
    if t=="federal register" or "norte-americano" in t or "estados unidos" in t:return "usa"
    if "justica" in t:return "justice"
    if "uniao" in t or t in ("dou","d.o.u","d.o.u."):return "dou"
    if "mppe" in t or "ministerio publico" in t and ("pernambuco" in w or "mppe" in w):return "mppe"
    if "tce" in t and ("pernambuco" in w or "tce-pe" in w):return "tce"
    if "alepe" in t or "assembleia legislativa" in t or "legislativo" in t and ("alepe" in w or "pernambuco" in w):return "alepe"
    if "municipi" in t or "arcoverde" in t:return "amupe" if ("pernambuco" in w or "arcoverde" in w or "amupe" in w) else "directory"
    if t=="doe-pe":return "pernambuco"
    for state in sorted(STATES,key=len,reverse=True):
        if re.search(r"\b"+re.escape(state)+r"$",t):return state
    # Explicitly cited source in the article overrides generic shorthand only
    # when there is no competing journal in that article.
    explicit=set()
    for m in FULL.finditer(whole):
        z=norm(m.group())
        if "uniao" in z:explicit.add("dou")
        elif "alepe" in z or "assembleia legislativa" in z:explicit.add("alepe")
        elif "mppe" in z:explicit.add("mppe")
        elif "pernambuco" in z:explicit.add("pernambuco")
    if len(explicit)==1:return next(iter(explicit))
    if re.search(r"\b(?:federal register|norte-americano)\b",p):return "usa"
    if "pernambuco" in w and re.search(r"\bsancionad[ao]|\bsancao|\bgovernadora\b",p):return "pernambuco"
    if re.search(r"\b(?:alepe|assembleia legislativa)\b",p) and "pernambuco" in w:return "alepe"
    if re.search(r"\b(?:do estado|governo do estado|governo de pernambuco|raquel lyra|cepe|cprh|upe)\b",p) and "pernambuco" in w:return "pernambuco"
    if slug.startswith("alepe-api-projetos-"):return "alepe"
    if slug.startswith("doe-pe-") or ("pernambuco" in w and "do estado" in t):return "pernambuco"
    if slug.startswith(("agencia-camara-","agencia-senado-","agencia-brasil-","agencia-gov-","agencia-radio-")) or re.search(r"\b(?:ministerio|anvisa|presidente da republica|governo federal|antt|medida provisoria)\b",p):return "dou"
    if "pernambuco" in w and not re.search(r"\b(?:uniao|governo federal)\b",p):return "pernambuco"
    return "alepe" if slug.startswith("alepe-api-projetos-") else "directory"
def dates(s,reference=""):
    s=norm(s);found=set()
    try:ref=date.fromisoformat(reference[:10])
    except ValueError:ref=None
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b|\b(20\d{2})-(\d{2})-(\d{2})\b|\b(\d{1,2})(?:o)?\s+de\s+("+"|".join(MONTHS)+r")(?:\s+de\s+(20\d{2}))?\b",s):
        try:
            if m.group(1):d=date(int(m.group(3)),int(m.group(2)),int(m.group(1)))
            elif m.group(4):d=date(int(m.group(4)),int(m.group(5)),int(m.group(6)))
            elif m.group(9) or ref:
                y=int(m.group(9)) if m.group(9) else ref.year
                d=date(y,MONTHS[m.group(8)],int(m.group(7)))
                if not m.group(9) and ref and d>ref+timedelta(days=7):d=d.replace(year=y-1)
            else:continue
            found.add(d.isoformat())
        except ValueError:continue
    return found
def edition_date(local,whole,slug,reference):
    # Source captions carry the exact edition date; an act's signing date is
    # not necessarily its publication date. Prefer unambiguous source metadata.
    docdates=set()
    for row in whole.split("\n"):
        if re.search(r"^(?:fonte documental|documento original|fonte complementar|fonte e materia original|analise politica)",norm(row)) and FULL.search(row):
            docdates.update(dates(row,reference))
    if len(docdates)==1:return next(iter(docdates))
    if slug.startswith("alepe-api-projetos-"):
        from legal_links import alepe_catalog
        m=re.fullmatch(r"alepe-api-projetos-(20\d{2})-(\d+)-(\d+)",slug)
        if m:
            rows=[r for r in alepe_catalog() if str(r.get("ano"))==m[1] and str(r.get("numero"))==m[2] and str(r.get("docid"))==m[3]]
            if len(rows)==1:
                try:
                    from datetime import datetime
                    return datetime.strptime(rows[0]["datapublicacao"],"%d/%m/%Y").date().isoformat()
                except (KeyError,ValueError,TypeError):pass
    match=re.match(r"doe-pe-(20\d{2})(\d{2})(\d{2})-",slug)
    if match:return "-".join(match.groups())
    # A date of retroactive effect or signature must not be used as the publication date.
    safe=re.split(r"\b(?:com efeitos retroativos|efeitos retroativos|retroativamente|assinad[ao] em)\b",norm(local),maxsplit=1)[0]
    ds=set()
    for m in FULL.finditer(safe):
        near=safe[m.end():m.end()+100]
        if re.match(r"\s*(?:\(dou\)\s*)?[,—-]?\s*(?:do dia|de|em)\s+\d",near):ds.update(dates(near,reference))
    if len(ds)==1:return next(iter(ds))
    if not ds and reference:
        try:
            ref=date.fromisoformat(reference[:10])
            # Use explicit weekday/day only if it matches the article's original
            # date or one of the preceding six days, not the import date blindly.
            m=re.search(r"(?:segunda|terca|quarta|quinta|sexta)(?:-feira)?\s*\((\d{1,2})\)",safe)
            if m:
                for i in range(7):
                    d=ref-timedelta(days=i)
                    if d.day==int(m.group(1)) and d.weekday()=={"segunda":0,"terca":1,"quarta":2,"quinta":3,"sexta":4}[m.group(0).split("-")[0].split()[0]]:return d.isoformat()
        except ValueError:pass
    return ""
@lru_cache(maxsize=256)
def verified_pdf(kind,iso):
    if not iso:return ""
    confirmed={("alepe","2026-12-10"):"https://www.alepe.pe.gov.br/Flip/pubs/diario-oficial-2026-12-10/Flip.pdf",("pernambuco","2026-12-08"):"https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/2026-12-08/2026-12-08.pdf"}
    if (kind,iso) in confirmed:return confirmed[(kind,iso)]
    if kind=="alepe":url=f"https://www.alepe.pe.gov.br/Flip/pubs/diario-oficial-{iso}/Flip.pdf"
    elif kind=="pernambuco":url=f"https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/{iso}/{iso}.pdf"
    else:return ""
    try:
        with public_get(url,stream=True,timeout=(4,9),headers={"Range":"bytes=0-63","User-Agent":"O Estopim editorial reader/1.0"}) as r:
            if r.status_code not in (200,206) or not official_gazette_url(r.url):return ""
            if next(r.iter_content(64),b"").startswith(b"%PDF-"):return r.url
    except Exception:pass
    return ""
def resolve(kind,local,whole,slug,reference,originals):
    iso=edition_date(local,whole,slug,reference)
    related=[]
    for u in originals:
        if not official_gazette_url(u):continue
        h=urlsplit(u).hostname or "";path=urlsplit(u).path.lower()
        match=(kind=="dou" and (h=="in.gov.br" or h.endswith(".in.gov.br"))) or (kind=="alepe" and h.endswith("alepe.pe.gov.br")) or (kind=="pernambuco" and h=="diariooficial.cepe.com.br") or (kind=="mppe" and h.endswith("mppe.mp.br")) or (kind=="amupe" and h.endswith("diariomunicipal.com.br")) or (kind=="usa" and h=="www.federalregister.gov")
        stamped=re.search(r"20\d{2}-\d{2}-\d{2}",path)
        if stamped and iso and stamped.group()!=iso:continue
        if match and (".pdf" in path or "/web/dou/-/" in path or "/materia/" in path):related.append(u)
    if len(set(related))==1:return related[0]
    if kind in ("pernambuco","alepe"):
        # Extra editions are not interchangeable with regular ones.
        pdf=verified_pdf(kind,iso) if not re.search(r"edi[cç][aã]o extra|extraordin[aá]ria",local,re.I) else ""
        if pdf:return pdf
        return PE if kind=="pernambuco" else ALEPE
    if kind=="dou":
        if iso and not re.search(r"edi[cç][aã]o extra|extraordin[aá]ria",local,re.I):
            d=date.fromisoformat(iso)
            sec=re.search(r"se[cç][aã]o\s*([123])\b",local,re.I)
            # Normative acts are ordinarily in section 1; don't assign a section
            # to an unspecified appointment, contract or general mention.
            section=sec.group(1) if sec else "1" if re.search(r"\b(?:lei|decreto|medida provis[oó]ria)\b",local,re.I) else ""
            return DOU+"?data="+d.strftime("%d-%m-%Y")+("&secao=dou"+section if section else "")
        return DOU
    return {"mppe":MPPE,"amupe":AMUPE,"tce":TCE,"usa":USA,"justice":JUSTICE,"directory":DIRECTORY,**STATES}.get(kind,DIRECTORY)
def mentions(s,whole):
    found=[(m.start(),m.end(),m.group()) for m in FULL.finditer(s)]
    for m in ACR.finditer(s):
        if m.group()=="DOE" and not re.search(r"di[aá]rio oficial|publica[cç][aã]o|edi[cç][aã]o|publicad[ao]|decreto|portaria",s,re.I):continue
        if m.group().startswith("DOU") and not re.search(r"di[aá]rio oficial|publica[cç][aã]o|edi[cç][aã]o|publicad[ao]|portaria|lei",s,re.I) and not re.search(r"di[aá]rio oficial da uni[aã]o",whole,re.I):continue
        if not any(a<m.end() and b>m.start() for a,b,_ in found):found.append((m.start(),m.end(),m.group()))
    return sorted(found)
def enrich(nodes,title="",slug="",reference=""):
    whole=title+"\n"+"\n".join(text(n) for n in nodes)
    if not (FULL.search(whole) or ACR.search(whole)):return copy.deepcopy(nodes),0
    original=[]
    def visit(n):
        u=link(n.get("textData",{}).get("decorations",[]))
        if official_gazette_url(u):original.append(u)
        for c in n.get("nodes",[]):visit(c)
    for n in nodes:visit(n)
    count=0
    def transform(n):
        nonlocal count
        if n.get("type") not in ("PARAGRAPH","HEADING","LIST_ITEM","ORDERED_LIST","BULLETED_LIST","BLOCKQUOTE"):return copy.deepcopy(n)
        children=n.get("nodes",[])
        if not children:return copy.deepcopy(n)
        if not all(c.get("type")=="TEXT" for c in children):return {**copy.deepcopy(n),"nodes":[transform(c) for c in children]}
        value=text(n);ranges=[];spans=[];pos=0
        for c in children:
            v=text(c);spans.append((pos,pos+len(v),c));pos+=len(v)
        for a,b,m in mentions(value,whole):
            overlap=[c for x,y,c in spans if x<b and y>a]
            direct=[link(c.get("textData",{}).get("decorations",[])) for c in overlap]
            exact=[u for u in direct if official_gazette_url(u) and (".pdf" in urlsplit(u).path.lower() or "/web/dou/-/" in urlsplit(u).path.lower())]
            if len(set(exact))==1:dest=exact[0]
            else:dest=resolve(journal(m,value,whole,slug),value,whole,slug,reference,original)
            # Don't override unrelated original links (including article citations).
            if any(u and not official_gazette_url(u) and not editorial(c.get("textData",{}).get("decorations",[])) for u,c in zip(direct,overlap)):continue
            ranges.append((a,b,dest))
        if not ranges:return copy.deepcopy(n)
        out=[]
        for x,y,c in spans:
            td=c.get("textData",{});ds=td.get("decorations",[])
            cuts=sorted({x,y,*[max(x,min(y,i)) for a,b,_ in ranges for i in (a,b) if a<y and b>x]})
            for a,b in zip(cuts,cuts[1:]):
                if a==b:continue
                dest=next((u for l,r,u in ranges if l<=a and b<=r),None);nd=ds
                if dest and (link(ds)!=dest or not editorial(ds) or not any(d.get("linkData",{}).get("link",{}).get("target")=="BLANK" for d in ds if d.get("type")=="LINK")):
                    nd=[copy.deepcopy(d) for d in ds if d.get("type") not in ("LINK","COLOR","BOLD","UNDERLINE")]+[{"type":"LINK","linkData":{"link":{"url":dest,"target":"BLANK"}}},{"type":"BOLD","fontWeightValue":700},{"type":"COLOR","colorData":{"foreground":"#d20000"}},{"type":"UNDERLINE"}]
                    count+=1
                q=copy.deepcopy(c)
                if a!=x or b!=y:q.pop("id",None)
                q["textData"]={**td,"text":value[a:b],"decorations":nd};out.append(q)
        return {**copy.deepcopy(n),"nodes":out}
    # Keep credit table and its source hyperlinks intact, even though its
    # metadata is used to resolve body mentions.
    out=[];credits=False
    for n in nodes:
        v=text(n).strip()
        if re.fullmatch(r"créditos e fontes(?: originais)?",v,re.I):credits=True
        out.append(copy.deepcopy(n) if credits or CREDIT.match(v) or re.match(r"^(?:agência de origem|fonte e matéria original|fonte complementar|documento original):",v,re.I) else transform(n))
    if [text(n) for n in out]!=[text(n) for n in nodes]:raise ValueError("Texto editorial alterado")
    return out,count
