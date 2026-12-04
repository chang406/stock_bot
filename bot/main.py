"""대회용 봇 실행 진입점 (중간 평가용 MVP).

실행 (프로젝트 루트에서):
    대회:   .venv\\Scripts\\python -m bot.main
            → 뜬 브라우저 창에서 이름·대회 코드를 입력하고 참가하면 봇이 이어받는다.
    연습:   .venv\\Scripts\\python -m bot.main --practice 테스트봇
            → 연습 모드에 자동 참가해 끝까지 진행한다(사전 테스트 겸 자료 수집).

매 판 기록은 data/runs/{시각}.json에 저장된다(수집기와 같은 형식 + 예측·거래 기록).
다음 실행 때 이 기록도 학습 재료가 된다.
"""
import argparse
import json
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from bot import analyzer, online, site, strategy, text_rules

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "data" / "runs"


LOG_FILE = None
ADAPTER = None              # 대회 중 학습(bot/online.py). --no-learn이면 None
PENDING_CLOSE = {}          # 거래는 했지만 아직 마감하지 못한 분기 → 처음 미룬 시각
FORCE = threading.Event()   # 터미널 Enter 신호
import queue
CMDS = queue.Queue()        # 터미널 명령

HELP = """터미널 명령 (입력 후 Enter):
  (그냥 Enter) 시작   : 게임이 시작됐는데 봇이 가만히 있으면 → 지금 분기를 강제로 시작한다
  s            상태   : 봇이 보는 화면 상태를 출력하고 화면 캡처를 저장한다
  p            멈춤   : 봇이 손을 뗀다(창 치우기·거래·마감 모두 안 함). 사람이 직접 조작한다
  r            재개   : 봇이 다시 이어받는다(지금 분기를 아직 처리 안 했으면 바로 거래한다)
  c            마감   : 지금 바로 `다음 분기로`를 누른다
  q            종료   : 봇을 끝낸다(Ctrl+C는 무시한다. 브라우저가 닫히면 재입장할 수 없기 때문이다)
  h            도움말"""


def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    if LOG_FILE:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def ask_confirm(seconds):
    """F9: 사람 확인을 최대 seconds초 기다린다. 시간이 지나면 그냥 진행한다."""
    done = threading.Event()
    threading.Thread(target=lambda: (input(), done.set()), daemon=True).start()
    log(f"  마감하려면 Enter (최대 {seconds:.0f}초 뒤 자동 마감)")
    done.wait(max(seconds, 0))


