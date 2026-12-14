"""Meal openings and read-only analysis. No intrameal price instructions."""
import fcntl
import json
import os
import sys
from datetime import datetime

if __package__:
    from . import longxia_advisor as ai, opening_ai
else:
    import longxia_advisor as ai, opening_ai

OUT = ai.ROOT / "outputs/bid_ai"
OPENINGS = {588:"lunch",978:"dinner"}
REVIEWS = {795:"lunch",1215:"dinner"}
CHECKS = [*range(645,750,15),*range(1035,1200,15)]
LEARNING = {805:'lunch',1225:'dinner'}
SLOTS = [*CHECKS,*REVIEWS,*LEARNING]


def shops():
    mt = ai.meal.load(ai.FLEET/"fleet-public-status.json")
    el = ai.meal.load(ai.BASE/"xiong-eleme-fleet/eleme-fleet-status.json")
    allow = ai.meal.load(ai.BASE/"xiong-eleme-fleet/mode.json")
    result = {}
    for tag,doc,field in [('mt',mt,'id'),('el',el,'shopId')]:
        for store in doc.get("stores",[]):
            if tag=="el" and str(store[field])=="1341993161" and (store.get("paused") or
                    (ai.meal.load(ai.BASE/"xiong-eleme-fleet/state-1341993161.json").get("lastSnapshot") or {}).get("status")=="paused"):
                continue
            if tag=="mt" and (store.get("paused") or store.get("status")=="inspection_paused"):
                continue
            ident = str(store[field])
            if not ident.isalnum() or (tag=="el" and ident not in allow.get("shops",[])):
                continue
            key = tag+":"+ident
            if key in result:
                raise ValueError("duplicate shop")
            result[key] = store
    return result


def main():
    now = datetime.now()
    live = sys.argv[1:]==["--scheduled"]
    opening = next((m for t,m in OPENINGS.items() if 0<=now.hour*60+now.minute-t<5),None) if live else None
    if sys.argv[1:] in (["--opening-lunch"],["--opening-dinner"]):
        opening = sys.argv[1].split("-")[-1]
    slot = next((t for t in SLOTS if 0<=now.hour*60+now.minute-t<5),None)
    if live and not opening and slot is None:
        return
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/("lock" if live else "test-lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_NB|fcntl.LOCK_EX)
        ai.usage_sink = []
        if live and slot in LEARNING:
            if __package__:
                from . import bid_learning
            else:
                import bid_learning
            doc=bid_learning.archive(OUT.parent/'bid_learning',now.date(),LEARNING[slot],live=True)
            print('learning',doc['day'],doc['meal'],len(doc['rows']))
            return
        if opening:
            path = OUT/(("opening-" if live else "preview-opening-")+opening+".json")
            if live and ai.meal.load(path).get("day")==now.date().isoformat():
                return
            inputs = opening_ai.prepare(now,opening,shops())
            doc = opening_ai.plan(now,opening,inputs,live)
            doc["usage"] = ai.usage_sink
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(doc))
            temp.replace(path)
            if live:
                (OUT/(doc["day"]+"-"+opening+".json")).write_text(json.dumps(dict(doc,inputs=inputs)))
            print(opening,doc["provider"],len(doc["rows"]),doc["errors"])
            return
        if __package__:
            from . import bid_review
        else:
            import bid_review
        meal = "lunch" if now.hour<15 else "dinner"
        return bid_review.run(OUT,now,meal,shops(),live,live and slot in CHECKS)


if __name__=="__main__":
    sys.exit(main())
