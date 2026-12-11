"""Fail closed on reused Wix media IDs or matching original image fingerprints.
Manual publications outside this gateway require the same editorial check.
"""
import json, hashlib, re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

ALEPE_PREFIXES=("alepe-api-projetos-","dados-alepe-api-")
class CoverPending(ValueError):
    """A cover is not eligible; keep the editorial item pending."""

def alepe_cover(post):
    return str(post.get("seoSlug") or post.get("slug") or "").startswith(ALEPE_PREFIXES)

def assert_ready(core,mid):
    f=core.api("GET","site-media/v1/files/get-file-by-id?fileId="+quote(mid,safe="._~-"))["file"]
    if f.get("operationStatus")!="READY" or f.get("mediaType")!="IMAGE" or not f.get("hash"):
        raise CoverPending("Capa não confirmada como READY no Wix")
    return f
from concurrent.futures import ThreadPoolExecutor
from PIL import Image,ImageOps
import requests
INDEX=Path("cover-fingerprints.json")
def media_id(p):
    return p.get("media",{}).get("wixMedia",{}).get("image",{}).get("id") or ""
def load():
    try:return json.loads(INDEX.read_text())
    except (OSError,ValueError):return {}
def fingerprint(mid):
    if not re.fullmatch(r"[A-Za-z0-9_.~-]+",mid):raise ValueError("unrecognized Wix media identifier")
    # Use the same image rendition for every cover, so reuploads can be compared.
    original="https://static.wixstatic.com/media/"+quote(mid,safe="._~-")
    u=original+"/v1/fit/w_256,h_256,q_90/cover.jpg"
    def fetch(url,limit):
        with requests.get(url,timeout=(5,12),stream=True) as r:
            r.raise_for_status()
            data=bytearray()
            for b in r.iter_content(65536):
                data.extend(b)
                if len(data)>limit:raise ValueError("cover size exceeded")
            return data
    try:data=fetch(u,4_000_000)
    except requests.HTTPError as e:
        if e.response is None or e.response.status_code not in (400,404,415):raise
        data=fetch(original,15_000_000)
    with Image.open(BytesIO(data)) as im:
        im=ImageOps.exif_transpose(im).convert("RGB")
        normalized=im.resize((64,64),Image.Resampling.LANCZOS)
        pix=list(im.convert("L").resize((9,8),Image.Resampling.LANCZOS).getdata())
        bits=sum((pix[y*9+x]>pix[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))
        return {"sha":hashlib.sha256(normalized.tobytes()).hexdigest(),"dhash":f"{bits:016x}"}
def similar(a,b,threshold=4):
    return a["sha"]==b["sha"] or (int(a["dhash"],16)^int(b["dhash"],16)).bit_count()<=threshold
def archive(core,alepe_ids=None):
    out={}
    for path,key in (("blog/v3/posts/query","posts"),("blog/v3/draft-posts/query","draftPosts")):
        for p in core.pages(path,key):
            mid=media_id(p)
            if alepe_ids is not None and alepe_cover(p):alepe_ids.add(p["id"])
            if mid:out.setdefault(mid,set()).add(p["id"])
    return out
class Guard:
    def __init__(self,core):
        self.core=core;self.alepe_ids=set();self.owners=archive(core,self.alepe_ids);self.index=load();self.unavailable=set()
    def check(self,post,*,reserve=True,strict=False):
        mid=media_id(post);pid=post.get("id")
        strict=strict or alepe_cover(post) or pid in self.alepe_ids
        if not mid:raise CoverPending("Capa não confirmada")
        if strict:assert_ready(self.core,mid)
        others={k for k,v in self.owners.items() if v-{pid}}
        if mid in others:raise CoverPending("Capa já utilizada em outra matéria")
        missing=others-self.index.keys()
        # The independent audit may have completed in another checkout. Refresh
        # the missing signatures in this publishing run instead of rejecting an
        # entire feed simply because the persisted index is out of date.
        if len(missing)>1200:raise CoverPending("Auditoria de capas ainda incompleta: "+str(len(missing))+" imagens sem assinatura")
        unavailable=missing & self.unavailable
        if unavailable:raise CoverPending("Auditoria de capas: "+str(len(unavailable))+" imagens inacessíveis nesta execução")
        def refresh(k):
            try:return k,fingerprint(k)
            except Exception:return k,None
        if missing:
            with ThreadPoolExecutor(max_workers=5) as pool:
                for k,sig in pool.map(refresh,sorted(missing)):
                    if sig:self.index[k]=sig
                    else:self.unavailable.add(k)
        unresolved=others-self.index.keys()
        if unresolved:raise CoverPending("Auditoria de capas: "+str(len(unresolved))+" imagens inacessíveis nesta execução")
        fp=self.index.get(mid) or fingerprint(mid)
        if any(similar(fp,self.index[k],6 if strict else 4) for k in others):raise CoverPending("Capa visualmente repetida no acervo")
        self.index[mid]=fp
        # Reserve even when the subsequent write fails ambiguously.
        if reserve:self.owners.setdefault(mid,set()).add(pid or "reserved:"+str(post.get("seoSlug","")))
    def check_candidate(self,mid):
        self.check({"media":{"wixMedia":{"image":{"id":mid}}}})
def main():
    import sync as core
    owners=archive(core);idx=load()
    missing=sorted(owners.keys()-idx.keys())
    # bounded crawl of public CDN, no retries after denial
    batch=missing[:1200]
    def run(mid):
        try:return mid,fingerprint(mid),None
        except Exception as e:return mid,None,str(e)[:100]
    errors=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        for mid,fp,err in pool.map(run,batch):
            if fp:idx[mid]=fp
            else:errors.append({"id":mid,"error":err})
    INDEX.write_text(json.dumps(idx,separators=(",",":"))+"\n")
    groups=[{"mediaId":mid,"postIds":sorted(ids)} for mid,ids in owners.items() if len(ids)>1]
    report={"uniqueCovers":len(owners),"fingerprinted":len(owners.keys()&idx.keys()),"missing":len(owners.keys()-idx.keys()),"duplicateIdGroups":groups,"errors":len(errors)}
    Path("cover-audit-report.json").write_text(json.dumps(report,indent=2))
    for err in errors[:15]:print("COVER FINGERPRINT ERROR",json.dumps(err))
    print("COVER AUDIT",json.dumps({k:v for k,v in report.items() if k!="duplicateIdGroups"}|{"duplicateGroups":len(groups)}))
if __name__=="__main__":main()