def play_quarter(page, label, model, cfg, holdings, deadline):
    """한 분기: 시세·뉴스 읽기 → 예측 → 매도 → 매수. 기록을 돌려준다."""
    def time_left():
        return deadline - time.monotonic()

    rec = {"label": label, "prices_before": None, "articles": [], "prices_after": None,
           "prediction": {}, "known_articles": 0, "trades": [], "errors": []}
    site.dismiss_popups(page)
    prices = site.read_prices(page)
    rec["prices_before"] = prices
    if time_left() < cfg.margin:
        rec["errors"].append("시간 부족으로 뉴스 읽기 생략"); return rec
    articles = site.read_news(page)
    rec["articles"] = articles
    if not articles:  # 안전장치: 기사를 못 읽었으면 아무 종목이나 사지 않고 지금 보유를 그대로 둔다
        rec["errors"].append("기사를 읽지 못해 거래하지 않음(보유 유지)")
        log("  기사를 읽지 못함 → 이번 분기는 거래하지 않고 보유를 그대로 둔다")
        return rec
    sync_holdings(page, holdings, rec, time_left() - cfg.margin)
    detail = []
    rule = ADAPTER.effect if ADAPTER is not None else text_rules.effect
    pred = analyzer.predict(model, articles, prices, text_rule=rule,
                            use_known=not cfg.text_only, detail=detail)
    rec["sources"] = detail
    if ADAPTER is not None:
        rec["text_coef"] = [round(c, 3) for c in ADAPTER.coef]
    rec["prediction"] = {s: round(v, 2) for s, v in pred.items()}
    rec["known_articles"] = 0 if cfg.text_only else analyzer.known_count(model, articles, prices)
    # 아는 기사가 절반 미만이면(대회처럼 처음 보는 기사 위주) 섹터당 1종목으로 나눠 산다
    diversify = rec["known_articles"] < len(articles) / 2
    d = strategy.decide(pred, prices, holdings, cfg.top_k, cfg.min_score, not cfg.keep_cash, diversify)
    rec["diversify"] = diversify
    top = sorted(pred.items(), key=lambda kv: -kv[1])[:3]
    log(f"  아는 기사 {rec['known_articles']}/{len(articles)}{' (섹터 분산)' if diversify else ''}, 예측 상위 "
        + ", ".join(f"{s} {v:+.1f}%" for s, v in top) + f" → 매수 후보 {d['picks'] or '없음'}")

    for s in d["sells"]:
        if time_left() < cfg.margin:
            rec["errors"].append("시간 부족으로 매도 중단"); break
        try:
            n = site.place_order(page, s, "매도", holdings.get(s, 0) or 10**9)
            holdings.pop(s, None)  # 전량 매도한다(화면의 `전체 매도` 수량까지). 남았으면 다음 분기 보유 확인 때 다시 잡힌다
            rec["trades"].append({"side": "매도", "stock": s, "qty": n, "price": prices[s]["price"]})
            log(f"  매도 {s} {n}주")
        except Exception as e:
            rec["errors"].append(f"매도 {s}: {e}")
            log(f"  매도 실패 {s}: {e}")

    buys = d["buys"]
    if buys and len(buys) == 1 and not cfg.keep_cash:
        # 안전장치(1종목 집중): 1위 매수가 실패하거나 0주면 다음 순위 종목을 시도한다(현금이 놀지 않게)
        backups = [s for s in sorted(pred, key=lambda s: -pred[s]) if s != buys[0] and holdings.get(s, 0) == 0][:2]
        buy_with_fallback(page, buys[0], backups, prices, holdings, rec, time_left, cfg)
        return rec
    if buys and time_left() > cfg.margin:
        site.select_stock(page, buys[0])
        cash = site.read_cash(page)
        each = cash // len(buys)
        for s in buys:
            if time_left() < cfg.margin:
                rec["errors"].append("시간 부족으로 매수 중단"); break
            qty = each // prices[s]["price"]
            if qty <= 0:
                continue
            try:
                n = site.place_order(page, s, "매수", qty)
                holdings[s] = holdings.get(s, 0) + n
                rec["trades"].append({"side": "매수", "stock": s, "qty": n, "price": prices[s]["price"]})
                log(f"  매수 {s} {n}주")
            except Exception as e:
                rec["errors"].append(f"매수 {s}: {e}")
                log(f"  매수 실패 {s}: {e}")
    return rec


STUCK_SNAPSHOT_SEC = 15   # 분기 표시는 있는데 시작 조건이 안 맞는 상태가 이만큼 이어지면 화면을 저장한다


