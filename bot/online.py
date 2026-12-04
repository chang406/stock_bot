"""대회 중 학습: 분기가 끝날 때마다 본문 규칙의 가중치를 이번 대회에 맞게 고친다.

- 대회는 연습과 다른 기사 묶음을 쓰고, 한 판 안에서 같은 기사가 다시 나오지 않는다.
  그래서 단어 하나하나가 아니라 규칙의 네 부분(text_rules.FEATURES)의 가중치만 고친다.
- 방법: 지난 분기들의 (종목별 기사 특징 합, 실제 등락률)로 능형 회귀를 하되,
  기본 가중치(text_rules.COEF)에서 멀어질수록 벌점을 준다. 자료가 적을 때 한 분기 결과로 부호가 뒤집히지 않게 한다.
- 영향 대상은 bot.analyzer.targets와 같다(이름 나온 종목, 없으면 섹터 전체).
- 계산은 수 밀리초이고 화면 조작이 없다. 실패하면 기본 가중치를 그대로 쓴다.
"""
import numpy as np

from bot import analyzer, text_rules

LAMBDA = 16.0    # 기본 가중치를 믿는 가짜 관측 수(클수록 덜 바뀐다). 분기당 관측은 약 10~15개다. collector/online_test.py로 골랐다.
Y_CLIP = 100.0   # 실제 등락률(%) 이상값 제한
FEATURE_M2 = [21.18, 4.44, 1.0, 1.02, 1.0]  # 특징별 제곱 평균(연습 데이터, 그 특징이 나온 종목 기준). online_test.py로 쟀다.


class Adapter:
    def __init__(self, coef=None, lam=LAMBDA):
        self.c0 = np.array(coef if coef is not None else text_rules.COEF, dtype=float)
        self.coef = self.c0.copy()
        self.lam = lam
        self.X, self.Y = [], []
        self._feat = {}

    def features(self, article, named):
        k = (article["title"], article.get("summary", ""), named)
        if k not in self._feat:
            self._feat[k] = text_rules.features(article, named=named)
        return self._feat[k]

    def effect(self, article, named=False):
        """analyzer.predict의 text_rule로 쓴다."""
        return float(np.dot(self.coef, self.features(article, named)))

    def observe(self, articles, prices_before, prices_after):
        """끝난 분기 하나를 배운다. 반환: 새로 쌓은 관측 수."""
        if not articles or not prices_before or not prices_after:
            return 0
        x = {}
        for a in articles:
            tg = analyzer.targets(a, prices_before)
            named = len(tg) < sum(1 for v in prices_before.values() if v["sector"] == a["sector"])
            f = np.array(self.features(a, named))
            for s in tg:
                x[s] = x.get(s, 0) + f
        moved = sum(1 for s in prices_before if s in prices_after
                    and prices_after[s]["price"] != prices_before[s]["price"])
        if moved == 0:  # 안전장치: 가격이 하나도 안 바뀌었으면 잘못 읽은 것으로 보고 배우지 않는다
            return 0
        n = 0
        for s, f in x.items():
            if s not in prices_after or not np.any(f):
                continue
            y = (prices_after[s]["price"] / prices_before[s]["price"] - 1) * 100
            self.X.append(f); self.Y.append(float(np.clip(y, -Y_CLIP, Y_CLIP))); n += 1
        if n:
            self.refit()
        return n

    def refit(self):
        """능형 회귀: |y − Xc|² + λ·Σ M_j (c_j − c0_j)². λ는 '기본 가중치를 믿는 가짜 관측 수'다."""
        X, y = np.array(self.X), np.array(self.Y)
        D = self.lam * np.diag(FEATURE_M2)
        c = np.linalg.solve(X.T @ X + D, X.T @ y + D @ self.c0)
        if not np.all(np.isfinite(c)):  # 안전장치: 계산이 깨지면 기본 가중치로 돌아간다
            c = self.c0.copy()
        # 안전장치: 기본값에서 ±(2×|기본값|)까지만 움직인다(한두 분기 자료로 터무니없는 값이 되지 않게)
        span = 2 * np.abs(self.c0)
        self.coef = np.clip(c, self.c0 - span, self.c0 + span)
        return self.coef

    def describe(self):
        return ", ".join(f"{n} {c:+.2f}" for n, c in zip(text_rules.FEATURES, self.coef))
