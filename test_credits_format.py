"""Preserve reporting and source links while feeding the existing reader table."""
import unittest
from copy import deepcopy
from credits_format import normalize,paragraph,text,plain,HEADING

def linked(value,url):
    return {"type":"TEXT","textData":{"text":value,"decorations":[{"type":"LINK","linkData":{"link":{"url":url,"target":"BLANK"}}}]}}

def table():
    return {"type":"TABLE","nodes":[{"type":"TABLE_ROW","nodes":[
        {"type":"TABLE_CELL","nodes":[paragraph([text("Fonte primária 1: ")])]},
        {"type":"TABLE_CELL","nodes":[paragraph([linked("Documento oficial","https://example.org/source.pdf")])]}
    ]}]}

class CreditsFormatTests(unittest.TestCase):
    def test_credit_table_becomes_labeled_metadata_with_original_link(self):
        nodes=[paragraph([text("Reportagem preservada.")]),paragraph([text(HEADING)]),table()]
        before=deepcopy(nodes);result=normalize(nodes)
        self.assertEqual(nodes,before)
        self.assertEqual(result[0],before[0])
        self.assertEqual(plain(result[-1]),"Fonte primária 1: Documento oficial")
        self.assertEqual(result[-1]["nodes"][-1]["textData"]["decorations"][0]["linkData"]["link"]["url"],"https://example.org/source.pdf")

    def test_real_editorial_table_is_preserved(self):
        node=table()
        self.assertEqual(normalize([node]),[node])

    def test_normalization_is_idempotent(self):
        nodes=[paragraph([text(HEADING)]),table()]
        self.assertEqual(normalize(normalize(nodes)),normalize(nodes))

    def test_credit_media_is_not_silently_discarded(self):
        node=table();node["nodes"][0]["nodes"][1]["nodes"]=[{"type":"IMAGE","imageData":{"image":{"src":{"id":"photo.jpg"}}}}]
        with self.assertRaisesRegex(ValueError,"non-text media"):
            normalize([paragraph([text(HEADING)]),node])

if __name__=="__main__":unittest.main()
