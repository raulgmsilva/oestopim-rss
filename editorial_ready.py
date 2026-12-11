"""Publish only explicitly reviewed authorial Wix drafts, with unique covers."""
import os,json
import sync as C
from credits_format import normalize as normalize_credits
MARK="Apuração editorial: pronto para publicação"

def credit_blocks(nodes):
    """Read both the existing paragraph credits and the site's credit tables."""
    for node in nodes:
        if node.get("type")=="TABLE":
            yield from node.get("nodes",[])
        else:
            yield node

def reviewed_nodes(draft,live_ids):
    # A reviewed queue may publish new drafts only. Never publish a live post's
    # unrelated pending changes or republish old material because of a marker.
    if draft["id"] in live_ids:return None
    if str(draft.get("slug") or draft.get("seoSlug") or "").startswith("alepe-api-"):return None
    nodes=draft.get("richContent",{}).get("nodes",[])
    if not any(C.plain_node(n)==MARK for n in nodes):return None
    nodes=normalize_credits(nodes)
    blocks=list(credit_blocks(nodes))
    text=[C.plain_node(n) for n in blocks]
    if (C.CREDITS_HEADING not in text or not C.original_source(blocks)
            or not any(t.startswith("Imagem de capa: ") for t in text)
            or not C.cover_id(draft)):
        raise ValueError("missing credits/source/cover")
    # The review marker controls the queue; it is not article content.
    return [n for n in nodes if C.plain_node(n)!=MARK]

def main():
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publication disabled")
    live={p["id"]:p for p in C.pages("blog/v3/posts/query","posts",("RICH_CONTENT",))}
    published=0
    for d in C.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)):
        if published>=10:break
        pid=d["id"]
        try:
            nodes=reviewed_nodes(d,live)
            if nodes is None:continue
            payload={"id":pid,"memberId":d["memberId"],"richContent":{**d["richContent"],"nodes":nodes},"media":d["media"]}
            C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            p=C.verify_body(pid,nodes)
            if C.cover_id(p)!=C.cover_id(d):raise RuntimeError("cover mismatch")
            if any(p.get(k)!=d.get(k) for k in ("title","memberId","categoryIds")):
                raise RuntimeError("publication metadata mismatch")
            published+=1;print("EDITORIAL READY VERIFIED",pid,p.get("slug"),flush=True)
        except Exception as e:
            print("EDITORIAL READY DEFERRED",pid,str(e)[:160],flush=True)
            if isinstance(e,RuntimeError):raise
            if "Auditoria de capas" in str(e):break
    print("EDITORIAL READY SUMMARY",published,flush=True)
if __name__=="__main__":main()