def loop_until_final(page, model, cfg, record, save, status):
    """반응형 진행 루프. 0.5초마다 화면을 보고 지금 할 수 있는 일을 한다.

    - 대본(1분기 → 전환 창 → 2분기 …)을 가정하지 않는다.
    - 덮는 창은 이름을 몰라도 치운다(site.dismiss_popups).
    - 분기 표시가 아직 처리하지 않은 값이고 `다음 분기로`가 눌리면 새 분기로 보고 거래 → 마감한다.
    - 무엇이 실패해도 루프는 멈추지 않는다. 모르는 상태가 이어지면 화면 캡처·HTML을 남긴다.
    - 터미널 Enter: 지금 분기를 강제로 시작한다.
    """
    holdings, done = {}, set()
    overlay_since, overlay_warned = {}, {}
    force = FORCE

    def read_cmds():
        while True:
            try:
                line = input().strip().lower()
            except EOFError:
                return
            CMDS.put(line)
            force.set()
    if not cfg.confirm:
        threading.Thread(target=read_cmds, daemon=True).start()
        log(HELP)
    paused = False

    last_report = 0.0
    stuck_since, stuck_label, snaps = None, None, 0
    stamp = Path(str(LOG_FILE)).stem if LOG_FILE else datetime.now().strftime("%Y%m%d-%H%M%S")
    while True:
        try:
            if page.is_closed():
                log("브라우저가 닫혔다. 종료한다.")
                return
            if site.is_final(page):
                return
            forced = False
            while not CMDS.empty():
                c = CMDS.get()
                force.clear()
                lbl = site.safe_label(page)
                if c == "":
                    forced, paused = True, False
                    log("  [명령] 시작 → 지금 분기를 강제로 시작한다")
                elif c == "s":
                    snaps += 1
                    stem = RUNS_DIR / f"{stamp}-snap{snaps}"
                    site.snapshot(page, stem)
                    log(f"  [명령] 상태: {site.describe_state(page)} | 처리한 분기={sorted(done)} | 멈춤={paused} | 캡처={stem.name}.png")
                elif c == "p":
                    paused = True
                    log("  [명령] 멈춤 → 봇이 손을 뗐다. 직접 조작하세요. 다시 맡기려면 r")
                elif c == "r":
                    paused = False
                    log("  [명령] 재개 → 봇이 다시 이어받는다")
                elif c == "c":
                    log("  [명령] 마감 → `다음 분기로`를 누른다")
                    if close_quarter(page, lbl or "?", cfg, time.monotonic()):
                        PENDING_CLOSE.pop(lbl, None)
                    if lbl:
                        done.add(lbl)
                elif c == "q":
                    log("  [명령] 종료 → 봇을 끝낸다(브라우저는 Enter 뒤에 닫힌다)")
                    return
                elif c == "h":
                    log(HELP)
                else:
                    log(f"  알 수 없는 명령: {c!r} (h: 도움말)")
            if paused:
                page.wait_for_timeout(500)
                continue
            label = site.safe_label(page)
            if label:  # 게임이 시작된 뒤에만 창을 치운다(대기방에서는 아무것도 누르지 않는다)
                closed = site.dismiss_popups(page)
                if closed:
                    log("  창 치움: " + " / ".join(closed))
                    if site.is_final(page):
                        return
            if PENDING_CLOSE:
                retry_pending_close(page, label, cfg)
            ready = site.can_advance(page)
            # 대회: 분기 표시가 바뀌어도 순위표가 떠 있는 동안은 분기가 아직 시작 전이다(타이머 멈춤).
            # 덮는 창이 사라지면 시작한다. 단 모르는 창이 15초 넘게 남아 있으면 그냥 시작한다.
            if ready and label and label not in done:
                ovs = site.overlay_texts(page)
                if ovs:
                    if overlay_since.get(label) is None:
                        overlay_since[label] = time.monotonic()
                        log(f"  {label}: 덮는 창이 사라지길 기다린다 ({ovs[0][:30]})")
                    waited = time.monotonic() - overlay_since[label]
                    if waited < 15:
                        ready = False
                        # 화면 타이머가 이미 줄어들고 있으면 분기가 시작된 것이다 → 기다리지 않는다
                        if waited >= 1.5 and site.find_timer(page, gap_ms=1000) is not None:
                            log("  타이머가 줄어들기 시작했다 → 덮는 창이 있어도 시작한다")
                            ready = True
                    elif not overlay_warned.get(label):
                        overlay_warned[label] = True
                        log("  덮는 창이 15초 넘게 남아 있어 그대로 시작한다(막히면 Enter 또는 p)")
                else:
                    overlay_since[label] = None
            if forced and label in done:
                log(f"  {label}은 이미 처리했다. 마감이 안 됐다면 c를 입력하세요.")
                forced = False
            if (label and label not in done and ready) or forced:
                key = label or f"강제-{len(done) + 1}"
                run_quarter(page, key, model, cfg, holdings, record, save)
                done.add(key)
                stuck_since = None
                continue
            # 진단: 시작 조건이 안 맞는 상태가 이어지면 기록
            now = time.monotonic()
            if now - last_report >= 5:
                last_report = now
                log("  대기 중: " + site.describe_state(page))
            if label and label not in done and not ready:
                if stuck_label != label:
                    stuck_since, stuck_label = now, label
                elif now - stuck_since >= STUCK_SNAPSHOT_SEC and snaps < 10:
                    snaps += 1
                    stem = RUNS_DIR / f"{stamp}-snap{snaps}"
                    site.snapshot(page, stem)
                    log(f"  {label}이 {STUCK_SNAPSHOT_SEC}초째 시작 조건이 안 맞는다. 화면 저장: {stem.name}.png/.html")
                    stuck_since = now
            if status.get("rate_limited"):
                log("경고: 서버가 429를 돌려줬다. 추가 요청 없이 화면만 기다린다.")
                status["rate_limited"] = False
        except KeyboardInterrupt:
            log("  Ctrl+C는 무시한다(브라우저가 닫히면 재입장할 수 없다). 정말 끝내려면 q를 입력하세요.")
            continue
        except Exception as e:
            log(f"  루프 오류(계속 진행): {str(e).splitlines()[0][:200]}")
        try:
            page.wait_for_timeout(500)
        except KeyboardInterrupt:
            log("  Ctrl+C는 무시한다. 정말 끝내려면 q를 입력하세요.")
        except Exception:
            time.sleep(0.5)


