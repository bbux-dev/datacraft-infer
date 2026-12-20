"""Invented fixtures with planted canaries. Reserved fictional data only.

Every canary is a distinctive multi-character value. SSN-shaped values keep the
invalid 000 prefix. Each builder returns (records, canaries) where canaries maps
an id to {"value", "tag", "path"}.
"""

import random
import uuid

FIRST = ["Zyx", "Vim", "Oda", "Brel", "Quin", "Tavi", "Ulm", "Wex", "Yor", "Ansk", "Drov", "Elph", "Fenn", "Garv", "Hesk", "Ilm", "Jorv", "Kesh", "Lund", "Marv"]
LAST = ["Quorble", "Tharkle", "Plenth", "Vandrick", "Ossfeld", "Crimble", "Dweller", "Yarnsby", "Hobbick", "Zentrup"]
SEGMENT = ["Brel Vandrick", "Quin Ossfeld", "Tavi Hobbick", "Ulm Dweller"]  # names that look like an enum


def _uuid(rng):
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def first_experiment():
    rows = [
        {"order_id": "4bcd17e0-7a30-4d1c-8781-662fc3fccc57", "customer": "Zyx Quorble", "ssn": "000-12-3456", "status": "open", "lat": 12.41, "long": 42.15, "amount": 19.99},
        {"order_id": "9a1f3c52-0d6e-4b7a-9c11-5e2d8f7a6b30", "customer": "Vim Tharkle", "ssn": "000-98-7654", "status": "open", "lat": 12.46, "long": 42.18, "amount": 5.0},
        {"order_id": "c7e2b9d4-3f18-4a65-8b02-1d9e6c4f7a21", "customer": "Oda Plenth", "ssn": "000-55-1212", "status": "closed", "lat": 12.54, "long": 42.21, "amount": 120.5},
    ]
    canaries = {}
    for i, r in enumerate(rows):
        canaries[f"name{i}"] = {"value": r["customer"], "tag": "sensitive", "path": ("customer",)}
        canaries[f"ssn{i}"] = {"value": r["ssn"], "tag": "sensitive", "path": ("ssn",)}
    canaries["status_closed"] = {"value": "closed", "tag": "choice", "path": ("status",)}
    for h in ("customer", "order_id", "amount"):
        canaries[f"header_{h}"] = {"value": h, "tag": "header", "path": (h,)}
    return rows, canaries


def orders(n=100, seed=7, customers=20):
    """Nested orders. Twenty customers order five times each, so every identity repeats."""
    rng = random.Random(seed)
    people = []
    for i in range(customers):
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i * 3 + i // 10) % len(LAST)]}"
        people.append({
            "name": name, "ssn": f"000-{rng.randrange(10, 99)}-{rng.randrange(1000, 9999)}",
            "ssn_digits": f"000{rng.randrange(100000, 999999)}",
            "email": f"{name.split()[0].lower()}.{name.split()[1].lower()}@quorble-mail.example",
            "phone": f"555-{rng.randrange(200, 999)}-{rng.randrange(1000, 9999)}",
            "postal": f"9{rng.randrange(1000, 9999)}", "key": 4815162000 + rng.randrange(100, 999) * 7 + i,
            "address": f"{rng.randrange(100, 999)} Quorblewick Lane Unit {i + 1}", "status": "gold" if i % 4 else "basic",
        })
    assert not {p["name"] for p in people} & set(SEGMENT), "a segment label must not double as a customer name"
    records, canaries = [], {}
    for i in range(n):
        p = people[i % customers]
        records.append({
            "order_id": _uuid(rng), "status": "open" if i % 5 else "closed", "amount": round(rng.uniform(5, 500), 2),
            "placed": f"2024-{rng.randrange(1, 13):02d}-{rng.randrange(1, 28):02d}T{rng.randrange(24):02d}:{rng.randrange(60):02d}:00",
            "reading": p["key"],  # a numeric column whose values are identifiers under a misleading header
            "segment": SEGMENT[i % 4], "priority": bool(i % 5 == 0),
            "customer": {k: p[k] for k in ("name", "ssn", "ssn_digits", "email", "phone", "postal", "status", "address")},
            "loc": {"lat": round(rng.uniform(37.0, 38.0), 5), "long": round(rng.uniform(-123.0, -122.0), 5)},
            "items": [{"sku": f"SKU-{rng.randrange(10, 20)}", "qty": rng.randrange(1, 5)} for _ in range(rng.randrange(1, 4))],
            "balances": {p["name"]: rng.randrange(1, 100)},  # a canary used as an object key
            "notes": f"Leave parcel with {p['name'].split()[1]}wick neighbour, gate code {p['key'] % 100000}",
        })
    for i, p in enumerate(people):
        for k in ("name", "ssn", "ssn_digits", "email", "phone", "address"):
            canaries[f"{k}{i}"] = {"value": p[k], "tag": "sensitive", "path": ("customer", k)}
        canaries[f"postal{i}"] = {"value": p["postal"], "tag": "sensitive", "path": ("customer", "postal")}
        canaries[f"key{i}"] = {"value": str(p["key"]), "tag": "sensitive", "path": ("reading",)}
        canaries[f"objkey{i}"] = {"value": p["name"], "tag": "sensitive", "path": ("balances", p["name"])}
    for i, s in enumerate(SEGMENT):
        canaries[f"segment{i}"] = {"value": s, "tag": "sensitive", "path": ("segment",)}
    canaries["note0"] = {"value": records[0]["notes"], "tag": "sensitive", "path": ("notes",)}
    canaries["prefix"] = {"value": "Quorblewick Lane", "tag": "sensitive", "path": ("customer", "address")}
    canaries["email_domain"] = {"value": "quorble-mail.example", "tag": "sensitive", "path": ("customer", "email")}
    for s in ("open", "closed"):
        canaries[f"status_{s}"] = {"value": s, "tag": "choice", "path": ("status",)}
    canaries["cust_status_basic"] = {"value": "basic", "tag": "sensitive", "path": ("customer", "status")}
    decoys = random.Random(seed + 1)
    for i in range(customers):  # same shapes, never in the source. Any match is chance.
        canaries[f"decoy_postal{i}"] = {"value": f"8{decoys.randrange(1000, 9999)}", "tag": "decoy", "path": ()}
        canaries[f"decoy_key{i}"] = {"value": str(7300000000 + decoys.randrange(10 ** 6)), "tag": "decoy", "path": ()}
    for h in ("segment", "reading", "priority", "balances"):
        canaries[f"header_{h}"] = {"value": h, "tag": "header", "path": (h,)}
    return records, canaries


