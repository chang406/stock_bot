"""task2: 사용자 가설 검증 — 어떤 부분의 단어가 처음 보는 기사의 영향을 맞히나.

정답: 기사별 섹터 평균 영향(%) (analysis.targets)
평가: 기사 단위 10겹 교차검증(시험 기사는 학습에 안 씀) → 상관계수, 방향 적중률(|정답|>=5%만)
"""
import math
import random
from collections import Counter

import numpy as np
from kiwipiepy import Kiwi

from analysis.targets import article_table

KEEP = {"NNG", "NNP", "VV", "VA", "MAG", "MAJ", "XR", "VX"}
kiwi = Kiwi()


def toks(text):
    out = []
    for t in kiwi.tokenize(text):
        if t.tag in KEEP and len(t.form) > 1 or t.tag in ("VV", "VA") :
            out.append(t.form)
    return out


def paragraphs(body):
    return [p for p in body.split("\n") if p.strip()]


def feats(a, parts):
    f = Counter()
    ps = paragraphs(a["body"])
    sec = {
        "title": a["title"], "summary": a["summary"], "body": a["body"],
        "end": "\n".join(ps[-2:]), "start": "\n".join(ps[:2]),
    }
    for part in parts:
        if part == "contrast":
            for i, p in enumerate(ps):
                if any(w in p[:15] for w in ("하지만", "그러나", "다만", "반면")):
                    f[f"contrast@{i * 3 // len(ps)}"] += 1
            continue
        c = Counter(toks(sec[part]))
        for w, n in c.items():
            f[f"{part}:{w}"] += math.log1p(n) if part == "body" else 1
    return f


def cv(rows, parts, lam=3.0, k=10, seed=0):
    idx = list(range(len(rows)))
    random.Random(seed).shuffle(idx)
    F = [feats(r, parts) for r in rows]
    y = np.array([r["target"] for r in rows])
    pred = np.zeros(len(rows))
    for fold in range(k):
        test = set(idx[fold::k])
        tr = [i for i in idx if i not in test]
        vocab = Counter(w for i in tr for w in F[i])
        vocab = {w: j for j, w in enumerate(w for w, c in vocab.items() if c >= 2)}
        def mat(ids):
            X = np.zeros((len(ids), len(vocab)))
            for r, i in enumerate(ids):
                for w, v in F[i].items():
                    if w in vocab:
                        X[r, vocab[w]] = v
            return X
        Xtr, ytr = mat(tr), y[tr]
        mu = ytr.mean()
        K = Xtr @ Xtr.T
        alpha = np.linalg.solve(K + lam * np.eye(len(tr)), ytr - mu)
        w = Xtr.T @ alpha
        te = sorted(test)
        pred[te] = mat(te) @ w + mu
    r = np.corrcoef(pred, y)[0, 1]
    strong = np.abs(y) >= 5
    acc = np.mean(np.sign(pred[strong]) == np.sign(y[strong]))
    return r, acc


if __name__ == "__main__":
    rows = article_table()
    print(f"기사 {len(rows)}건, 방향 적중률 기준 기사 {sum(abs(r['target']) >= 5 for r in rows)}건")
    tests = [
        ("제목만", ["title"]),
        ("요약(부제)만", ["summary"]),
        ("본문 앞 2문단만", ["start"]),
        ("본문 끝 2문단만 (가설3)", ["end"]),
        ("본문 전체 단어 반복 (가설1)", ["body"]),
        ("본문 + 제목 따로 (가설2)", ["body", "title"]),
        ("본문 + 끝 2문단 따로 (가설1+3)", ["body", "end"]),
        ("본문 + 끝 + 제목 + 반전어 위치", ["body", "end", "title", "contrast"]),
    ]
    for name, parts in tests:
        best = max((cv(rows, parts, lam), lam) for lam in (1.0, 3.0, 10.0))
        (r, acc), lam = best
        print(f"{name:<32} 상관 {r:+.2f}  방향 적중 {acc:.0%}  (lam={lam})")