def sync_holdings(page, holdings, rec, spare):
    """화면의 실제 보유 종목으로 봇의 기억을 맞춘다. 시간이 모자라거나 실패하면 기억을 그대로 쓴다."""
    if spare < 3:
        return
    try:
        names = site.read_held_names(page)
    except Exception as e:
        rec["errors"].append(f"보유 종목 읽기 실패(기억 사용): {str(e).splitlines()[0][:100]}")
        return
    if names is None:
        return
    gone = [s for s in holdings if s not in names]
    new = [s for s in names if s not in holdings]
    for s in gone:
        holdings.pop(s, None)
    for s in new:
        holdings[s] = 10 ** 9  # 수량은 주문 때 화면의 `전체 매도 (n주)`로 맞춘다
    if gone or new:
        log(f"  보유 종목을 화면 기준으로 맞춤: 없어진 {gone or '없음'}, 새로 보인 {new or '없음'}")
        rec["errors"].append(f"보유 불일치 보정: 없어진 {gone}, 새로 보인 {new}")


def buy_with_fallback(page, first, backups, prices, holdings, rec, time_left, cfg):
    """한 종목에 현금을 전부 넣는다. 실패하거나 0주면 다음 후보를 시도한다."""
    for s in [first] + backups:
        if time_left() < cfg.margin:
            rec["errors"].append("시간 부족으로 매수 중단"); return
        try:
            site.select_stock(page, s)
            cash = site.read_cash(page)
            qty = cash // prices[s]["price"]
            n = site.place_order(page, s, "매수", qty) if qty > 0 else 0
        except Exception as e:
            rec["errors"].append(f"매수 {s}: {e}")
            log(f"  매수 실패 {s}: {str(e).splitlines()[0][:120]}")
            continue
        if n > 0:
            holdings[s] = holdings.get(s, 0) + n
            rec["trades"].append({"side": "매수", "stock": s, "qty": n, "price": prices[s]["price"]})
            log(f"  매수 {s} {n}주" + ("" if s == first else f" (1위 {first} 대신)"))
            return
        log(f"  {s} 0주(현금 부족) → 다음 후보")


def learn_from(prev):
    """대회 중 학습: 끝난 분기의 기사와 실제 등락으로 본문 규칙 가중치를 고친다. 실패해도 봇은 계속 간다."""
    if ADAPTER is None or not prev or prev.get("learned"):
        return
    try:
        n = ADAPTER.observe(prev.get("articles"), prev.get("prices_before"), prev.get("prices_after"))
        prev["learned"] = True
        if n:
            log(f"  대회 중 학습: 지난 분기 관측 {n}개 → {ADAPTER.describe()}")
    except Exception as e:
        log(f"  대회 중 학습 실패(기본 규칙 유지): {str(e).splitlines()[0][:120]}")


