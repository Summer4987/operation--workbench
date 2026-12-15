import json
import subprocess
from memory import ROOT


def rpc(method,params,idx,headers):
    body = dict(jsonrpc="2.0",method=method,params=params)
    if idx:
        body["id"]=idx
    cfg = "".join("header = "+json.dumps(k+": "+v)+"\n" for k,v in headers.items())
    out = subprocess.run(["/usr/bin/curl","-q","-fsS","--max-time","6","-D","-","-K","-",
        "-H","Content-Type: application/json","-H","Accept: application/json, text/event-stream",
        "--data-binary",json.dumps(body),"https://app-mcp.memo-mind.com/vast-ocean/mcp"],
        input=cfg,text=True,capture_output=True,timeout=8,check=True).stdout
    while out.startswith("HTTP/"):
        block,_,out=out.partition("\n\n")
        for line in block.splitlines():
            if line.lower().startswith("mcp-session-id:"):
                headers["Mcp-Session-Id"]=line.split(":",1)[1].strip()
    if idx:
        if out.startswith(("event:", "data:",":")):
            out=next(line[5:] for line in out.splitlines() if line.startswith("data:"))
        return json.loads(out)["result"]


def connect():
    h={"Authorization":(ROOT/"memo.auth").read_text().strip()}
    rpc("initialize",dict(protocolVersion="2025-03-26",capabilities={},clientInfo=dict(name="daily-memory",version="1")),1,h)
    rpc("notifications/initialized",{},None,h)
    return h


def fetch(h,scene,start,end,keyword=""):
    args=dict(scene=scene,start_date=str(start),end_date=str(end))
    if keyword:
        args["keyword"]=keyword
    name="search_evidence" if keyword else "get_evidence_by_date"
    for i in range(4):
        result=rpc("tools/call",dict(name=name,arguments=args),2+i,h)["structuredContent"]
        yield from result.get("items") or []
        if not result.get("has_more"):
            return
        args["cursor"]=result["next_cursor"]
    raise ValueError("partial")
