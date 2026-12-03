"""Latest public view for the exhibit's wall. Never dispatch control or guide commands."""
import math
import re
import threading
from uuid import uuid4


def integers(xs, limit):
    return isinstance(xs, list) and len(xs) <= limit and all(type(x) is int and 0 <= x < 1_000_000 for x in xs)


def numbers(xs, size):
    return isinstance(xs, list) and len(xs) == size and all(type(x) in (int, float) and abs(x) < 1e9 and math.isfinite(x) for x in xs)


def valid_scene(s):
    if not isinstance(s, dict) or set(s) != {"graph","lang","pose","region","path","basis","map","help","finder"}:
        return False
    if not (isinstance(s["graph"],str) and re.fullmatch("[a-f0-9]{64}",s["graph"]) and s["lang"] in ("zh","en")
            and numbers(s["pose"],3) and .65 <= s["pose"][2] <= 2.26 and abs(s["pose"][1]) <= 1.46
            and type(s["help"]) is bool and integers(s["path"],48)):
        return False
    region,m,f = s["region"],s["map"],s["finder"]
    if region is None: return not s["path"] and s["basis"] is None and m is None and f is None
    return (region in ("left","right","central","vnc","projection") and numbers(s["basis"],4)
            and isinstance(m,dict) and set(m)=={"pose","page","edge"} and numbers(m["pose"],5)
            and .64<=m["pose"][0]<=6.01 and integers([m["page"]],1) and integers(m["edge"],2) and len(m["edge"])!=1
            and (f is None or (isinstance(f,dict) and set(f)=={"kind","query","page"} and f["kind"] in ("edges","nodes")
                                and isinstance(f["query"],str) and len(f["query"])<=256 and integers([f["page"]],1))))


def valid_chat(c):
    row_id=r"(?:chat-)?[0-9a-f]{32}"
    if (not isinstance(c,dict) or set(c)!={"rows","scroll","anchor","bottom"} or type(c["bottom"]) is not bool
            or (c["anchor"] is not None and not (isinstance(c["anchor"],str) and re.fullmatch(row_id,c["anchor"])))
            or not numbers([c["scroll"]],1) or not 0<=c["scroll"]<=1):
        return False
    return (isinstance(c["rows"],list) and len(c["rows"])<=8 and all(
        isinstance(r,list) and len(r)==5 and isinstance(r[0],str) and re.fullmatch(row_id,r[0])
        and isinstance(r[1],str) and len(r[1])<=8192 and isinstance(r[2],str) and len(r[2])<=8192
        and r[3] in ("zh","en") and type(r[4]) is bool for r in c["rows"]))


class WallView:
    def __init__(self):
        self.cv=threading.Condition()
        self.writer=None
        self.rev=0
        self.latest={}

    def write(self, body):
        with self.cv:
            if body=={"open":True}:
                self.writer=uuid4().hex
                return 200,{"writer":self.writer,"scene":self.latest.get("scene",(0,None))[1]}
            if not self.writer or body.get("writer")!=self.writer: return 409,{}
            parts={k:v for k,v in body.items() if k!="writer"}
            if not parts or any(k not in ("scene","chat") or not (valid_scene(v) if k=="scene" else valid_chat(v)) for k,v in parts.items()):
                raise ValueError("invalid projection")
            self.rev+=1
            for k,v in parts.items(): self.latest[k]=(self.rev,v)
            self.cv.notify_all()
            return 200,{"rev":self.rev}

    def read(self, since):
        with self.cv:
            if since==self.rev:self.cv.wait_for(lambda:self.rev!=since,8)
            if since>self.rev:since=-1
            return {"rev":self.rev,**{k:v for k,(r,v) in self.latest.items() if r>since}}


def publish(server,body): return server.wall.write(body)


def view(handler,query):
    try: since=int(query.get("since",["-1"])[0])
    except ValueError:return handler.reply(400,{"error":"无效视图版本"})
    return handler.reply(200,handler.server.wall.read(since))
