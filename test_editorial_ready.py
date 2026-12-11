"""Publishing regressions: reviewed table credits, pending edits and gate safety."""
import os
os.environ.setdefault("WIX_API_KEY","offline-test")
import unittest
from contextlib import redirect_stdout
from io import StringIO
from copy import deepcopy
from unittest.mock import patch
import editorial_ready as R

def paragraph(text,url=None):
    return R.C.para(text,url)

def draft(table=False):
    credits=[paragraph("Imagem de capa: Licensed documentary photograph"),
             paragraph("Fonte e matéria original: PublishNews","https://www.publishnews.com.br/materias/2026/12/10/example/")]
    if table:
        credits=[{"type":"TABLE","nodes":[{"type":"TABLE_ROW","nodes":[{"type":"TABLE_CELL","nodes":[n]}]} for n in credits]}]
    return {"id":"new","memberId":"author","title":"Original reporting","categoryIds":["culture"],
            "richContent":{"nodes":[paragraph("Original independently checked news."),paragraph(R.C.CREDITS_HEADING),*credits,paragraph(R.MARK)]},
            "media":{"wixMedia":{"image":{"id":"unique.jpg"}}}}

class EditorialReadyTests(unittest.TestCase):
    def test_credit_tables_are_accepted_and_marker_is_not_published(self):
        d=draft(table=True);before=deepcopy(d)
        nodes=R.reviewed_nodes(d,set())
        self.assertEqual(d,before)
        self.assertNotIn(R.MARK,[R.C.plain_node(n) for n in nodes])
        self.assertFalse(any(n.get("type")=="TABLE" for n in nodes))
        self.assertTrue(any(R.C.plain_node(n).startswith("Imagem de capa: ") for n in nodes))
        self.assertTrue(R.C.original_source(nodes).startswith("https://www.publishnews.com.br/"))

    def test_live_pending_edits_are_never_published(self):
        self.assertIsNone(R.reviewed_nodes(draft(),{"new"}))

    def test_shared_gateway_normalizes_the_callers_verification_list(self):
        d=draft(table=True)
        nodes=d["richContent"]["nodes"]
        with patch.object(R.C.w,"request") as request:
            request.return_value.ok=True
            request.return_value.json.return_value={}
            R.C.api("PATCH","blog/v3/draft-posts/new",{"draftPost":d,"action":"UPDATE"})
        self.assertFalse(any(n.get("type")=="TABLE" for n in nodes))
        self.assertTrue(R.C.original_source(nodes).startswith("https://www.publishnews.com.br/"))

    def test_unreviewed_and_alepe_drafts_are_not_published(self):
        d=draft();d["richContent"]["nodes"].pop()
        self.assertIsNone(R.reviewed_nodes(d,set()))
        d=draft();d["seoSlug"]="alepe-api-projetos-2026-123"
        self.assertIsNone(R.reviewed_nodes(d,set()))

    def test_missing_cover_or_source_stays_pending(self):
        d=draft();d.pop("media")
        with self.assertRaises(ValueError):R.reviewed_nodes(d,set())
        d=draft();d["richContent"]["nodes"][3]=paragraph("Missing source")
        with self.assertRaises(ValueError):R.reviewed_nodes(d,set())

    def test_publishnews_slot_respects_existing_scheduled_posts(self):
        now=R.instant("2026-12-11T17:10:00Z")
        self.assertEqual(R.next_publishnews_slot(now,["2026-12-11T18:00:00Z","2026-12-11T18:30:00Z"]),"2026-12-11T19:00:00Z")

    def test_publishnews_slot_rolls_to_next_editorial_day(self):
        self.assertEqual(R.next_publishnews_slot(R.instant("2026-12-12T00:50:00Z"),[]),"2026-12-12T10:00:00Z")

    def test_publication_uses_common_gate_and_verifies_cleaned_body(self):
        d=draft(table=True)
        def pages(path,key,*args):return [] if key=="posts" else [d]
        def verify(pid,nodes):
            self.assertNotIn(R.MARK,[R.C.plain_node(n) for n in nodes])
            return d
        with patch.object(R.C,"pages",side_effect=pages),patch.object(R.C,"api") as api,patch.object(R.C,"verify_body",side_effect=verify),patch.dict(os.environ,{"ENABLE_PUBLISH":"true"}):
            with redirect_stdout(StringIO()):R.main()
        api.assert_called_once()
        self.assertEqual(api.call_args.args[0],"PATCH")
        self.assertEqual(api.call_args.args[2]["action"],"UPDATE_PUBLISH")

if __name__=="__main__":unittest.main()
