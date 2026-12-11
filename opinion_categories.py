"""Maintain Opinion category membership without removing existing categories."""
import re
import logging
import unicodedata

def normalized(value):
    return "".join(c for c in unicodedata.normalize("NFD", str(value or "")) if not unicodedata.combining(c)).lower().strip()

GENRES = {"editorial", "resenhas de livros", "analises de tecnologia", "diarios de leitura"}
TITLE = re.compile(r"^(?:analises?(?: politica| economica| juridica| literaria| esportiva| tecnologica| legislativa| critica| de conjuntura)?|artigo de opiniao|opiniao|editorial|ensaio|coluna|resenha|diario de leitura)(?:\s*[:|—–]|\s+#\d+)")
SLUG = re.compile(r"^(?:analise|opiniao|editorial|ensaio|coluna|resenha)-")
EXCERPT = re.compile(r"^(?:analises?(?: politica| economica| juridica| literaria| esportiva| tecnologica| legislativa)?|artigo de opiniao|opiniao|editorial|ensaio|coluna|resenha)\s*[:|—–]")
def is_analysis(post, opinion_ids, genre_ids):
    existing = set(post.get("categoryIds", []))
    if existing.intersection(opinion_ids | genre_ids):
        return True
    title = normalized(post.get("title"))
    slug = normalized(post.get("slug") or post.get("seoSlug"))
    excerpt = normalized(post.get("excerpt"))
    return bool(TITLE.search(title) or SLUG.search(slug) or EXCERPT.search(excerpt))

def scan(api):
    posts = {}
    offset = 0
    while True:
        response = api("POST", "blog/v3/posts/query", {"query": {"paging": {"limit": 100, "offset": offset}, "sort": [{"fieldName": "firstPublishedDate", "order": "ASC"}]}})
        rows = response.get("posts", [])
        for p in rows:
            posts[p["id"]] = p
        offset += len(rows)
        if len(rows) < 100:
            return posts

def run():
    from sync import api
    categories = api("GET", "blog/v3/categories?paging.limit=100")["categories"]
    opinion_ids = {c["id"] for c in categories if normalized(c.get("label")) == "opiniao"}
    genre_ids = {c["id"] for c in categories if normalized(c.get("label")) in GENRES}
    if not opinion_ids:
        raise RuntimeError("Categoria Opinião não encontrada")
    posts = scan(api)
    targets = []
    skipped = 0
    for p in posts.values():
        existing = p.get("categoryIds", [])
        if not is_analysis(p, opinion_ids, genre_ids) or opinion_ids.issubset(existing):
            continue
        merged = list(dict.fromkeys(existing + sorted(opinion_ids)))
        if p.get("hasUnpublishedChanges") is not False or len(merged) > 10:
            skipped += 1
            logging.warning("Não alterado: rascunho pendente ou limite de categorias | %s", p["id"])
            continue
        targets.append({"draftPost": {"id": p["id"], "categoryIds": merged}})
    failed = 0
    for offset in range(0, len(targets), 20):
        result = api("PATCH", "blog/v3/draft-posts/update", {"draftPosts": targets[offset:offset+20], "action": "UPDATE_PUBLISH"})
        meta = result["bulkActionMetadata"]
        failed += int(meta.get("totalFailures", 0)) + int(meta.get("undetailedFailures", 0))
    after = scan(api) if targets else posts
    verified = sum(1 for t in targets if set(t["draftPost"]["categoryIds"]).issubset(after.get(t["draftPost"]["id"], {}).get("categoryIds", [])))
    total = sum(1 for p in after.values() if opinion_ids.issubset(p.get("categoryIds", [])))
    logging.info("OPINIÃO | acervo=%d | total=%d | incluídas=%d | verificadas=%d | pendentes=%d | falhas=%d", len(after), total, len(targets), verified, skipped, failed)
    if failed or verified != len(targets):
        raise RuntimeError("Verificação de categoria incompleta")

if __name__ == "__main__":
    run()
