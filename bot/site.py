"""게임 사이트 화면 조작 함수.

수집기(collector/collect.py)와 대회용 봇(bot/main.py)이 같이 쓴다.
선택자와 화면 흐름은 SPEC.md 3절을 따른다.
"""
import os
import re
from pathlib import Path

# 게임 사이트 주소는 코드에 넣지 않는다. 실행 옵션 --url 또는 환경변수 STOCK_GAME_URL로 받는다.
BASE_URL = os.environ.get("STOCK_GAME_URL", "").rstrip("/")
URL_HELP = "게임 사이트 주소. 안 주면 환경변수 STOCK_GAME_URL을 쓴다 (예: --url https://example.com)"


def set_base_url(url):
    """--url 옵션 값으로 주소를 정한다. 값이 없으면 환경변수 값을 그대로 둔다. 최종 주소를 돌려준다."""
    global BASE_URL
    if url:
        BASE_URL = url.rstrip("/")
    return BASE_URL
SECTORS = ("기술", "교육", "금융", "물류", "게임")


class RateLimitError(RuntimeError):
    """서버가 429(too_many_requests)를 돌려줬다."""


def watch_rate_limit(page, status):
    """서버 응답을 지켜보다 429가 오면 status["rate_limited"]를 True로 바꾼다."""
    def on_response(resp):
        if "/api/" in resp.url:
            status["api_requests"] = status.get("api_requests", 0) + 1
            if resp.status == 429:
                status["rate_limited"] = True
    page.on("response", on_response)


def check_rate_limit(status):
    if status.get("rate_limited"):
        raise RateLimitError("서버가 429(too_many_requests)를 돌려줬다")


def start_practice(page, name):
    """/setup에서 이름 입력 → 연습 선택 → 시작한다."""
    page.goto(BASE_URL + "/setup")
    page.wait_for_load_state("networkidle")
    page.get_by_placeholder("홍길동").fill(name)
    page.locator("select").select_option("practice")
    page.get_by_role("button", name="시작").click()
    page.wait_for_url(BASE_URL + "/", timeout=15000)
    page.get_by_text(re.compile(r"YEAR \d+ Q\d+")).first.wait_for(timeout=15000)


def read_quarter_label(page):
    """상단의 `YEAR 1 Q1` 형식 텍스트를 읽는다."""
    loc = page.get_by_text(re.compile(r"^YEAR \d+ Q\d+$"))
    if loc.count():
        return loc.first.inner_text().strip()
    # 대회 화면에서 표시 형식이 다를 때를 대비해 본문 전체에서 찾는다
    m = re.search(r"YEAR\s*(\d+)\s*Q\s*(\d+)", page.locator("body").inner_text(), re.I)
    if not m:
        raise ValueError("분기 표시를 찾지 못했다")
    return f"YEAR {m.group(1)} Q{m.group(2)}"


# ---- 모르는 창 치우기 (대회 모드 대비, 반응형) ----
# 이름을 몰라도 화면을 덮는 창이면 치운다. 단, 돈이 움직이는 버튼(실행·진행하기·마감하기·매수·매도)과
# 최종 결과 창은 건드리지 않는다. 그런 확인창이 남아 있으면 `취소`를 누른다.
import json as _json

PROFILE_PATH = Path(__file__).resolve().parent / "ui_profile.json"
LEARNED_PATH = Path(__file__).resolve().parent.parent / "data" / "ui_learned.json"


def load_profile():
    """화면 요소 찾기 규칙(bot/ui_profile.json). 버전이 바뀌면 이 파일만 고친다."""
    return _json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


PROFILE = load_profile()


