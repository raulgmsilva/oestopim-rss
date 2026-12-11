"""Serialize credit metadata for the reader's existing credit table.

The reader consumes labeled PARAGRAPH metadata after the credits delimiter.
A Ricos TABLE in that position is rendered as article copy, so it must be
converted before publication. Editorial tables before the delimiter stay intact.
"""
from copy import deepcopy
import re,unicodedata

HEADING="CRÉDITOS E FONTES ORIGINAIS"

def plain(node):
    return node.get("textData",{}).get("text") or "".join(plain(c) for c in node.get("nodes",[]))

def is_heading(node):
    value=unicodedata.normalize("NFKD",plain(node)).encode("ascii","ignore").decode().strip().lower().rstrip(":").strip()
    return node.get("type") in ("PARAGRAPH","HEADING") and value in ("creditos e fontes originais","creditos e fontes","fontes e creditos")

def paragraph(runs):
    return {"type":"PARAGRAPH","nodes":runs,"paragraphData":{}}

def text(value):
    return {"type":"TEXT","textData":{"text":value,"decorations":[]}}

def cell_runs(cell):
    runs=[]
    for block in cell.get("nodes",[]):
        if block.get("type") not in ("PARAGRAPH","HEADING"):
            raise ValueError("credit cell contains non-text media")
        children=block.get("nodes",[])
        if any(c.get("type")!="TEXT" for c in children):
            raise ValueError("credit cell contains unsupported content")
        if runs and plain(block).strip():runs.append(text("; "))
        runs.extend(deepcopy(children))
    return runs

def normalize(nodes):
    output=[];in_credits=False
    for node in nodes:
        if is_heading(node):
            output.append(paragraph([text(HEADING)]));in_credits=True;continue
        if in_credits and node.get("type")=="TABLE":
            for row in node.get("nodes",[]):
                cells=row.get("nodes",[])
                if row.get("type")!="TABLE_ROW" or not cells or any(c.get("type")!="TABLE_CELL" for c in cells):
                    raise ValueError("unsupported credit table row")
                if len(cells)==1:
                    runs=cell_runs(cells[0])
                    if not re.match(r"^[^:\n]{2,65}:\s*\S",plain(paragraph(runs))):
                        raise ValueError("credit row has no labeled value")
                else:
                    label=plain(cells[0]).strip().rstrip(":").strip()
                    if not label or len(label)>65 or "\n" in label:
                        raise ValueError("credit label not recognized")
                    runs=[text(label+": ")]
                    for cell in cells[1:]:
                        if len(runs)>1:runs.append(text("; "))
                        runs.extend(cell_runs(cell))
                output.append(paragraph(runs))
            continue
        output.append(deepcopy(node))
    return output
