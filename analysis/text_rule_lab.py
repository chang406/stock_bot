"""task2: 처음 보는 기사용 본문 해석 규칙 실험장.

정답: 새 영향 표(bot.analyzer.fit)의 본문 틀별 영향(%). 이름 나온 기사는 그 종목, 아니면 섹터 3종목에 주는 영향이다.
평가: 본문 틀 단위로 개발/시험을 나눈다(고정 시드). 사전·규칙은 개발 세트만 보고 고치고, 시험 세트 오답은 읽지 않는다.
실행: .venv\\Scripts\\python -m analysis.text_rule_lab
"""
import pickle
import random
import sys
from pathlib import Path

import numpy as np

from bot import analyzer, text_rules

CACHE = Path(__file__).resolve().parent / "_tokens.pkl"


def load_rows():
    games = analyzer.load_games()
    model = analyzer.fit(games)
    arts = {}
    for g in games:
        for q in g["quarters"]:
            for a in q["articles"]:
                arts.setdefault(analyzer.template_key(a, model["names"]), a)
    rows = []
    for k, a in arts.items():
        if k in model["template"]:
            rows.append({**a, "key": k, "target": model["template"][k], "n": model["template_count"][k]})
    return rows


def split(rows, seed=7):
    keys = sorted(r["key"] for r in rows)
    random.Random(seed).shuffle(keys)
    test = set(keys[: len(keys) // 2])
    return [r for r in rows if r["key"] not in test], [r for r in rows if r["key"] in test]


def parsed(rows):
    cache = pickle.loads(CACHE.read_bytes()) if CACHE.exists() else {}
    miss = [r for r in rows if r["key"] not in cache]
    for r in miss:
        cache[r["key"]] = text_rules.parse(r)
    if miss:
        CACHE.write_bytes(pickle.dumps(cache))
    return [cache[r["key"]] for r in rows]


def evaluate(rows, scores, label):
    y = np.array([r["target"] for r in rows])
    s = np.array(scores, dtype=float)
    strong = np.abs(y) >= 5
    nz = strong & (s != 0)
    corr = np.corrcoef(s, y)[0, 1] if s.std() > 0 else 0.0
    acc = np.mean(np.sign(s[nz]) == np.sign(y[nz])) if nz.any() else 0.0
    print(f"  {label:<22} 상관 {corr:+.2f}  방향 적중 {acc:.0%} ({nz.sum()}/{strong.sum()})")
    return corr, acc


def main():
    rows = load_rows()
    dev, test = split(rows)
    show_test = "--test" in sys.argv
    sets = [("개발", dev)] + ([("시험", test)] if show_test else [])
    for name, rs in sets:
        ps = parsed(rs)
        print(f"[{name}] 본문 틀 {len(rs)}개")
        for scheme in text_rules.SCHEMES:
            evaluate(rs, [text_rules.raw_score(p, scheme) for p in ps], scheme)
    if "--misses" in sys.argv:  # 개발 세트 오답만 본다
        ps = parsed(dev)
        for r, p in zip(dev, ps):
            s = text_rules.raw_score(p, text_rules.DEFAULT_SCHEME)
            if abs(r["target"]) >= 5 and s != 0 and np.sign(s) != np.sign(r["target"]):
                print("=" * 60, f"\n정답 {r['target']:+.1f}  점수 {s:+.1f}  {r['title']}\n{r['summary']}")
                for i, para in enumerate(p["paras"]):
                    print(f" [{i}] {text_rules.para_debug(para)}")


if __name__ == "__main__":
    main()
