"""화면 요소 찾기 회귀 시험 (서버 요청 없음).

실제 대회에서 저장한 화면 HTML(data/runs/*-snap*.html)을 네트워크 없이 열고,
분기 마감 버튼을 점수로 제대로 찾는지 본다. 버튼 글자를 바꾼 변형 화면도 시험한다.
대회에서 막힐 때마다 그 스냅샷을 SNAPSHOTS에 추가한다.

실행: .venv\\Scripts\\python -m collector.ui_snapshot_test
"""
import glob
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from bot import site

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOTS = sorted(glob.glob(str(ROOT / "data" / "runs" / "20261204-123429-snap*.html")))
NEVER = ["대회 포기", "매수", "매도", "거래 내역", "분기별 현황", "1분기", "전체"]

# (이름, 원래 글자 → 바꿀 글자, 기대: 찾아야 할 글자 / None이면 "모름"이어야 함)
VARIANTS = [
    ("대회 원본", None, "이번 분기 마감"),
    ("연습식 이름", ("이번 분기 마감", "다음 분기로"), "다음 분기로"),
    ("마지막 분기", ("이번 분기 마감", "마지막 분기 마감"), "마지막 분기 마감"),
    ("새 이름 1", ("이번 분기 마감", "분기 종료하기"), "분기 종료하기"),
    ("영어", ("이번 분기 마감", "Next quarter"), "Next quarter"),
    ("모호한 이름", ("이번 분기 마감", "제출"), None),
    ("버튼 없음", ("이번 분기 마감", ""), None),
]


def main():
    if not SNAPSHOTS:
        print("스냅샷이 없다"); return 1
    site.LEARNED_PATH = ROOT / "data" / "__test_learned__.json"  # 학습 기록은 쓰지 않는다
    fails = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})
        ctx.route("**/*", lambda r: r.abort())  # 네트워크 차단: 서버 요청 없음
        page = ctx.new_page()
        for snap in SNAPSHOTS:
            html = Path(snap).read_text(encoding="utf-8")
            for name, repl, expect in VARIANTS:
                h = html.replace(repl[0], repl[1]) if repl else html
                page.set_content(h, wait_until="domcontentloaded")
                info = site.find_button(page, "advance")
                got = info["text"] if info else None
                ok = (got == expect) and not (got and any(got == n for n in NEVER))
                fails += not ok
                print(f"{'통과' if ok else '실패'}  {Path(snap).name:<28} {name:<8} 찾음={got!r} "
                      f"점수={info and info['score']} 기대={expect!r}")
        browser.close()
    print(f"\n실패 {fails}건")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
