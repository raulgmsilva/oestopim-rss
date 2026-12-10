"""Refresh public metadata from the verified official YouTube channel.
Never replace curated aliases or discard historical entries on a feed failure.
"""
import json, re, sys, pathlib
import requests, feedparser

CHANNEL="UCNd8D7uhLcr9nKzujZHg8Ow"
PATH=pathlib.Path(__file__).with_name("video_catalog.json")
def main():
    data=json.loads(PATH.read_text(encoding="utf-8"))
    if data["channelId"]!=CHANNEL:raise ValueError("Canal divergente")
    r=requests.get("https://www.youtube.com/feeds/videos.xml",params={"channel_id":CHANNEL},timeout=30,headers={"User-Agent":"O Estopim editorial reader/1.0"})
    r.raise_for_status()
    f=feedparser.parse(r.content)
    rows={x["id"]:x for x in data["videos"]}
    if not f.entries:raise ValueError("Feed público sem vídeos; catálogo anterior preservado")
    verified=0
    for e in f.entries:
        vid=e.get("yt_videoid","")
        if e.get("yt_channelid")!=CHANNEL or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):continue
        title=e.get("title","").strip()
        if not title:continue
        old=rows.get(vid,{})
        rows[vid]={**old,"id":vid,"title":title,"aliases":old.get("aliases",[])}
        verified+=1
    if not verified:raise ValueError("Nenhum vídeo confirmado do canal")
    data["videos"]=list(rows.values())
    PATH.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"VIDEOS_CATALOGO | feed={verified} total={len(rows)}")
if __name__=="__main__":main()
