"""연습 모드 데이터 수집기 (task1).

연습 모드를 여러 판 돌며 분기마다 기사 8건과 분기 전후 시세를 data/raw/에 JSON으로 저장한다.
매수·매도는 하지 않는다.

실행 (프로젝트 루트에서):
    .venv\\Scripts\\python -m collector.collect --games 20 --interval 60
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from bot import site

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"


def play_one(page, name, status):
    """연습 1판을 처음부터 끝까지 돌며 기록을 만든다."""
    collected_at = datetime.now()
    site.start_practice(page, name)
    site.check_rate_limit(status)

    quarters = []
    while True:
        label = site.read_quarter_label(page)
        prices_before = site.read_prices(page)
        articles = site.read_news(page)
        if len(articles) != 8:
            raise RuntimeError(f"{label}: 기사가 {len(articles)}건이다(8건이어야 한다)")
        if quarters:
            quarters[-1]["prices_after"] = prices_before
        quarters.append({"label": label, "prices_before": prices_before,
                         "articles": articles, "prices_after": None})
        print(f"  {label}: 시세 {len(prices_before)}종목, 기사 {len(articles)}건", flush=True)

        # 거래 화면에서 마감해야 최종 결과 창 뒤에 시세표가 남는다.
        site.go_tab(page, "거래")
        page.wait_for_url("**/trade")
        is_last = site.advance_quarter(page)
        site.check_rate_limit(status)
        if is_last:
            break
        site.close_transition_modal(page)

    # 마지막 분기: 최종 결과 창 뒤의 시세표를 읽는다.
    final_prices = site.read_prices(page)
    last = quarters[-1]
    if final_prices != last["prices_before"]:
        last["prices_after"] = final_prices
    final_text = site.read_final_result(page)

    return collected_at, {
        "collected_at": collected_at.isoformat(timespec="seconds"),
        "mode": "practice",
        "quarters": quarters,
        "final_result": final_text,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="연습 모드 데이터 수집기")
    ap.add_argument("--url", default=None, help=site.URL_HELP)
    ap.add_argument("--games", type=int, default=20, help="수집 판 수 (기본 20)")
    ap.add_argument("--interval", type=float, default=60, help="판 사이 간격(초) (기본 60)")
    ap.add_argument("--name", default="수집봇", help="참가 이름 (기본 수집봇)")
    ap.add_argument("--headed", action="store_true", help="브라우저 창을 띄운다 (기본은 headless)")
    args = ap.parse_args(argv)
    if not site.set_base_url(args.url):
        ap.error("게임 사이트 주소가 없다. --url 옵션이나 환경변수 STOCK_GAME_URL로 알려 준다")

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    saved = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        try:
            for g in range(1, args.games + 1):
                if g > 1:
                    time.sleep(args.interval)
                print(f"[{g}/{args.games}] 시작", flush=True)
                # 판마다 새 컨텍스트를 써서 이전 판의 참가 기록이 남지 않게 한다.
                context = browser.new_context()
                page = context.new_page()
                status = {}
                site.watch_rate_limit(page, status)
                try:
                    collected_at, record = play_one(page, args.name, status)
                    record["api_requests"] = status.get("api_requests", 0)
                    path = RAW_DIR / f"{collected_at:%Y%m%d-%H%M%S}.json"
                    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
                    saved += 1
                    print(f"[{g}/{args.games}] 저장: {path.relative_to(ROOT)} "
                          f"(서버 요청 {record['api_requests']}회)", flush=True)
                except site.RateLimitError as e:
                    print(f"[{g}/{args.games}] 중단: {e}. 간격을 늘려 다시 실행한다.", flush=True)
                    return 2
                finally:
                    context.close()
        finally:
            browser.close()
    print(f"완료: {saved}판 저장", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
