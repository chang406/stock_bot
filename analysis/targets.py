"""task2: 기사별 정답(섹터 평균 영향 %)을 만든다."""
import statistics as st
from bot import analyzer


def article_table(games=None):
    games = games or analyzer.load_games()
    model = analyzer.fit(games)
    arts = {}
    for g in games:
        for q in g["quarters"]:
            for a in q["articles"]:
                arts.setdefault(a["title"], a)
    rows = []
    for t, a in arts.items():
        eff = model["effect"].get(t, {})
        if not eff:
            continue
        rows.append({**a, "effect": eff, "target": st.mean(eff.values()), "n": model["count"][t]})
    return rows


if __name__ == "__main__":
    rows = article_table()
    ts = sorted(r["target"] for r in rows)
    print("기사", len(rows))
    for lo, hi in [(-999, -30), (-30, -10), (-10, -3), (-3, 3), (3, 10), (10, 30), (30, 999)]:
        print(f"  {lo:>5}~{hi:<4}: {sum(lo <= x < hi for x in ts)}")
    # 종목명이 나오는 기사: 그 종목만 움직이나?
    named = same = 0
    for r in rows:
        hit = [s for s in r["effect"] if s in r["title"] + r["body"]]
        if len(hit) == 1:
            named += 1
            others = [abs(v) for s, v in r["effect"].items() if s != hit[0]]
            if abs(r["effect"][hit[0]]) > max(others) * 1.5:
                same += 1
    print("종목명 1개가 나오는 기사", named, "그중 그 종목이 가장 크게 움직임(1.5배)", same)
