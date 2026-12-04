"""예상 등락률 → 주문 결정 (중간 평가용 초안)."""


def decide(pred, prices, holdings, top_k=2, min_score=5.0, always_invest=True, diversify=False):
    """매도·매수할 종목을 정한다.

    - 예상 등락률 상위 top_k 종목 중 min_score(%) 이상인 것을 고른다.
    - always_invest: 기준을 넘는 종목이 없어도 현금으로 두지 않는다.
      예상이 0보다 큰 상위 top_k 종목을 고르고, 그것도 없으면 예상이 가장 높은 1종목을 고른다.
    - diversify: 섹터당 1종목만 고른다(처음 보는 기사가 많을 때. 섹터 전체 기사 하나가 3종목을 함께
      올리면 한 섹터에 몰리기 때문이다. 처음 보는 기사 백테스트 평균 +109% → +119%, 2026-12-04).
    - 고른 종목이 아닌 보유 종목은 전부 판다.
    - 남은 현금은 고른 종목 가운데 아직 안 가진 종목에 똑같이 나눠 산다(수량은 실행 때 정한다).
    """
    ranked = sorted(pred, key=lambda s: pred[s], reverse=True)
    if diversify:
        seen, pool = set(), []
        for s in ranked:
            if prices[s]["sector"] not in seen:
                seen.add(prices[s]["sector"]); pool.append(s)
    else:
        pool = ranked
    picks = [s for s in pool[:top_k] if pred[s] >= min_score]
    if not picks and always_invest and pool:
        picks = [s for s in pool[:top_k] if pred[s] > 0] or pool[:1]
    sells = [s for s, q in holdings.items() if q > 0 and s not in picks]
    buys = [s for s in picks if holdings.get(s, 0) == 0]
    return {"picks": picks, "sells": sells, "buys": buys}
