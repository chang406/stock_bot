"""처음 보는 기사용 본문 해석 규칙 (task2, 2차: 대회 기록 반영).

- 제목·부제는 쓰지 않는다(실제 방향과 반대로 가는 경향, docs/task2_report.md).
- 호재·악재 단어 사전(kiwipiepy 형태소 기준)으로 본문 문단마다 점수(호재 수 − 악재 수)를 매기고,
  본문 뒤쪽 절반만 더한다. 기사가 중후반에 결론을 뒤집는 구조이기 때문이다.
- 점수 × SCALE = 예상 영향(%). 영향 대상(이름 나온 종목 / 섹터 전체)은 bot.analyzer가 정한다.
- 2차 규칙(2026-12-04, 대회 30초 판 기록과 연습 개발/시험 세트로 검증):
  1. 부제가 `그러나`·`하지만`·`다만`으로 끝나면(반전 예고) 강한 하락으로 본다(연습 기사 평균 −35%).
  2. 회사 이름이 나온 기사는 제목과 반대로 가는 경향이 있다 → 제목 점수의 절반을 뺀다.
  3. 제목이 `A했지만 B`면 B 부분 점수의 절반을 뺀다.
  4. 제목·부제에 `우려`가 있으면(반전 예고 없을 때) +20%를 더한다. 확정 안 된 악재는 본문에서 풀리는 경향이 있다
     (연습 개발 8/10·시험 8/10 상승, docs/log.md 29항).
"""
import re
POS = {"증가", "늘", "늘어나", "확대", "회복", "안정", "호조", "상승", "개선", "흑자", "합의", "타결", "성장", "급증",
       "호평", "확보", "수혜", "기대", "강화", "최고", "돌파", "해소", "완화", "지원", "양산", "유입", "선방", "견조"}
NEG = {"감소", "줄", "줄어들", "축소", "악화", "위축", "우려", "부담", "하락", "적자", "급감", "부진", "연체", "중단",
       "취소", "철회", "지연", "파업", "규제", "손실", "제재", "과징금", "급락", "이탈", "논란", "차질", "불안", "최저", "둔화", "반발"}

SCALE = 3.5          # 점수 1 → 예상 영향 %. 원점 회귀로 정했다(개발 3.56, 시험 3.43).
REVERSAL = re.compile(r"(그러나|하지만|다만)\s*[^,…]{0,12}$")   # 부제 끝의 반전 예고
REVERSAL_SCORE = -10.0   # × SCALE ≈ −35%
W_TITLE_NAMED = 0.5
W_JIMAN = 0.5
WORRY = re.compile(r"우려")
WORRY_BONUS = 10.0   # %  (20 → 10, 2026-12-04 대회 기록 재생: 30초 판 +1275% → +5944%, 연습 평균 +179% → +163%)
SCHEMES = ["title", "uniform", "second_half", "last2"]
DEFAULT_SCHEME = "second_half"

_kiwi = None


def warm_up():
    """kiwipiepy를 미리 불러 둔다(약 1~2초). 봇 시작 때 한 번 부른다."""
    global _kiwi
    if _kiwi is None:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
        # 첫 분석 때 모델을 늦게 불러와 1분기가 수 초 늦어진다(10초 판 1분기 매수 실패, 2026-12-04). 미리 한 번 돌린다.
        _kiwi.tokenize("실적이 개선됐지만 비용 부담은 커졌다. 그러나 수요는 늘어날 것으로 기대된다.")
    return _kiwi


def _forms(text):
    return [t.form for t in warm_up().tokenize(text)]


def parse(article):
    paras = [p for p in (article.get("body") or "").split("\n") if p.strip()]
    return {"head": _forms(article["title"] + " " + article.get("summary", "")),
            "paras": [_forms(p) for p in paras]}


def _polarity(forms):
    return sum(f in POS for f in forms) - sum(f in NEG for f in forms)


def raw_score(parsed, scheme=DEFAULT_SCHEME):
    if scheme == "title":
        return _polarity(parsed["head"])
    ps = [_polarity(p) for p in parsed["paras"]]
    n = len(ps)
    if scheme == "uniform":
        return sum(ps)
    if scheme == "second_half":
        return sum(ps[n // 2:])
    if scheme == "last2":
        return sum(ps[-2:])
    raise ValueError(scheme)


def para_debug(forms):
    return " ".join(f"+{f}" if f in POS else f"-{f}" for f in forms if f in POS or f in NEG)


def combo_score(article, parsed=None, named=False):
    """2차 규칙 점수(단위: 단어 점수)."""
    if REVERSAL.search(article.get("summary", "") or ""):
        return REVERSAL_SCORE
    p = parsed or parse(article)
    score = raw_score(p, "second_half")
    if named:
        score -= W_TITLE_NAMED * raw_score(p, "title")
    title = article["title"]
    if "지만" in title:
        score -= W_JIMAN * _polarity(_forms(title.split("지만", 1)[1]))
    return score


def effect(article, named=False):
    """처음 보는 기사의 예상 영향(%). named: 기사에 같은 섹터 종목 이름이 나오는가."""
    return combo_score(article, named=named) * SCALE + WORRY_BONUS * _worry(article)


def _worry(article):
    """제목·부제의 `우려`(반전 예고가 있으면 0)."""
    if REVERSAL.search(article.get("summary", "") or ""):
        return 0.0
    return 1.0 if WORRY.search(article["title"] + " " + (article.get("summary") or "")) else 0.0


# 대회 중 학습(bot/online.py)용: combo_score를 네 부분으로 나눈 값.
# 예상 영향(%) = COEF · features. 기본 COEF는 combo_score × SCALE과 똑같은 값을 낸다.
FEATURES = ["뒤쪽 절반", "제목 반대(이름 나온 기사)", "지만 뒤 반대", "반전 예고", "우려"]
COEF = [SCALE, W_TITLE_NAMED * SCALE, W_JIMAN * SCALE, -REVERSAL_SCORE * -SCALE, WORRY_BONUS]


def features(article, named=False, parsed=None):
    """[뒤쪽 절반 점수, −제목 점수(이름 나온 기사만), −지만 뒤 점수, 반전 예고 여부, 우려 여부]."""
    if REVERSAL.search(article.get("summary", "") or ""):
        return [0.0, 0.0, 0.0, 1.0, 0.0]
    p = parsed or parse(article)
    title = article["title"]
    jiman = _polarity(_forms(title.split("지만", 1)[1])) if "지만" in title else 0
    return [float(raw_score(p, "second_half")),
            -float(raw_score(p, "title")) if named else 0.0,
            -float(jiman), 0.0, _worry(article)]
