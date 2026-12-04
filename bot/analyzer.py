"""기사 → 종목 영향 추정.

수집 데이터(data/raw, data/runs)로 기사별 영향(%)을 배운다(task2에서 다시 설계).

- 영향 대상: 기사 본문·제목에 같은 섹터 종목 이름이 나오면 그 종목에만, 이름이 없으면 섹터 3종목 모두에 영향을 준다.
  (데이터 확인: 이름이 안 나왔고 섹터 전체 기사도 없는 종목은 분기 등락이 항상 정확히 0%였다.)
- 한 분기의 종목 등락은 그 종목에 영향을 주는 기사들의 합이라고 보고, 다른 기사 몫을 빼 가며(backfitting) 추정한다.
- 표는 두 가지다.
  - 제목 표: (기사 제목, 종목) → 영향
  - 본문 틀 표: 회사 이름을 지운 본문 → 영향 한 개. 회사만 바뀐 같은 기사도 알아본다.
- 판단 순서: 제목 표(2회 이상 본 것) → 본문 틀 표 → 본문 해석 규칙(bot/text_rules.py, 처음 보는 기사).
"""
import glob
import re
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_GLOBS = [str(ROOT / "data" / "raw" / "*.json"), str(ROOT / "data" / "runs" / "*.json")]
MODEL_PATH = ROOT / "data" / "model.json"
_REVERSAL = re.compile(r"(그러나|하지만|다만)\s*[^,…]{0,12}$")  # text_rules.REVERSAL과 같다
SEP = "␟"  # 제목 표 키 구분자 (제목␟종목)
# 기사 2건 이상이 걸리고 예상이 오르는 종목은 예상치에 35%를 더 준다(겹친 종목이 더 크게 움직였다).
# 대회 기록 판 단위 평가로 정했다(docs/log.md 32항). 0이면 끈다.
OVERLAP_BONUS = 0.35
REVERSAL_OVERRIDES_TABLE = True  # 반전 예고 기사는 표 대신 본문 규칙(끄려면 False)


def load_games(paths=None):
    if paths is None:
        paths = sorted(p for g in DATA_GLOBS for p in glob.glob(g))
    games = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            games.append(json.load(f))
    return games


def targets(article, prices):
    """기사가 영향을 주는 종목 목록: 이름이 나온 같은 섹터 종목, 없으면 섹터 전체."""
    sector = [s for s, v in prices.items() if v["sector"] == article["sector"]]
    text = article["title"] + "\n" + article.get("body", "")
    named = [s for s in sector if s in text]
    return named or sector


def is_named(article, prices):
    return len(targets(article, prices)) < sum(1 for v in prices.values() if v["sector"] == article["sector"])


def template_key(article, names):
    """회사 이름을 @로 바꾼 본문. 회사만 바뀐 같은 기사를 한 틀로 묶는다."""
    body = article.get("body") or article["title"]
    for n in sorted(names, key=len, reverse=True):
        body = body.replace(n, "@")
    return body


def quarter_samples(games):
    """(기사 목록, 시세, 종목별 등락률%) 묶음. prices_after가 없는 분기는 뺀다."""
    out = []
    for g in games:
        for q in g["quarters"]:
            pa, pb = q.get("prices_after"), q.get("prices_before")
            if not pa or not pb or not q.get("articles"):
                continue
            change = {s: (pa[s]["price"] / v["price"] - 1) * 100 for s, v in pb.items() if s in pa}
            out.append((q["articles"], pb, change))
    return out


def _backfit(obs, shrink, rounds):
    """obs: [(종목 등락, [키...])]. 키별 영향 = 그 키가 빠졌을 때 남는 몫의 평균(축소)."""
    effect = defaultdict(float)
    count = defaultdict(int)
    for _, keys in obs:
        for k in keys:
            count[k] += 1
    for _ in range(rounds):
        acc = defaultdict(float)
        for y, keys in obs:
            total = sum(effect[k] for k in keys)
            for k in keys:
                acc[k] += y - (total - effect[k])
        effect = defaultdict(float, {k: v / (count[k] + shrink) for k, v in acc.items()})
    return dict(effect), dict(count)


