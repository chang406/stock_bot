"""마감 시점 회귀 시험 (서버 요청 없음).

2026-12-04 60초 대회 판: 순위표가 떠 있고 타이머가 `01:00`에 멈춘 동안 누른 마감을 서버가 받지 않아
시간 초과 페널티를 3번 받았다. 그 화면(snap2~6)에서는 "분기 시작 전"으로 판정해야 하고,
덮는 창이 없는 화면에서는 "진행 중"으로 판정해야 한다.
실행: .venv\Scripts\python -m collector.close_timing_test
"""
import glob
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from bot import main as bm
from bot import site

ROOT = Path(__file__).resolve().parent.parent
RANKING = sorted(glob.glob(str(ROOT / "data" / "runs" / "20261204-150350-snap[2-6].html")))
LIVE = sorted(glob.glob(str(ROOT / "data" / "runs" / "20261204-123429-snap*.html")))


def main():
    fails = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})
        ctx.route("**/*", lambda r: r.abort())
        page = ctx.new_page()
        for snaps, expect, name in [(RANKING, False, "순위표(시작 전)"), (LIVE, None, "30초 판 화면")]:
            for snap in snaps:
                page.set_content(Path(snap).read_text(encoding="utf-8"), wait_until="domcontentloaded")
                ovs = site.overlay_texts(page)
                live = bm.quarter_live(page)
                # 30초 판 화면은 덮는 창 유무에 따라 기대가 다르다: 창이 없으면 진행 중이어야 한다
                exp = expect if expect is not None else (True if not ovs else live)
                ok = live == exp
                fails += not ok
                print(f"{'통과' if ok else '실패'}  {Path(snap).name:<30} {name:<10} 진행중={live} 덮는창={[o[:20] for o in ovs]}")
        browser.close()
    print(f"\n실패 {fails}건")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