def run_quarter(page, label, model, cfg, holdings, record, save):
    """한 분기: 거래(실패해도 됨) → 마감(반드시 시도)."""
    q_start = time.monotonic()
    log(f"{label} 시작")
    if cfg.time_limit is not None:  # 사람이 적어 준 제한시간을 그대로 쓴다(타이머 찾기 1초 절약)
        deadline = q_start + cfg.time_limit
    else:
        remain = site.find_timer(page)
        if remain is not None:
            deadline = time.monotonic() + remain
            if cfg.auto_margin:  # 안전 여유도 화면 타이머 기준(40%, 3~10초)으로 다시 잡는다
                cfg.margin = min(10.0, max(3.0, remain * 0.4))
            log(f"  화면 타이머: 남은 {remain}초 → 이 값으로 시간을 잰다(안전 여유 {cfg.margin:.0f}초)")
        else:
            deadline = q_start + 30
            log("  화면 타이머를 못 찾음 → 30초로 잰다")
    if record["quarters"] and record["quarters"][-1].get("prices_after") is None:
        try:
            record["quarters"][-1]["prices_after"] = site.read_prices(page)
        except Exception:
            pass
    learn_from(record["quarters"][-1] if record["quarters"] else None)
    try:
        rec = play_quarter(page, label, model, cfg, holdings, deadline)
    except Exception as e:  # 거래가 실패해도 마감은 한다
        log(f"  분기 처리 오류(마감은 진행): {str(e).splitlines()[0][:200]}")
        rec = {"label": label, "prices_before": None, "articles": [], "prices_after": None,
               "errors": [traceback.format_exc()]}
    record["quarters"].append(rec)
    save()
    if cfg.confirm:
        ask_confirm(deadline - time.monotonic() - cfg.margin)
    if not quarter_live(page):
        log("  화면을 덮은 창(순위표 등)이 있고 타이머가 멈춰 있다 → 분기 시작 전이라 지금 마감하면 서버가 받지 않는다. "
            "창이 사라지면 바로 마감한다")
        PENDING_CLOSE[label] = time.monotonic()
        return
    if not close_quarter(page, label, cfg, q_start):
        PENDING_CLOSE[label] = time.monotonic()


def quarter_live(page):
    """분기가 실제로 진행 중인가. 덮는 창이 없거나, 화면 타이머가 줄고 있거나, 타이머 글자가 없으면 True."""
    try:
        if not site.overlay_texts(page):
            return True
        return not site.timer_frozen(page)
    except Exception:
        return True


def retry_pending_close(page, label, cfg):
    """미뤄 둔 마감을 처리한다. 다른 분기로 넘어갔으면 버린다."""
    for k in [k for k in PENDING_CLOSE if k != label]:
        PENDING_CLOSE.pop(k, None)
    if label not in PENDING_CLOSE:
        return
    if not quarter_live(page):
        return
    log(f"  {label}: 덮는 창이 사라졌거나 타이머가 움직인다 → 미뤄 둔 마감을 한다")
    if close_quarter(page, label, cfg, time.monotonic()):
        PENDING_CLOSE.pop(label, None)


def close_quarter(page, label, cfg, q_start):
    """마감 버튼을 누른다. 가리는 창이 있으면 치우고 몇 번 다시 시도한다."""
    for attempt in range(5):
        try:
            site.dismiss_popups(page)
            if not site.can_advance(page):
                site.go_tab(page, "거래")
            is_last = site.advance_quarter(page, wait=False)
            info = site.LAST_ADVANCE
            log(f"  마감 버튼 발견: \"{info.get('text')}\" (점수 {info.get('score')})"
                + (f", 확인창 \"{info['confirm']}\"" if info.get("confirm") else "")
                + (f", 다른 후보 {info.get('others')}" if info.get("others") else ""))
            log(f"{label} 마감 ({time.monotonic() - q_start:.1f}초)"
                + (" → 다른 참가자/다음 분기 기다리는 중" if not is_last else ""))
            return True
        except Exception as e:
            log(f"  마감 시도 {attempt + 1} 실패: {str(e).splitlines()[0][:200]}")
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
            except Exception:
                pass
    log(f"  {label} 마감 실패. 화면에서 직접 `다음 분기로`를 눌러 주세요.")
    return False