def fit(games, shrink=1.0, rounds=15):
    """제목 표와 본문 틀 표를 만든다."""
    samples = quarter_samples(games)
    names = sorted({s for _, pb, _ in samples for s in pb})
    obs_title, obs_tpl = [], []
    for arts, pb, change in samples:
        hit = defaultdict(list)
        for a in arts:
            for s in targets(a, pb):
                hit[s].append(a)
        for s, y in change.items():
            obs_title.append((y, [a["title"] + SEP + s for a in hit[s]]))
            obs_tpl.append((y, [template_key(a, names) for a in hit[s]]))
    t_eff, t_cnt = _backfit(obs_title, shrink, rounds)
    p_eff, p_cnt = _backfit(obs_tpl, shrink, rounds)
    return {"names": names, "title": t_eff, "title_count": t_cnt, "template": p_eff, "template_count": p_cnt}


def article_effect(model, article, stock, names=None, min_title_count=2):
    """아는 기사면 (영향%, 출처)를 돌려준다. 모르면 (None, None)."""
    k = article["title"] + SEP + stock
    if model["title_count"].get(k, 0) >= min_title_count:
        return model["title"][k], "title"
    tk = template_key(article, names or model["names"])
    if tk in model["template"]:
        return model["template"][tk], "template"
    if k in model["title"]:
        return model["title"][k], "title"
    return None, None


def predict(model, articles, prices, text_rule=None, use_known=True, detail=None, overlap=None):
    """이번 분기 기사와 시세로 종목별 예상 등락률(%)을 낸다.

    text_rule: 처음 보는 기사의 영향(%)을 돌려주는 함수(article -> float). 없으면 0으로 본다.
    use_known=False면 표를 쓰지 않고 모든 기사를 처음 보는 것으로 친다(백테스트용).
    detail: 리스트를 넘기면 기사별 판단 근거를 담는다.
    """
    names = sorted(set(model.get("names", [])) | set(prices))
    pred = {s: 0.0 for s in prices}
    hits = {s: 0 for s in prices}
    for a in articles:
        tg = targets(a, prices)
        for s in tg:
            hits[s] += 1
        src_used = None
        text_eff = None
        # 반전 예고("…, 그러나"로 끝나는 부제) 기사는 외운 표보다 본문 규칙을 믿는다.
        # 2026-12-04 30초 판: 60초 판에서 한 번 본 같은 기사를 +57.7%로 외웠다가 −56~−67%를 맞았다.
        # 반전 예고 규칙은 연습 22/23, 대회 3/3(이 기사 포함 4/4) 맞았다.
        trust_rule = REVERSAL_OVERRIDES_TABLE and text_rule is not None and _REVERSAL.search(a.get("summary") or "")
        for s in tg:
            eff, src = article_effect(model, a, s, names) if use_known and not trust_rule else (None, None)
            if eff is None:
                if text_rule is None:
                    continue
                if text_eff is None:
                    try:
                        text_eff = text_rule(a, named=len(tg) < sum(1 for v in prices.values() if v["sector"] == a["sector"]))
                    except TypeError:  # named를 받지 않는 예전 규칙
                        text_eff = text_rule(a)
                eff, src = text_eff, "text"
            pred[s] += eff
            src_used = src_used or src
        if detail is not None:
            detail.append({"title": a["title"], "targets": tg, "source": src_used or "none"})
    bonus = OVERLAP_BONUS if overlap is None else overlap
    if bonus:
        for s in pred:
            if hits[s] >= 2 and pred[s] > 0:
                pred[s] *= 1 + bonus
    return pred


def known_count(model, articles, prices):
    names = sorted(set(model.get("names", [])) | set(prices))
    return sum(1 for a in articles if article_effect(model, a, targets(a, prices)[0], names)[0] is not None)


def save_model(model, path=MODEL_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")


def load_model(path=MODEL_PATH):
    if not Path(path).exists():
        return {"names": [], "title": {}, "title_count": {}, "template": {}, "template_count": {}}
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    if "template" not in m:  # 예전 형식(effect만 있음)은 버린다
        return load_model(Path("__none__"))
    return m


if __name__ == "__main__":
    games = load_games()
    model = fit(games)
    save_model(model)
    print(f"{len(games)}판 → 제목 {len({k.split(SEP)[0] for k in model['title']})}건, "
          f"본문 틀 {len(model['template'])}개 학습, {MODEL_PATH.relative_to(ROOT)} 저장")
