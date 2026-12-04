"""task2: 감성 사전 + 문단 위치 가중치 규칙 시험(학습 없음, 249건 전체 평가)."""
import numpy as np
from kiwipiepy import Kiwi
from analysis.targets import article_table

POS = {"증가", "늘", "늘어나", "확대", "회복", "안정", "호조", "상승", "개선", "흑자", "합의", "타결", "성장", "급증",
       "호평", "확보", "수혜", "기대", "강화", "최고", "돌파", "해소", "완화", "지원", "양산", "유입", "선방", "견조"}
NEG = {"감소", "줄", "줄어들", "축소", "악화", "위축", "우려", "부담", "하락", "적자", "급감", "부진", "연체", "중단",
       "취소", "철회", "지연", "파업", "규제", "손실", "제재", "과징금", "급락", "이탈", "논란", "차질", "불안", "최저", "둔화", "반발"}
kiwi = Kiwi()


def para_scores(body):
    out = []
    for p in [p for p in body.split("\n") if p.strip()]:
        ts = [t.form for t in kiwi.tokenize(p)]
        out.append(sum(t in POS for t in ts) - sum(t in NEG for t in ts))
    return out


def score(a, scheme):
    ps = para_scores(a["body"])
    n = len(ps)
    if scheme == "uniform":
        w = [1] * n
    elif scheme == "later":
        w = [(i + 1) / n for i in range(n)]
    elif scheme == "second_half":
        w = [0 if i < n // 2 else 1 for i in range(n)]
    elif scheme == "last2":
        w = [0] * (n - 2) + [1, 1]
    elif scheme == "middle":
        w = [1 if n // 4 <= i < n * 3 // 4 else 0 for i in range(n)]
    elif scheme == "title":
        ts = [t.form for t in kiwi.tokenize(a["title"] + " " + a["summary"])]
        return sum(t in POS for t in ts) - sum(t in NEG for t in ts)
    return sum(x * y for x, y in zip(w, ps))


rows = article_table()
y = np.array([r["target"] for r in rows])
strong = np.abs(y) >= 5
for scheme in ["title", "uniform", "later", "second_half", "middle", "last2"]:
    s = np.array([score(r, scheme) for r in rows], dtype=float)
    r = np.corrcoef(s, y)[0, 1]
    nz = strong & (s != 0)
    acc = np.mean(np.sign(s[nz]) == np.sign(y[nz]))
    print(f"{scheme:<12} 상관 {r:+.2f}  방향 적중 {acc:.0%} (판단한 강한 기사 {nz.sum()}/{strong.sum()})")
