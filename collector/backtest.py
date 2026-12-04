"""수집 데이터로 전략을 오프라인 검증한다(서버 요청 없음).

판 하나를 빼고 나머지로 학습 → 뺀 판을 시뮬레이션(leave-one-game-out).
비교 대상:
  legacy  : 중간 평가 1차 방식(제목 표, 기사가 섹터 3종목 모두에 영향)
  new     : task2 방식(이름 나온 종목만 / 섹터 전체, 제목 표 → 본문 틀 표)
실행: .venv\\Scripts\\python -m collector.backtest
"""
import statistics as st
from collections import defaultdict

from bot import analyzer, strategy, text_rules

START_CASH = 10_000_000


def legacy_fit(games, shrink=1.0, rounds=15):
    samples = analyzer.quarter_samples(games)
    effect, count = defaultdict(dict), defaultdict(int)
    for arts, _, _ in samples:
        for a in arts:
            count[a["title"]] += 1
    for _ in range(rounds):
        acc = defaultdict(lambda: defaultdict(float))
        for arts, pb, change in samples:
            for s, y in change.items():
                related = [a["title"] for a in arts if a["sector"] == pb[s]["sector"]]
                total = sum(effect[t].get(s, 0.0) for t in related)
                for t in related:
                    acc[t][s] += y - (total - effect[t].get(s, 0.0))
        effect = defaultdict(dict, {t: {s: v / (count[t] + shrink) for s, v in d.items()} for t, d in acc.items()})
    return dict(effect)


def legacy_predict(effect, articles, prices):
    pred = {s: 0.0 for s in prices}
    for a in articles:
        for s, v in effect.get(a["title"], {}).items():
            if s in pred and prices[s]["sector"] == a["sector"]:
                pred[s] += v
    return pred


def simulate(predict_fn, game, top_k, min_score, always_invest=False):
    cash, hold = START_CASH, {}
    last = None
    for q in game["quarters"]:
        pb, pa = q["prices_before"], q["prices_after"]
        if not pa or not pb:
            break
        pred = predict_fn(q["articles"], pb)
        d = strategy.decide(pred, pb, hold, top_k, min_score, always_invest)
        for s in d["sells"]:
            cash += hold.pop(s) * pb[s]["price"]
        if d["buys"]:
            each = cash // len(d["buys"])
            for s in d["buys"]:
                n = each // pb[s]["price"]
                hold[s] = hold.get(s, 0) + n
                cash -= n * pb[s]["price"]
        last = pa
    if last is None:
        return 0.0
    value = cash + sum(n * last[s]["price"] for s, n in hold.items())
    return (value / START_CASH - 1) * 100


def main():
    games = [g for g in analyzer.load_games() if g["quarters"] and g["quarters"][0].get("prices_after")]
    print(f"데이터 {len(games)}판")
    folds = []
    for i in range(len(games)):
        train = games[:i] + games[i + 1:]
        folds.append((games[i], legacy_fit(train), analyzer.fit(train)))
    for top_k, min_score in [(1, 0.0), (2, 5.0), (3, 5.0), (3, 15.0)]:
        for name in ("legacy", "new"):
            rets = []
            for g, leg, new in folds:
                fn = (lambda arts, pb, e=leg: legacy_predict(e, arts, pb)) if name == "legacy" else \
                     (lambda arts, pb, m=new: analyzer.predict(m, arts, pb))
                rets.append(simulate(fn, g, top_k, min_score))
            print(f"{name:<7} top_k={top_k} min_score={min_score:>4}: 평균 {st.mean(rets):+7.1f}%  "
                  f"중앙 {st.median(rets):+7.1f}%  최저 {min(rets):+7.1f}%  최고 {max(rets):+7.1f}%")


def unseen_main():
    """모든 기사를 처음 본다고 치고(표 없이) 본문 규칙만으로 수익률을 잰다."""
    games = [g for g in analyzer.load_games() if g["quarters"] and g["quarters"][0].get("prices_after")]
    cache = {}

    def rule(a, named=False):
        k = (a["title"], named)
        if k not in cache:
            cache[k] = text_rules.effect(a, named=named)
        return cache[k]

    empty = analyzer.load_model(analyzer.ROOT / "__none__")
    fn = lambda arts, pb: analyzer.predict(empty, arts, pb, text_rule=rule, use_known=False)
    print(f"[모든 기사를 처음 봄] {len(games)}판")
    for top_k, min_score in [(1, 0.0), (3, 5.0), (3, 15.0)]:
        for ai in (False, True):
            rets = [simulate(fn, g, top_k, min_score, ai) for g in games]
            print(f"text    top_k={top_k} min_score={min_score:>4} 항상투자={'O' if ai else 'X'}: 평균 {st.mean(rets):+7.1f}%  "
                  f"중앙 {st.median(rets):+7.1f}%  최저 {min(rets):+7.1f}%  최고 {max(rets):+7.1f}%")


if __name__ == "__main__":
    import sys
    if "--unseen" in sys.argv:
        unseen_main()
        sys.exit()
    main()