def _load_learned():
    try:
        return _json.loads(LEARNED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_learned(key, value):
    d = _load_learned()
    if d.get(key) == value:
        return
    d[key] = value
    try:
        LEARNED_PATH.parent.mkdir(parents=True, exist_ok=True)
        LEARNED_PATH.write_text(_json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


_OVERLAY_JS = """
({skip, prof, dry}) => {
  skip = skip || [];
  const has = (s, words) => { s = (s || '').toLowerCase(); return words.some(w => s.includes(w.toLowerCase())); };
  const vis = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const cand = Array.from(document.querySelectorAll('[role=dialog], [role=alertdialog], div.fixed.inset-0'))
    .filter(vis);
  // 바깥 껍데기와 안쪽 대화창이 겹치면 가장 안쪽(버튼을 가진 가장 작은 것)만 남긴다
  const overlays = cand.filter(el => !cand.some(o => o !== el && el.contains(o) && o.querySelector('button')));
  const text = el => (el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '').slice(0, 80);
  const z = el => parseInt(getComputedStyle(el.closest('.fixed') || el).zIndex) || 0;
  overlays.sort((a, b) => z(b) - z(a) || (b.getAttribute('role') === 'alertdialog') - (a.getAttribute('role') === 'alertdialog'));
  const never = prof.never_press.concat(prof.overlay.also_never);
  const out = [];
  for (const o of overlays) {
    const t = text(o).replace(/\s+/g, ' ').trim();
    if (skip.includes(t.slice(0, 60))) { out.push({kind: 'skipped', text: t}); continue; }
    if (has(t, prof.overlay.final_words)) { out.push({kind: 'final', text: t}); continue; }
    const btns = Array.from(o.querySelectorAll('button')).filter(b => !b.disabled && vis(b));
    const label = b => (b.innerText || b.getAttribute('aria-label') || '').trim();
    const safe = btns.filter(b => !has(label(b), never));
    // `취소`는 봇이 연 주문·분기 진행 확인창에서만 누른다(다른 곳의 취소는 참가 취소일 수 있다)
    const order = prof.overlay.press_order.map(w => [w]);
    if (has(t, prof.overlay.cancel_only_in)) order.push(['취소']);
    let pick = null;
    for (const ws of order) { pick = safe.find(b => has(label(b), ws)); if (pick) break; }
    out.push({kind: 'overlay', text: t, button: pick ? label(pick) : null});
    if (pick && !dry) { pick.click(); return out; }   // 한 번에 하나씩 치운다
  }
  return out;
}
"""


def _overlay_info(page, dry=True, skip=None):
    return page.evaluate(_OVERLAY_JS, {"skip": skip or [], "prof": PROFILE, "dry": dry})


_CLICKS = {}          # 창 문구 → 최근 누른 시각들 (연타 방지)
CLICK_LIMIT = 3       # 같은 창을 30초 안에 3번 눌러도 안 닫히면 더 누르지 않는다


def _skip_list():
    import time as _t
    now = _t.monotonic()
    out = []
    for k, ts in list(_CLICKS.items()):
        ts[:] = [x for x in ts if now - x < 30]
        if len(ts) >= CLICK_LIMIT:
            out.append(k)
    return out


def clear_overlays(page):
    """화면을 덮는 창을 하나 치운다. 돌려주는 값: (치웠는지, 상태 설명 목록).

    가려진 버튼도 누를 수 있게 JS로 직접 누른다. 누를 버튼이 없으면 Esc를 한 번 눌러 본다.
    같은 창을 30초 안에 3번 눌러도 안 닫히면 그 창은 더 건드리지 않는다(연타 방지).
    """
    import time as _t
    try:
        info = _overlay_info(page, dry=False, skip=_skip_list())
    except Exception:
        return False, []
    for i in info:
        if i["kind"] == "overlay" and i.get("button"):
            _CLICKS.setdefault(i["text"][:60], []).append(_t.monotonic())
    clicked = any(i.get("button") for i in info if i["kind"] == "overlay")
    if not clicked and any(i["kind"] == "overlay" for i in info):
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    return clicked, info


def dismiss_popups(page):
    """화면을 덮는 창을 최대 5개까지 치운다. 치운 내용(문구 → 누른 버튼) 목록을 돌려준다."""
    done = []
    for _ in range(5):
        clicked, info = clear_overlays(page)
        if not clicked:
            break
        done += [f"{i['text'][:30]} → {i['button']}" for i in info if i.get("button")]
        try:
            page.wait_for_timeout(250)
        except Exception:
            break
    return done


def overlay_texts(page):
    """지금 화면을 덮고 있는 창의 문구 목록(최종 결과 창 제외)."""
    try:
        info = _overlay_info(page)
        return [i["text"] for i in info if i["kind"] in ("overlay", "skipped")]
    except Exception:
        return []


def has_popup(page):
    try:
        return any(i["kind"] == "overlay" for i in _overlay_info(page))
    except Exception:
        return False


def close_transition_modal(page, timeout=10000):
    """분기 전환 후 뜨는 `분기 전환 완료` 창의 `거래 시작 →` 버튼을 누른다."""
    if has_popup(page):
        dismiss_popups(page)
        return
    btn = page.locator("div.fixed.inset-0").get_by_role("button", name=re.compile("거래 시작"))
    btn.wait_for(timeout=timeout)
    _click(btn)
    btn.wait_for(state="detached", timeout=timeout)


def _click(loc, timeout=1000):
    """누른다. 화면을 덮은 창이 클릭을 가로채면(대회 순위 창 등) 기다리지 않고 요소를 스크립트로 직접 누른다.

    2026-12-04 훈련: 덮는 창이 `뉴스` 탭 클릭을 가로채 5초를 기다리다 한 분기 거래를 통째로 놓쳤다.
    """
    loc = loc.first
    loc.wait_for(state="attached", timeout=5000)
    on_top = loc.evaluate("""e => { const r = e.getBoundingClientRect();
        const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return !!t && (t === e || e.contains(t)); }""")
    if not on_top:  # 다른 창이 덮고 있거나 화면 밖이면 기다리지 않고 바로 누른다
        loc.evaluate("e => e.click()")
        return
    try:
        loc.click(timeout=timeout)
    except Exception:
        loc.evaluate("e => e.click()")


def go_tab(page, name):
    """상단 탭(홈/거래/뉴스)으로 이동한다."""
    _click(page.get_by_role("link", name=name, exact=True))


def ensure_trade_all(page):
    """거래 화면으로 가서 시세표 필터를 `전체`로 맞추고 15종목이 그려질 때까지 기다린다.

    보유 종목이 있으면 필터 기본값이 `보유 종목`이라 15종목이 다 안 보인다.
    """
    if not page.url.rstrip("/").endswith("/trade"):
        go_tab(page, "거래")
        page.wait_for_url("**/trade")
    flt = page.locator('select[aria-label="종목 필터"]')
    flt.wait_for(timeout=10000)
    if flt.input_value() != "전체":
        flt.select_option("전체")
    page.locator("aside button[aria-pressed]").nth(14).wait_for(timeout=10000)


def read_held_names(page):
    """시세표 필터를 `보유 종목`으로 바꿔 실제로 가진 종목 이름을 읽고, 필터를 `전체`로 되돌린다.

    사람이 직접 거래했거나 주문이 일부 실패해도 봇의 기억 대신 화면 기준으로 판단하기 위해 쓴다.
    필터에 `보유`가 들어간 항목이 없으면 None(모름)을 돌려준다.
    """
    ensure_trade_all(page)
    flt = page.locator('select[aria-label="종목 필터"]')
    opts = flt.evaluate("s => Array.from(s.options).map(o => [o.value, o.text])")
    held = next((v for v, t in opts if "보유" in t), None)
    if held is None:
        return None
    try:
        flt.select_option(held)
        page.wait_for_timeout(300)
        names = page.evaluate("() => Array.from(document.querySelectorAll('aside button[aria-pressed]'))"
                              ".map(b => b.querySelector(':scope > span').childNodes[0].textContent.trim())")
    finally:
        flt.select_option("전체")
    return names


def _parse_price_rows(rows):
    prices = {}
    for r in rows:
        name, sector = r["name"].strip(), r["sector"].strip()
        price = int(r["price"].replace(",", ""))
        chg = r["change"].strip()
        sign = -1 if chg.startswith("▼") else 1
        num = re.sub(r"[^\d.]", "", chg)
        change_pct = sign * float(num) if num else 0.0
        prices[name] = {"sector": sector, "price": price, "change_pct": change_pct}
    return prices


_PRICE_JS = """
() => Array.from(document.querySelectorAll('aside button[aria-pressed]')).map(b => {
  const spans = b.querySelectorAll(':scope > span');
  const nameSpan = spans[0];
  const sector = nameSpan.querySelector('span') ? nameSpan.querySelector('span').innerText : '';
  const name = nameSpan.childNodes[0].textContent;
  return {name, sector, price: spans[1].innerText, change: spans[2].innerText};
})
"""


def read_prices(page):
    """거래 화면 시세표에서 15종목의 이름·섹터·현재가·등락률을 읽는다.

    거래 화면이 아니면 거래 탭으로 이동한다. 최종 결과 창이 떠 있어도 뒤의 시세표를 읽는다.
    """
    ensure_trade_all(page)
    return _parse_price_rows(page.evaluate(_PRICE_JS))


_CARDS_JS = """
() => Array.from(document.querySelectorAll('button:has(h2)')).map(b => {
  const ps = b.querySelectorAll(':scope > p');
  const head = ps[0].querySelectorAll('span');
  return {sector: head[0].innerText, date: head[1].innerText,
          title: b.querySelector('h2').innerText,
          summary: ps[1] ? ps[1].innerText : '',
          reporter: ps[ps.length - 1].innerText};
})
"""

_BODY_JS = """
() => Array.from(document.querySelectorAll('main p.whitespace-pre-line')).map(p => p.innerText.trim()).join('\\n')
"""


def read_news(page):
    """뉴스 목록에서 카드 8장을 읽고, 카드를 하나씩 눌러 본문을 읽은 뒤 목록으로 돌아온다."""
    if not page.url.rstrip("/").endswith("/news"):
        go_tab(page, "뉴스")
        page.wait_for_url("**/news")
    cards = page.locator("button:has(h2)")
    cards.nth(7).wait_for(timeout=10000)
    infos = page.evaluate(_CARDS_JS)
    articles = []
    for i, info in enumerate(infos):
        _click(cards.nth(i))
        page.wait_for_url(re.compile(r"/news/Y\d+Q\d+-\d+$"))
        page.locator("main p.whitespace-pre-line").first.wait_for(timeout=10000)
        url = "/" + page.url.split("/", 3)[3]
        body = page.evaluate(_BODY_JS)
        articles.append({"index": i, "url": url, **info, "body": body})
        _click(page.get_by_text("뉴스 목록으로 돌아가기"))
        page.wait_for_url("**/news")
        cards.nth(7).wait_for(timeout=10000)
    return articles


_FIND_BTN_JS = """
({prof, kind, learned}) => {
  const has = (s, words) => { s = (s || '').toLowerCase(); return words.some(w => s.includes(w.toLowerCase())); };
  const vis = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const label = b => (b.innerText || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
  const inOverlay = b => !!b.closest('[role=dialog], [role=alertdialog], div.fixed.inset-0');
  document.querySelectorAll('[data-bot-pick]').forEach(e => e.removeAttribute('data-bot-pick'));
  const cfg = prof[kind];
  const never = prof.never_press.concat(cfg.never || []);
  let btns = Array.from(document.querySelectorAll('button')).filter(b => !b.disabled && vis(b) && label(b));
  btns = btns.filter(b => kind === 'confirm' ? inOverlay(b) : !inOverlay(b));
  // 분기 표시 위치(가까운 버튼에 가산점)
  let lab = null;
  for (const el of document.querySelectorAll('body *')) {
    if (el.children.length === 0 && /YEAR\s*\d+\s*Q\s*\d+/i.test(el.textContent || '') && vis(el)) { lab = el.getBoundingClientRect(); break; }
  }
  const scored = [];
  for (const b of btns) {
    const t = label(b);
    if (has(t, never)) continue;
    let kw = 0;
    for (const [w, sc] of Object.entries(cfg.keywords)) if (t.toLowerCase().includes(w.toLowerCase())) kw += sc;
    const isLearned = learned && t === learned;
    const minKw = kind === 'advance' ? cfg.min_keyword_score : 2;
    if (kw < minKw && !isLearned) continue;
    let score = kw + (isLearned ? 2 : 0);
    if (kind === 'advance') {
      const r = b.getBoundingClientRect();
      if (r.top < 150) score += cfg.bonus_top_area;
      if (lab && Math.abs((r.top + r.bottom) / 2 - (lab.top + lab.bottom) / 2) < 60) score += cfg.bonus_near_label;
      const m = getComputedStyle(b).backgroundColor.match(/\d+/g);
      if (m && m.length >= 3 && (m.length < 4 || +m[3] > 0) && (0.299 * m[0] + 0.587 * m[1] + 0.114 * m[2]) < 80) score += cfg.bonus_primary_style;
    }
    scored.push({b, t, score});
  }
  scored.sort((x, y) => y.score - x.score);
  if (!scored.length) return null;
  scored[0].b.setAttribute('data-bot-pick', kind);
  return {text: scored[0].t, score: scored[0].score, others: scored.slice(1, 3).map(x => x.t + '(' + x.score + ')')};
}
"""

LAST_ADVANCE = {}   # 마지막으로 누른 마감 버튼 정보(로그용)


def find_button(page, kind="advance"):
    """`advance`(분기 마감 버튼) 또는 `confirm`(확인창 버튼)을 점수로 찾는다. 찾으면 정보 dict, 없으면 None.

    찾은 버튼에는 data-bot-pick 속성을 붙여 둔다(page.locator('[data-bot-pick=...]')로 누른다).
    """
    try:
        return page.evaluate(_FIND_BTN_JS, {"prof": PROFILE, "kind": kind, "learned": _load_learned().get(kind)})
    except Exception:
        return None


def _press(page, kind):
    _click(page.locator(f'[data-bot-pick="{kind}"]'))


def advance_quarter(page, wait=True):
    """분기 마감 버튼을 찾아 누르고, 확인창이 뜨면 확인 버튼도 누른 뒤, 화면이 실제로 바뀌었는지 확인한다.

    버튼은 글자 하나가 아니라 점수로 찾는다(bot/ui_profile.json). 마지막 분기였으면 True를 돌려준다.
    화면이 바뀌지 않으면 RuntimeError를 낸다(다른 버튼을 대신 누르지 않는다).
    """
    import time as _t
    dismiss_popups(page)
    info = find_button(page, "advance")
    if not info:
        raise RuntimeError("마감 버튼을 찾지 못했다(점수 기준 미달)")
    LAST_ADVANCE.clear(); LAST_ADVANCE.update(info)
    is_last = any(w in info["text"] for w in PROFILE["advance"]["last_words"])
    before = safe_label(page)
    before_ovs = set(overlay_texts(page))
    _press(page, "advance")
    # 확인창이 뜨면 누르고, 화면이 바뀌었는지 본다(최대 3초)
    end = _t.monotonic() + 3
    confirmed, changed = False, False
    while _t.monotonic() < end:
        page.wait_for_timeout(150)
        if not confirmed:
            c = find_button(page, "confirm")
            if c:
                _press(page, "confirm")
                confirmed = True
                LAST_ADVANCE["confirm"] = c["text"]
                continue
        # 성공 = 최종 결과, 분기 표시 변경, 마감 버튼 사라짐, 또는 누른 뒤 "새" 창이 뜸.
        # 누르기 전부터 떠 있던 창(대회 순위표)은 성공 근거가 아니다(2026-12-04 60초 판: 순위표 때문에
        # 서버가 받지 않은 마감을 성공으로 기록해 시간 초과 페널티 3회).
        if (is_final(page) or safe_label(page) != before or not find_button(page, "advance")
                or (set(overlay_texts(page)) - before_ovs - {""} and confirmed)):
            changed = True
            break
    if not changed:
        raise RuntimeError(f"`{info['text']}`를 눌렀지만 화면이 바뀌지 않았다")
    if not is_last:  # 마지막 분기 버튼 이름은 평소 이름과 달라서 기억하지 않는다
        _save_learned("advance", info["text"])
    if not wait:
        return is_last
    if is_last:
        page.get_by_text("게임 종료").wait_for(timeout=15000)
    else:
        page.locator("div.fixed.inset-0").get_by_role("button", name=re.compile("거래 시작")).wait_for(timeout=15000)
    return is_last


def read_final_result(page):
    """최종 결과 창의 텍스트를 읽는다."""
    modal = page.locator("div.fixed.inset-0").filter(has_text="게임 종료")
    return modal.inner_text()


# ---- 거래 (task5 중간 평가용으로 먼저 추가) ----

def _row_index(page, name):
    names = page.evaluate("() => Array.from(document.querySelectorAll('aside button[aria-pressed]'))"
                          ".map(b => b.querySelector(':scope > span').childNodes[0].textContent.trim())")
    return names.index(name)


def _order_form(page):
    return page.locator("aside").filter(has=page.get_by_role("heading", name="주문서"))


def select_stock(page, name):
    """시세표에서 종목을 고른다(거래 화면, 필터 `전체` 기준)."""
    ensure_trade_all(page)
    row = page.locator("aside button[aria-pressed]").nth(_row_index(page, name))
    _click(row)
    page.wait_for_function(
        "(n) => { const b = Array.from(document.querySelectorAll('aside button[aria-pressed=\"true\"]'));"
        " return b.length && b[0].querySelector(':scope > span').childNodes[0].textContent.trim() === n; }",
        arg=name, timeout=5000)


def read_cash(page):
    """주문서의 `보유 현금`을 읽는다."""
    form = _order_form(page)
    _click(form.get_by_role("tab", name="매수", exact=True))
    txt = form.get_by_text("보유 현금", exact=True).locator("xpath=..").inner_text()
    return int(re.sub(r"[^\d]", "", txt.split("현금", 1)[1]) or 0)


def read_max_qty(page, side):
    """종목을 고른 상태에서 `매수`/`매도` 탭의 `최대 n주`를 읽는다."""
    form = _order_form(page)
    _click(form.get_by_role("tab", name=side, exact=True))
    # 매수 탭: `최대 n주`, 매도 탭: `전체 매도 (n주)` (매도 가능 수량)
    pat = r"^최대 [\d,]+주$" if side == "매수" else r"^전체 매도 \([\d,]+주\)$"
    btn = form.get_by_role("button", name=re.compile(pat))
    if not btn.count():
        return 0
    return int(re.sub(r"[^\d]", "", btn.first.inner_text()))


def place_order(page, name, side, qty):
    """종목 `name`을 `side`(`매수`/`매도`)로 `qty`주 주문하고 확인창까지 누른다. 실제 수량을 돌려준다."""
    select_stock(page, name)
    max_qty = read_max_qty(page, side)
    qty = min(int(qty), max_qty)
    if qty <= 0:
        return 0
    form = _order_form(page)
    form.get_by_placeholder("수량").fill(str(qty))
    _click(form.get_by_role("button", name=side, exact=True))
    modal = page.locator("div.fixed.inset-0")
    confirm = modal.get_by_role("button", name=re.compile(f"{side}.*실행|실행")).first
    confirm.wait_for(timeout=5000)
    _click(confirm)
    # 다른 창이 남아 있어도 되도록, 확인 버튼이 사라지는 것만 기다린다
    confirm.wait_for(state="detached", timeout=5000)
    return qty


# ---- 대회 진행 감지 (반응형) ----

# 분기 마감 버튼은 글자 하나로 정하지 않는다. 연습은 `다음 분기로`, 대회는 `이번 분기 마감`이었다(2026-12-04).
# find_button(page, "advance")이 bot/ui_profile.json의 규칙으로 점수를 매겨 찾는다.


def is_final(page):
    try:
        return bool(page.locator('[aria-label="최종 결과"]').count() or page.get_by_text("게임 종료").count())
    except Exception:
        return False


def safe_label(page):
    try:
        return read_quarter_label(page)
    except Exception:
        return None


def can_advance(page):
    """분기 마감 버튼(점수로 찾음)이 있고 눌리는 상태인가(덮는 창은 따지지 않는다)."""
    return find_button(page, "advance") is not None


def describe_state(page):
    """진단용: 봇이 보는 화면 상태를 한 줄로 돌려준다."""
    try:
        try:
            info = _overlay_info(page)
        except Exception:
            info = []
        ov = "; ".join(f"{i['text'][:40]}[{i.get('button')}]" for i in info) or "없음"
        return (f"주소={page.url} 분기표시={safe_label(page)} 마감버튼={'눌림' if can_advance(page) else '안눌림/없음'} "
                f"덮는창={ov}")
    except Exception as e:
        return f"상태 읽기 실패: {e}"


def snapshot(page, path_stem):
    """모르는 상태를 나중에 분석하려고 화면 캡처와 HTML을 저장한다."""
    try:
        page.screenshot(path=str(path_stem) + ".png", full_page=True)
    except Exception:
        pass
    try:
        Path(str(path_stem) + ".html").write_text(page.content(), encoding="utf-8")
    except Exception:
        pass


_TIMER_JS = """
() => {
  // 화면에서 남은 시간처럼 보이는 글자를 모은다: `0:45`, `00:45`, `45초`, `남은 시간 45`
  const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n, i = 0;
  while ((n = walker.nextNode())) {
    const t = n.textContent.trim();
    if (!t || t.length > 20) continue;
    const el = n.parentElement;
    if (!el || el.closest('main article, [role=dialog] ul')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    let sec = null, m;
    if ((m = t.match(/^(\d{1,2}):(\d{2})$/))) sec = (+m[1]) * 60 + (+m[2]);
    else if ((m = t.match(/^(?:남은\s*시간\s*)?(\d{1,4})\s*초$/))) sec = +m[1];
    if (sec !== null && sec <= 3600) out.push({key: (i++) + ':' + el.tagName + ':' + Math.round(r.x) + ',' + Math.round(r.y), sec});
  }
  return out;
}
"""


def _timer_candidates(page):
    try:
        return {c["key"].split(":", 1)[1]: c["sec"] for c in page.evaluate(_TIMER_JS)}
    except Exception:
        return {}


def timer_frozen(page, gap_ms=1000):
    """화면에 시간처럼 보이는 글자가 있는데 하나도 줄지 않으면 True(분기가 아직 시작 전).

    대회는 순위표가 떠 있는 동안 타이머가 `01:00`에서 멈춰 있고, 이때 누른 마감은 서버가 받지 않았다.
    시간 글자가 아예 없으면(연습 모드) False다.
    """
    a = _timer_candidates(page)
    if not a:
        return False
    page.wait_for_timeout(gap_ms)
    b = _timer_candidates(page)
    return not any(k in b and 0 < a[k] - b[k] <= 3 for k in a)


def find_timer(page, gap_ms=1100):
    """화면의 남은 시간(초)을 찾는다. 1.1초 간격으로 두 번 읽어 실제로 줄어든 것만 인정한다. 없으면 None."""
    a = _timer_candidates(page)
    if not a:
        return None
    page.wait_for_timeout(gap_ms)
    b = _timer_candidates(page)
    ticking = [b[k] for k in a if k in b and 0 < a[k] - b[k] <= 3]
    return min(ticking) if ticking else None


def game_state(page):
    """(수집기 호환) 'final' / 'popup' / 'ready' / 'wait'."""
    if is_final(page):
        return "final"
    if has_popup(page):
        return "popup"
    return "ready" if can_advance(page) else "wait"
