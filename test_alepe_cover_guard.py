"""Offline regression tests for the ALEPE cover publishing gate."""
import unittest
from unittest.mock import patch
from cover_guard import Guard, CoverPending, similar

class FakeCore:
    def __init__(self,status="READY"):
        self.status=status
    def pages(self,path,key):
        if key=="posts":
            return [{"id":"other","slug":"ordinary-news","media":{"wixMedia":{"image":{"id":"used.jpg"}}}},
                    {"id":"bill","slug":"alepe-api-projetos-2026-1-2","media":{"wixMedia":{"image":{"id":"old.jpg"}}}}]
        return []
    def api(self,method,path):
        return {"file":{"operationStatus":self.status,"mediaType":"IMAGE","hash":"abc"}}

def payload(mid, pid="bill"):
    return {"id":pid,"media":{"wixMedia":{"image":{"id":mid}}}}

def fp(digest,bits):
    return {"sha":digest,"dhash":f"{bits:016x}"}

class CoverTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore()
        self.index={"used.jpg":fp("a",0),"old.jpg":fp("b",2**63-1),
                    "similar.jpg":fp("c",63),"new.jpg":fp("d",0x5555555555555555)}
        with patch("cover_guard.load",return_value=self.index.copy()):
            self.guard=Guard(self.core)
    def test_existing_media_rejected(self):
        with self.assertRaises(CoverPending):self.guard.check(payload("used.jpg"))
    def test_near_duplicate_rejected_by_id_only_alepe_update(self):
        self.assertFalse(similar(self.index["used.jpg"],self.index["similar.jpg"]))
        with self.assertRaises(CoverPending):self.guard.check(payload("similar.jpg"))
    def test_unavailable_media_rejected(self):
        self.core.status="FAILED"
        with self.assertRaises(CoverPending):self.guard.check(payload("new.jpg"))
    def test_candidate_check_does_not_reserve(self):
        self.guard.check(payload("new.jpg"),reserve=False)
        self.assertNotIn("new.jpg",self.guard.owners)
        self.guard.check(payload("new.jpg"))
        self.assertEqual(self.guard.owners["new.jpg"],{"bill"})
    def test_equal_fingerprint_rejected(self):
        self.guard.index["copy.jpg"]=fp("a",0xffff)
        with self.assertRaises(CoverPending):self.guard.check(payload("copy.jpg"))

if __name__=="__main__":unittest.main()
