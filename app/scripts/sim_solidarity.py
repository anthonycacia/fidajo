"""Toy agent-based simulation: which kinds of job-seeker solidarity actually help?

Compares five *mechanisms* a group of job seekers could adopt together. The world is
deliberately simple and every parameter is an assumption, so read results as
"which mechanism is robust across assumptions", not as real-world predictions.

World: seekers have one field; jobs are scarce (1 opening each) and some are "ghost"
(never hire) or "scam" (harm applicants). Everyone applies to the most *appealing*
in-field jobs, so popular jobs are swamped. Employers screen only a few applicants
per week, prefer referred ones, and hire the best screened candidate above a bar.
Some seekers have insider connections (referrals) — the baseline inequality.

Mechanisms (members only):
  intel     share "this posting is a ghost/scam" reports (seen the following week)
  spread    share anonymous application counts and steer to less-swamped jobs
  referral  pool insiders' referrals so members *without* connections can get them
  review    peer resume/interview review (assumed +0.08 skill; the weakest assumption)
  all       everything above

Run: .venv/bin/python scripts/sim_solidarity.py
"""
from __future__ import annotations

import random
import statistics as st
from collections import Counter, defaultdict

MECHS = {"solo (baseline)": set(), "intel": {"intel"}, "spread": {"spread"},
         "referral": {"referral"}, "review": {"review"},
         "all": {"intel", "spread", "referral", "review"}}


def run(mech: set[str], seed: int, *, members: float = 0.3, S: int = 300, J: int = 200, D: int = 8,
        T: int = 12, K: int = 5, reviewed: int = 12, ghost: float = 0.25, scam: float = 0.05,
        insiders: float = 0.25, covers: int = 10, bar: float = 0.6, review_boost: float = 0.08) -> dict:
    world, sim = random.Random(seed), random.Random(seed * 7 + 1)  # same world for every mechanism
    jobs = []
    for _ in range(J):
        u = world.random()
        jobs.append({"dom": world.randrange(D), "appeal": world.uniform(0.3, 1.0),
                     "kind": "scam" if u < scam else "ghost" if u < scam + ghost else "real", "open": True})
    by_dom = defaultdict(list)
    for i, j in enumerate(jobs):
        by_dom[j["dom"]].append(i)
    seekers = [{"dom": world.randrange(D), "q": min(1, max(0, world.gauss(0.5, 0.15))),
                "member": world.random() < members, "insider": world.random() < insiders,
                "applied": set(), "placed": None, "wasted": 0} for _ in range(S)]
    for s in seekers:
        s["covers"] = set(world.sample(range(J), covers)) if s["insider"] else set()

    known_bad: set[int] = set()
    for week in range(1, T + 1):
        if "review" in mech and week == 3:
            for s in seekers:
                if s["member"]:
                    s["q"] = min(1, s["q"] + review_boost)
        apps: dict[int, list[list]] = defaultdict(list)  # job -> [seeker_idx, referred]
        load: Counter = Counter()
        order = list(range(S))
        sim.shuffle(order)
        for si in order:
            s = seekers[si]
            if s["placed"] is not None:
                continue
            cand = [j for j in by_dom[s["dom"]] if jobs[j]["open"] and j not in s["applied"]]
            if s["member"] and "intel" in mech:
                cand = [j for j in cand if j not in known_bad]
            def attract(j):
                v = jobs[j]["appeal"] + sim.gauss(0, 0.05)
                return v - (0.05 * load[j] if s["member"] and "spread" in mech else 0)
            for j in sorted(cand, key=attract, reverse=True)[:K]:
                s["applied"].add(j)
                apps[j].append([si, j in s["covers"]])  # insiders refer themselves
                if s["member"]:
                    load[j] += 1
        if "referral" in mech:  # each member-insider refers one member-applicant per week
            for s in (x for x in seekers if x["member"] and x["insider"]):
                done = False
                for j in s["covers"]:
                    for app in apps.get(j, []):
                        if not app[1] and seekers[app[0]]["member"]:
                            app[1], done = True, True
                            break
                    if done:
                        break
        new_bad = set()
        for j, lst in apps.items():
            job = jobs[j]
            if job["kind"] != "real":
                for si, _ in lst:
                    seekers[si]["wasted"] += 1
                    if seekers[si]["member"]:
                        new_bad.add(j)
                continue
            referred = [a for a in lst if a[1]]
            rest = [a for a in lst if not a[1]]
            sim.shuffle(rest)
            screened = referred + rest[:max(0, reviewed - len(referred))]
            scored = [(seekers[si]["q"] + (0.25 if ref else 0) + sim.gauss(0, 0.12), si) for si, ref in screened]
            if scored:
                best, si = max(scored)
                if best >= bar and seekers[si]["placed"] is None:
                    seekers[si]["placed"] = week
                    job["open"] = False
        known_bad |= new_bad

    def rate(group):
        return 100 * sum(s["placed"] is not None for s in group) / max(1, len(group))
    mem = [s for s in seekers if s["member"]]
    non = [s for s in seekers if not s["member"]]
    return {"members": rate(mem), "non_members": rate(non), "all": rate(seekers),
            "members_no_network": rate([s for s in mem if not s["insider"]]),
            "wasted": st.mean(s["wasted"] for s in mem)}


def report(seeds: int = 60, **kw) -> None:
    rows = {}
    for name, mech in MECHS.items():
        res = [run(mech, seed, **kw) for seed in range(seeds)]
        rows[name] = {k: st.mean(r[k] for r in res) for k in res[0]}
    base = rows["solo (baseline)"]
    print(f"{'mechanism':<18}{'members':>9}{'no-network':>12}{'non-members':>13}{'everyone':>10}{'wasted/mem':>12}")
    for name, r in rows.items():
        d = lambda k: f"{r[k]:5.1f}" + ("" if name.startswith("solo") else f" ({r[k] - base[k]:+.1f})")  # noqa: E731
        print(f"{name:<18}{d('members'):>9}{d('members_no_network'):>12}{d('non_members'):>13}{d('all'):>10}{r['wasted']:>12.2f}")


if __name__ == "__main__":
    for m in (0.1, 0.3, 0.6):
        print(f"\n== {int(m * 100)}% of seekers are members (placement % after 12 weeks; Δ vs baseline) ==")
        report(members=m)
