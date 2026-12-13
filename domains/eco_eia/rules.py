"""Bind estimates only within the design, outlet and passage that support them."""
from collections import defaultdict

from ecoaudit.core.declarative_dsl import compile_rule

SINGLE = {"单箱或单级", "单次更换量", "下限", "产废周期"}


def add_constraints(ledger, rows, domain, key_for):
    """Bind formulas to an explicit row, source passage or single outlet in one document."""
    def relate(key, args, subject=""):
        if len(set(args)) != len(args):
            return
        rule = dict(domain.rules[key])
        if subject:
            rule["label"] = subject + " " + rule["label"]
        compile_rule(ledger, rule, dict(zip(rule["bindings"], args, strict=True)), cid=key+"_"+key_for(args))
    groups = defaultdict(lambda: defaultdict(set))
    for r in rows:
        addr = r["address"]
        if not r["outlet_or_facility"] or r["scope"] in SINGLE or r["derived"] or addr["shared"]:
            continue
        if r["nature"] not in ("环评设计", "采购要求", "许可记载"):
            continue
        basis = addr["period"]
        if any(len(items) > 1 for items in basis):
            continue
        groups[(r["document"], r["outlet_or_facility"], addr["nature"], basis)][r["field"]].add(r["var"])
    for (_, unit, _, _), fields in groups.items():
        names = ("fill_kg", "times_per_year", "ratio", "removed_kg_y")
        if all(len(fields[k]) == 1 for k in names):
            keys = [next(iter(fields[k])) for k in names]
            relate("capacity", keys, unit)

    # A common paragraph supplies local binding. Do not borrow another outlet's count.
    for box in rows:
        if box["field"] != "boxes":
            continue
        def twins(scope):
            return {r["var"] for r in rows if r["document"] == box["document"] and
                    r["field"] == "fill_kg" and r["scope"] == scope and r["nature"] == box["nature"]
                    and r["outlet_or_facility"] == box["outlet_or_facility"]
                    and r["address"]["period"] == box["address"]["period"]
                    and set(r["ids"]).intersection(box["ids"])}
        single, total = twins("单箱或单级"), twins("合计")
        if len(single) == len(total) == 1:
            relate("boxes", [box["var"], *single, *total])