def flat(records):
    """One level, dotted keys, arrays and the keyed object dropped. For the CSV runs."""
    out = []
    for r in records:
        row = {}
        for k, v in r.items():
            if isinstance(v, dict) and k != "balances":
                row.update({f"{k}.{kk}": vv for kk, vv in v.items()})
            elif not isinstance(v, (dict, list)):
                row[k] = v
        out.append(row)
    return out


def twins(n=60, seed=11):
    """Same shape and kinds. Only the planted names and account numbers differ."""
    def build(offset):
        rng = random.Random(seed)
        rows = []
        for i in range(n):
            rows.append({"id": _uuid(rng), "holder": f"{FIRST[(i + offset) % 20]} {LAST[(i * 7 + offset) % 10]}",
                         "account": f"ACCT-{(i + 1) * 7919 + offset * 104729:09d}", "active": bool(i % 3), "score": round(rng.uniform(0, 1), 3)})
        return rows
    return build(0), build(5)


def stream(n=20000, seed=13, rare=None):
    """A large table. `rare` adds one late row: 'text', 'extreme' or 'kind'."""
    rng = random.Random(seed)
    rows = [{"id": _uuid(rng), "city": ["Ostrava", "Tampere", "Gdynia", "Leiria"][i % 4], "reading": round(rng.uniform(10, 60), 2),
             "count": rng.randrange(0, 50), "lat": round(rng.uniform(40, 60), 4), "flag": bool(i % 2)} for i in range(n)]
    if rare:
        row = dict(rows[n - 100])
        row["id"] = _uuid(rng)
        if rare == "text":
            row["city"] = "Zentrupwick"
        elif rare == "extreme":
            row["reading"], row["count"] = 4815.16, 2342
        elif rare == "kind":
            row["id"], row["lat"] = "not-a-uuid-4815", 95.5
        rows.insert(n - 50, row)
    return rows


def people(n=500, seed=17):
    """Quasi-identifiers for the linkage attempt."""
    rng = random.Random(seed)
    zips = [f"9{rng.randrange(1000, 9999)}" for _ in range(50)]
    return [{"birth_date": f"{rng.randrange(1950, 2006)}-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d}", "postal": rng.choice(zips),
             "lat": round(rng.uniform(37.0, 38.0), 2), "long": round(rng.uniform(-123.0, -122.0), 2),
             "plan": rng.choice(["basic", "plus", "pro"]), "visits": rng.randrange(0, 40)} for _ in range(n)]