def run(cfg):
    global LOG_FILE
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_FILE = RUNS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.log"
    games = analyzer.load_games()
    model = analyzer.fit(games) if games else analyzer.load_model()
    if games:
        analyzer.save_model(model)
    log(f"학습: 수집 {len(games)}판, 본문 틀 {len(model['template'])}개")
    text_rules.warm_up()  # 형태소 분석기를 분기 시작 전에 미리 불러 둔다
    log("본문 해석 규칙 준비 완료(처음 보는 기사용)")
    global ADAPTER
    ADAPTER = None if cfg.no_learn else online.Adapter()
    log("대회 중 학습: " + ("끔" if cfg.no_learn else "켬(분기가 끝날 때마다 본문 규칙 가중치를 고친다)"))

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    started = datetime.now()
    out_path = RUNS_DIR / f"{started:%Y%m%d-%H%M%S}.json"
    record = {"collected_at": started.isoformat(timespec="seconds"),
              "mode": "practice" if cfg.practice else "contest",
              "config": vars(cfg), "quarters": [], "final_result": None}

    def save():
        out_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    save()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=cfg.headless)
        page = browser.new_context(viewport={"width": 1400, "height": 900}).new_page()
        # 어떤 동작도 오래 멈추지 않게 한다(기본 30초 → 제한시간의 절반, 최대 5초)
        page.set_default_timeout(int(min(5.0, max(2.0, (cfg.time_limit or 30) / 2)) * 1000))
        status = {}
        site.watch_rate_limit(page, status)

        if cfg.practice:
            site.start_practice(page, cfg.practice)
        else:
            page.goto(site.BASE_URL + "/setup")
            log("브라우저 창에서 이름·대회 코드를 입력하고 참가하세요. 게임이 시작되면 봇이 이어받습니다.")

        loop_until_final(page, model, cfg, record, save, status)
        try:
            last = record["quarters"][-1]
            after = site.read_prices(page)
            if after != last.get("prices_before"):
                last["prices_after"] = after
        except Exception:
            pass
        try:
            record["final_result"] = site.read_final_result(page)
        except Exception:
            record["final_result"] = "(최종 결과 창을 읽지 못했다)"
        record["api_requests"] = status.get("api_requests", 0)
        save()
        log("게임 종료\n" + record["final_result"])
        log(f"기록 저장: {out_path.relative_to(ROOT)}")
        if not cfg.headless and not cfg.practice:
            log("Enter를 누르면 브라우저를 닫는다.")
            if cfg.confirm:
                input()
            else:
                FORCE.clear()
                while not CMDS.empty():
                    CMDS.get()
                FORCE.wait()
        browser.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="턴제 가상 주식 거래 봇")
    ap.add_argument("--url", default=None, help=site.URL_HELP)
    ap.add_argument("--practice", metavar="이름", help="연습 모드에 이 이름으로 자동 참가한다(테스트용)")
    ap.add_argument("--time-limit", type=float, default=None,
                    help="분기 제한시간(초). 안 주면 화면 타이머를 찾고, 못 찾으면 30초로 본다")
    ap.add_argument("--margin", type=float, default=None,
                    help="안전 여유(초). 기본은 제한시간의 40%%(최소 3초, 최대 10초)")
    ap.add_argument("--top-k", type=int, default=1, help="매수할 최대 종목 수 (기본 1: 예상 1위 한 종목에 전부 건다)")
    ap.add_argument("--min-score", type=float, default=15.0, help="매수 기준 예상 등락률%% (기본 15)")
    ap.add_argument("--keep-cash", action="store_true", help="기준을 넘는 종목이 없으면 현금으로 둔다(기본은 항상 투자)")
    ap.add_argument("--text-only", action="store_true", help="(테스트용) 영향 표를 쓰지 않고 본문 규칙만으로 판단한다")
    ap.add_argument("--no-learn", action="store_true", help="대회 중 학습을 끈다(본문 규칙 가중치 고정)")
    ap.add_argument("--confirm", action="store_true", help="마감 전 사람 확인을 기다린다(F9)")
    ap.add_argument("--headless", action="store_true", help="브라우저 창 없이 실행(연습 테스트 전용)")
    cfg = ap.parse_args(argv)
    if not site.set_base_url(cfg.url):
        ap.error("게임 사이트 주소가 없다. --url 옵션이나 환경변수 STOCK_GAME_URL로 알려 준다")
    if cfg.headless and not cfg.practice:
        ap.error("--headless는 --practice와 함께만 쓸 수 있다")
    cfg.auto_margin = cfg.margin is None
    if cfg.margin is None:
        cfg.margin = min(10.0, max(3.0, (cfg.time_limit or 30) * 0.4))
    run(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
