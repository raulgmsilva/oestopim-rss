"""Publish only explicitly reviewed authorial Wix drafts, with unique covers."""
import os,json
import sync as C
MARK="Apuração editorial: pronto para publicação"
def main():
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publication disabled")
    live={p["id"]:p for p in C.pages("blog/v3/posts/query","posts",("RICH_CONTENT",))}
    published=0
    for d in C.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)):
        if published>=10:break
        # ALEPE propositions must pass the bill-only, strict photographic queue.
        if str(d.get("slug") or d.get("seoSlug") or "").startswith("alepe-api-"):continue
        pid=d["id"];nodes=d.get("richContent",{}).get("nodes",[])
        if not any(C.plain_node(n)==MARK for n in nodes):continue
        if pid in live and any(C.plain_node(n)==MARK for n in live[pid].get("richContent",{}).get("nodes",[])):continue
        text=[C.plain_node(n) for n in nodes]
        if C.CREDITS_HEADING not in text or not C.original_source(nodes) or not any(t.startswith("Imagem de capa: ") for t in text) or not C.cover_id(d):
            print("EDITORIAL READY deferred missing credits/cover",pid);continue
        try:
            payload={"id":pid,"memberId":d["memberId"],"title":d["title"],"excerpt":d.get("excerpt",""),"richContent":d["richContent"],"media":d["media"],"categoryIds":d.get("categoryIds",[])}
            C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            p=C.verify_body(pid,nodes)
            if C.cover_id(p)!=C.cover_id(d):raise RuntimeError("cover mismatch")
            published+=1;print("EDITORIAL READY VERIFIED",pid,p.get("slug"),flush=True)
        except Exception as e:
            print("EDITORIAL READY DEFERRED",pid,str(e)[:160],flush=True)
            if "Auditoria de capas" in str(e) or isinstance(e,RuntimeError):break
    print("EDITORIAL READY SUMMARY",published,flush=True)
if __name__=="__main__":main()
