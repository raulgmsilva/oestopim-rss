"""Build public read-only snapshots from the collectors, not raw API responses."""
import json,re,datetime as dt,unicodedata
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(".")
STATE={
"parlamentares":"https://dadosabertos.alepe.pe.gov.br/api/v1/parlamentares/",
"projetos":"https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/projetos/",
"indicacoes":"https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/indicacoes/",
"requerimentos":"https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/requerimentos/",
"licitacoes":"https://dadosabertos.alepe.pe.gov.br/api/v1/licitacoes/",
"contratos":"https://dadosabertos.alepe.pe.gov.br/api/v1/contratos/"}
FED={"camara_proposicoes","camara_votacoes","camara_agenda","senado_materias","pncp_contratos_pe"}
EXTRA={"alepe_pncp_contratos","alepe_tce_contratos","alepe_tce_licitacoes"}
ALLOW=set("""docid id uri numero ano legislatura tipo subtipo siglatipo ementa descricao descricaoementa ementamateria datapublicacao dataapresentacao data datahoraregistro datahorainicio situacao status resultado aprovacao autores autor nomeautor nome nomeparlamentar partido siglapartido siglauf codigomateria numeromateria anomateria siglasubtipomateria descricaosubtipomateria identificacao identificacaomateria dataultimaatualizacao indicadortramitando tramitando numeroprocesso numeromodalidade modalidade objeto objetocontrato objeto compra objetocompra valorestimado valoradjudicado valorglobal valorinicial valorcontratado valor numerocontrolepncp numerocontratoempenho numerocontrato numerolicitacao anolicitacao vigenciainicio vigenciafim dataassinatura datapublicacaopncp dataatualizacao orgaoentidade unidadeorgao razaosocial municipionome ufsigla titulo url codigoug codigopl descricaoobjeto especificacaoobjeto objetoconformeedital valororcamentoestimativo datasessaoabertura situacaolicitacao estagiolicitacao totaladjudicadolicitacao unidadegestora codigocontrato dataemissaoedital anomodalidade codigodaemenda anodaemenda tipodaemenda nomedoautordaemenda municipio codigomunicipioibge codigoufibge uf nomefuncao nomesubfuncao nomeacao valorempenhado valorliquidado valorpago valorrestosapagarpagos""".split())
def key(s):return re.sub(r"[^a-z0-9]","",unicodedata.normalize("NFKD",str(s)).encode("ascii","ignore").decode().lower())
def clean(v):
    if isinstance(v,dict):return {k:clean(x) for k,x in v.items() if key(k) in ALLOW}
    if isinstance(v,list):return [clean(x) for x in v[:100]]
    if isinstance(v,(str,int,float,bool)):
        s=str(v)
        s=re.sub(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b","[dado pessoal omitido]",s)
        s=re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}","[e-mail omitido]",s)
        return s[:5000]
    return None
def read(p):return json.loads(Path(p).read_text(encoding="utf-8"))
def save(name,report_at,incoming):
    path=ROOT/name
    try:old=read(path).get("datasets",{})
    except (OSError,ValueError):old={}
    retired={"legislative-state-portal.json":{"alepe_agenda"},"legislative-state-extra.json":{"alepe_noticias"}}.get(name,set())
    for k in retired:old.pop(k,None)
    for k,d in incoming.items():
        if k in retired:continue
        if d["status"]=="ok":
            old[k]=d
        elif k in old and old[k].get("rows") is not None:
            old[k]=dict(old[k],status="stale",lastAttempt=report_at)
        else:old[k]=d
    data={"version":1,"checkedAt":report_at,"datasets":old}
    path.write_text(json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    print("PUBLIC SNAPSHOT",name,[(k,d.get("status"),len(d.get("rows",[]))) for k,d in old.items()])
def dataset(r,at,source,rows,scope,coverage):
    return {"status":r.get("status","error"),"observedAt":at if r.get("status")=="ok" else None,"source":source,"sourceCount":r.get("count"),"coverage":coverage,"scope":scope,"rows":[clean(x) for x in rows if isinstance(x,dict)]}
def state():
    report=read("alepe-report.json");out={}
    for r in report["sources"]:
        k=r["source"]
        if k not in STATE:continue
        rows=[]
        if r["status"]=="ok":
            year=dt.datetime.fromisoformat(r["collected_at"]).astimezone(dt.timezone(dt.timedelta(hours=-3))).year
            cache=read(f".alepe-cache/{k}-{year}.json")
            if cache["at"]!=r["collected_at"] or len(cache["rows"])!=r["count"]:raise ValueError("cache/report mismatch")
            rows=cache["rows"]
        out[k]=dataset(r,report["checked_at"],STATE[k],rows,"Listagem oficial; exercício consultado. Não equivale a lei aprovada, despesa paga ou tramitação integral.","listagem")
        out[k]["detailValidation"]=r.get("detail",{}).get("status")
    save("legislative-state.json",report["checked_at"],out)
def federal():
    report=read("public-data-report.json");out={};extra={}
    for r in report["sources"]:
        k=r["source"]
        if k not in FED|EXTRA:continue
        rows=r.get("public_rows",r.get("leads",[]))
        scope={"camara_proposicoes":"Proposições no intervalo recente; até 100 registros da consulta.","camara_votacoes":"Votações no intervalo recente; até 100 registros da consulta.","camara_agenda":"Agenda de hoje e amanhã; até 100 registros da consulta.","senado_materias":"Matérias em tramitação retornadas pela consulta; amostra quando limitada.","pncp_contratos_pe":"Contratos de unidades em Pernambuco, na janela recente; cobertura limitada à paginação consultada."}.get(k,"Fonte oficial complementar; cobertura conforme consulta.")
        d=dataset(r,report["checked_at"],r["endpoint"],rows,scope,"parcial" if r.get("coverage_complete") is False or len(rows)<(r.get("count") or 0) or k.startswith("camara_") else "consulta")
        (out if k in FED else extra)[k]=d
    save("legislative-federal.json",report["checked_at"],out)
    save("legislative-state-extra.json",report["checked_at"],extra)
def cgu():
    r=read("cgu-emendas-report.json");at=r["checked_at"]
    rows=r.get("public_rows",r.get("leads",[]));r["count"]=r.get("pe_current_year")
    d=dataset(r,at,"https://portaldatransparencia.gov.br/emendas",rows,"Emendas do exercício em Pernambuco; valores por registro, não somar classificações sobrepostas. Ano da emenda não é data de pagamento.","parcial" if len(rows)<(r.get("count") or 0) else "consulta")
    d["sourceUpdatedAt"]=r.get("last_modified")
    save("legislative-emendas.json",at,{"emendas":d})
if __name__=="__main__":
    import sys
    {"state":state,"federal":federal,"cgu":cgu}[sys.argv[1]]()
