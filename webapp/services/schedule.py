"""Work breakdown structure arithmetic: dates, critical path and earned value.

Durations are calendar days. A dependency means "cannot start until the other has finished".
Items whose code has sub-codes (1 -> 1.1) are summaries of those sub-items.
"""
from datetime import date, timedelta


class ScheduleError(ValueError):
    pass


def code_key(code):
    return [int(p) if p.isdigit() else 0 for p in code.split(".")]


def calculate(items, start, today):
    """items: dicts with code, duration, after (list of codes), earliest (date|None), progress,
    budget, actual, baseline_start, baseline_finish. Returns (rows sorted by code, totals)."""
    rows = {i["code"]: dict(i) for i in items}
    children = {c: [o for o in rows if o.startswith(c + ".")] for c in rows}
    leaves = [c for c in rows if not children[c]]

    def expand(code):
        if code not in rows:
            raise ScheduleError(f"There is no work item {code}.")
        return [code] if not children[code] else [o for o in children[code] if not children[o]]

    preds = {c: set() for c in leaves}
    for code, row in rows.items():
        for other in row["after"]:
            for target in expand(code):
                preds[target].update(p for p in expand(other) if p != target)
            if other == code or other.startswith(code + ".") or code.startswith(other + "."):
                raise ScheduleError(f"{code} cannot depend on itself or its own group.")

    order, waiting = [], {c: set(p) for c, p in preds.items()}
    while waiting:
        ready = sorted((c for c, p in waiting.items() if not p), key=code_key)
        if not ready:
            raise ScheduleError("These dependencies go in a circle: " + ", ".join(sorted(waiting, key=code_key)) + ".")
        for c in ready:
            order.append(c)
            del waiting[c]
        for p in waiting.values():
            p.difference_update(ready)

    for c in order:
        row = rows[c]
        floor = max((row["earliest"] - start).days, 0) if row["earliest"] else 0
        row["es"] = max([floor] + [rows[p]["ef"] for p in preds[c]])
        row["ef"] = row["es"] + row["duration"]
    end = max((rows[c]["ef"] for c in leaves), default=0)
    for c in reversed(order):
        row = rows[c]
        row["lf"] = min([rows[s]["ls"] for s in leaves if c in preds[s]], default=end)
        row["ls"] = row["lf"] - row["duration"]
        row["float"] = row["ls"] - row["es"]
        row["critical"] = row["float"] == 0

    def finish(es, ef):
        return start + timedelta(days=max(ef - 1, es))

    totals = {"budget": 0.0, "planned": 0.0, "earned": 0.0, "actual": 0.0}
    for c in leaves:
        row = rows[c]
        row["start"], row["finish"] = start + timedelta(days=row["es"]), finish(row["es"], row["ef"])
        first = row["baseline_start"] or row["start"]
        last = row["baseline_finish"] or row["finish"]
        share = 0.0 if today < first else 1.0 if today >= last else ((today - first).days + 1) / ((last - first).days + 1)
        totals["budget"] += row["budget"]
        totals["planned"] += row["budget"] * share
        totals["earned"] += row["budget"] * row["progress"] / 100
        totals["actual"] += row["actual"]
        row["summary"] = False
    for c in sorted(rows, key=lambda x: -x.count(".")):
        row, kids = rows[c], [rows[o] for o in children[c] if not children[o]]
        if not kids:
            continue
        weight = sum(k["duration"] or 1 for k in kids)
        row.update(summary=True, start=min(k["start"] for k in kids), finish=max(k["finish"] for k in kids),
                   es=min(k["es"] for k in kids), ef=max(k["ef"] for k in kids),
                   progress=round(sum(k["progress"] * (k["duration"] or 1) for k in kids) / weight),
                   budget=sum(k["budget"] for k in kids), actual=sum(k["actual"] for k in kids),
                   critical=any(k["critical"] for k in kids), float=min(k["float"] for k in kids))
        row["duration"] = row["ef"] - row["es"]
    for row in rows.values():
        row["slip"] = (row["finish"] - row["baseline_finish"]).days if row["baseline_finish"] else None
        row["late"] = row["finish"] < today and row["progress"] < 100
        row["offset"] = 100 * row["es"] / end if end else 0
        row["width"] = max(100 * (row["ef"] - row["es"]) / end, 0.8) if end else 0
    totals["days"] = end
    totals["finish"] = finish(0, end) if leaves else None
    totals["cpi"] = totals["earned"] / totals["actual"] if totals["actual"] else None
    totals["spi"] = totals["earned"] / totals["planned"] if totals["planned"] else None
    return [rows[c] for c in sorted(rows, key=code_key)], totals
