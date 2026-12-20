"""Writes an invented csv file of N rows for the timing harness. Seeded, so the file is reproducible.

    python bench/make_csv.py OUT.csv [ROWS]
"""
import csv
import random
import sys
import uuid

FIRST = ["Zyx", "Vim", "Oda", "Brel", "Quin", "Tavi", "Ulm", "Wex", "Yor", "Ansk", "Drov", "Elph", "Fenn", "Garv", "Hesk", "Ilm"]
LAST = ["Quorble", "Tharkle", "Plenth", "Vandrick", "Ossfeld", "Crimble", "Dweller", "Yarnsby", "Hobbick", "Zentrup"]
HEADER = ["order_id", "customer", "email", "phone", "ssn", "status", "lat", "long", "amount", "placed", "quantity", "code", "late_contact", "sequence"]


def rows(n, seed=29):
    rng = random.Random(seed)
    for i in range(n):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        yield [
            str(uuid.UUID(int=rng.getrandbits(128), version=4)),
            f"{first} {last}",
            f"{first.lower()}.{last.lower()}{rng.randrange(1000)}@quorble-mail.example",
            f"555-{rng.randrange(200, 999)}-{rng.randrange(1000, 9999)}",
            f"000-{rng.randrange(10, 99)}-{rng.randrange(1000, 9999)}",  # invalid 000 prefix
            rng.choices(["open", "closed", "held", "void"], [70, 25, 4, 1])[0],
            round(rng.uniform(37.0, 38.0), 5),
            round(rng.uniform(-123.0, -122.0), 5),
            round(rng.uniform(1, 500), 2),
            f"2024-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d}T{rng.randrange(24):02d}:{rng.randrange(60):02d}:00",
            rng.randrange(1, 40),
            # Trap 1: an integer column where 1 value in 2,000 is text.
            "see note" if rng.randrange(2000) == 0 else rng.randrange(100000, 999999),
            # Trap 2: empty for the first 95% of the file, then email addresses.
            f"{last.lower()}{rng.randrange(1000)}@quorble-mail.example" if i >= n * 0.95 else "",
            i + 1,  # Trap 3: the file is sorted on this column.
        ]


if __name__ == "__main__":
    with open(sys.argv[1], "w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(HEADER)
        writer.writerows(rows(int(sys.argv[2]) if len(sys.argv) > 2 else 1_000_000))
