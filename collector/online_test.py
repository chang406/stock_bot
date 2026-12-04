"""대회 중 학습(bot/online.py) 오프라인 시험. 서버 요청 없음.

1. 연습 판(모든 기사를 처음 본다고 침, 1종목 집중): 고정 규칙 vs 대회 중 학습. 판마다 학습을 처음부터 시작한다.
2. 틀린 출발점 회복: 기본 가중치를 일부러 틀리게(부호 뒤집기, 배율 0.3) 놓고 학습이 몇 분기 만에 되돌아오는지 본다.
3. 대회 기록: 1분기로 배운 뒤 2분기 예측이 나아지는지 본다.
실행: .venv\\Scripts\\python -m collector.online_test [--lam 8]
"""
import json
import pickle
import statistics as st
import sys
from pathlib import Path

import numpy as np

from bot import analyzer, online, strategy, text_rules

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "analysis" / "_features.pkl"
START = 10_000_000


def practice_games():
    gs = analyzer.load_games()
    return [g for g in gs if g.get("mode") == "practice" and g["quarters"] and g["quarters"][0].get("prices_after")]


def contest_games():
    return [g for g in analyzer.load_games() if g.get("mode") == "contest"]


def preload(adapter_cls_cache, games):
    """kiwi 분석은 느리니 특징을 파일에 담아 둔다."""
    cache = pickle.loads(CACHE.read_bytes()) if CACHE.exists() else {}
    n0 = len(cache)
    for g in games:
        for q in g["quarters"]:
            for a in q.get("articles") or []:
                for named in (False, True):
                    k = (a["title"], a.get("summary", ""), named)
                    if k not in cache:
                        cache[k] = text_rules.features(a, named=named)
    if len(cache) != n0:
        CACHE.write_bytes(pickle.dumps(cache))
    adapter_cls_cache.update(cache)


FEAT = {}


def new_adapter(coef=None, lam=None):
    ad = online.Adapter(coef, lam if lam is not None else online.LAMBDA)
    ad._feat = FEAT  # 공유 캐시(특징은 가중치와 무관)
    return ad


def play(game, ad, learn):
    """1종목 집중, 항상 투자. 반환: (수익률%, 분기별 1위 종목 적중 여부 목록)."""
    cash, hold, hits, last = START, {}, [], None
    empty = analyzer.load_model(ROOT / "__none__")
    for q in game["quarters"]:
        pb, pa = q.get("prices_before"), q.get("prices_after")
        if not pb or not pa:
            break
        pred = analyzer.predict(empty, q["articles"], pb, text_rule=ad.effect, use_known=False)
        d = strategy.decide(pred, pb, hold, 1, 0.0, True)
        for s in d["sells"]:
            cash += hold.pop(s) * pb[s]["price"]
        for s in d["buys"]:
            n = cash // pb[s]["price"]; hold[s] = hold.get(s, 0) + n; cash -= n * pb[s]["price"]
        pick = d["picks"][0]
        hits.append(pa[pick]["price"] > pb[pick]["price"])
        if learn:
            ad.observe(q["articles"], pb, pa)
        last = pa
    value = cash + sum(n * last[s]["price"] for s, n in hold.items()) if last else START
    return (value / START - 1) * 100, hits


def report(name, res):
    rets = [r for r, _ in res]
    hits = [h for _, hs in res for h in hs]
    late = [h for _, hs in res for h in hs[1:]]
    print(f"  {name:<26} 평균 {st.mean(rets):+7.1f}%  중앙 {st.median(rets):+7.1f}%  최저 {min(rets):+6.1f}%  "
          f"1위 종목 상승 {np.mean(hits):.0%} (2분기 이후 {np.mean(late):.0%})")


def m2(games):
    """특징별 제곱 평균(종목 단위)."""
    ad = new_adapter()
    for g in games:
        for q in g["quarters"]:
            ad.observe(q.get("articles"), q.get("prices_before"), q.get("prices_after"))
    X = np.array(ad.X)
    nz = X != 0  # 특징이 실제로 나온 관측만 센다(드문 특징의 기본값이 너무 약하게 묶이지 않게)
    return (X ** 2).sum(axis=0) / np.maximum(nz.sum(axis=0), 1), ad.coef


def main():
    lam = float(sys.argv[sys.argv.index("--lam") + 1]) if "--lam" in sys.argv else None
    games = practice_games()
    preload(FEAT, games + contest_games())
    M, full = m2(games)
    print(f"연습 {len(games)}판. 특징 제곱 평균 {np.round(M, 2).tolist()}")
    print(f"  (연습 전체로 한 번에 맞춘 가중치: {np.round(full, 2).tolist()}, 기본 {text_rules.COEF})")

    print("[1] 연습 판, 모든 기사 처음 봄, 1종목 집중")
    report("고정 규칙", [play(g, new_adapter(), False) for g in games])
    for l in ([lam] if lam is not None else [4, 8, 16, 32, 64]):
        report(f"대회 중 학습 λ={l}", [play(g, new_adapter(lam=l), True) for g in games])

    print("[2] 틀린 출발점에서 회복")
    c = np.array(text_rules.COEF)
    wrongs = {"뒤쪽 절반 부호 뒤집기": c * [-1, 1, 1, 1, 1], "제목 반대 부호 뒤집기": c * [1, -1, 1, 1, 1],
              "배율 0.3": c * 0.3, "전부 부호 뒤집기": -c}
    for wname, w in wrongs.items():
        print(f" - {wname}")
        report("고정(틀린 규칙)", [play(g, new_adapter(w), False) for g in games])
        for l in ([lam] if lam is not None else [8, 32]):
            report(f"학습 λ={l}", [play(g, new_adapter(w, l), True) for g in games])

    print("[3] 대회 기록: 1분기로 배운 뒤 2분기 기사 16건 중 2분기 8건의 종목 방향 적중")
    for g in contest_games():
        qs = [q for q in g["quarters"] if q.get("articles") and q.get("prices_after")]
        if len(qs) < 2:
            continue
        for l in [None] + ([lam] if lam is not None else [8, 32]):
            ad = new_adapter(lam=l if l is not None else online.LAMBDA)
            if l is not None:
                ad.observe(qs[0]["articles"], qs[0]["prices_before"], qs[0]["prices_after"])
            q = qs[1]; pb, pa = q["prices_before"], q["prices_after"]
            empty = analyzer.load_model(ROOT / "__none__")
            pred = analyzer.predict(empty, q["articles"], pb, text_rule=ad.effect, use_known=False)
            ok = [(pred[s] > 0) == (pa[s]["price"] > pb[s]["price"]) for s in pb
                  if pred[s] != 0 and pa[s]["price"] != pb[s]["price"]]
            top = max(pred, key=pred.get)
            print(f"  {'고정' if l is None else f'학습 λ={l}':<10} 종목 방향 {sum(ok)}/{len(ok)}, 1위 {top} "
                  f"실제 {(pa[top]['price'] / pb[top]['price'] - 1) * 100:+.1f}%  가중치 {np.round(ad.coef, 2).tolist()}")


if __name__ == "__main__":
    main()
