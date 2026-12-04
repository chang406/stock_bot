"""대회 팝업 훈련: 연습 모드에 대회 모드 같은 가짜 창을 띄워 봇이 버티는지 본다.

- 분기 시작 때: 이름 모를 공지 창(`확인` 버튼)
- 마감 직후: `n분기 종료, 순위` 창(순위 목록이 `거래 시작` 버튼을 가림) + 그 위에 `제한시간 초과` 경고창(`계속 진행`)
실행: .venv\\Scripts\\python -m collector.popup_drill [--headed] [--rename "분기 종료하기"]
  --rename: `다음 분기로` 버튼 글자를 계속 다른 이름으로 바꿔, 버튼을 이름 대신 점수로 찾는지 시험한다.
"""
import sys

from bot import main as botmain
from bot import site

INJECT_JS = """
([kind, q]) => {
  const wrap = document.createElement('div');
  wrap.className = 'fixed inset-0';
  wrap.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:' + (kind === 'alert' ? 80 : 70);
  const box = document.createElement('div');
  box.style.cssText = 'background:#fff;padding:20px;min-width:300px;position:relative';
  if (kind === 'notice') {
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', '진행자 공지');
    box.innerHTML = '<p>진행자 공지: 곧 다음 분기가 시작됩니다.</p><button>확인</button>';
  } else if (kind === 'rank') {
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', q + '분기 종료, 순위');
    box.innerHTML = '<button>' + (q + 1) + '분기 거래 시작</button>' +
      '<div style="position:absolute;inset:0;background:#eee">' +
      ['임지연','김철수','박영희'].map(n => '<div><span>' + n + '</span></div>').join('') + '</div>';
  } else if (kind === 'rank_real') {
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', q + '분기 종료, 순위');
    box.innerHTML = '<p>' + q + '분기까지의 변화</p><div><span>임지연</span></div>';
    setTimeout(() => wrap.remove(), 5000);
  } else if (kind === 'stuck') {
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', '안 닫히는 안내');
    box.innerHTML = '<p>눌러도 안 닫히는 창</p><button>확인</button><button>참가 취소</button>';
    wrap.style.pointerEvents = 'none'; wrap.style.zIndex = 1; wrap.style.background = 'transparent';
    wrap.appendChild(box); document.body.appendChild(wrap); return;
  } else {
    box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-label', '제한시간 초과');
    box.innerHTML = '<p>페널티는 분기마다 한 번만 적용됩니다. 이번 분기를 계속 진행할 수 있습니다.</p><button>계속 진행</button>';
  }
  box.querySelectorAll('button').forEach(b => b.addEventListener('click', () => wrap.remove()));
  wrap.appendChild(box);
  document.body.appendChild(wrap);
}
"""

TIMER_JS = """
(start) => {
  let el = document.getElementById('fake-timer');
  if (!el) { el = document.createElement('span'); el.id = 'fake-timer';
    el.style.cssText = 'position:fixed;top:4px;left:4px;z-index:5'; document.body.appendChild(el); }
  clearInterval(window.__ft); let t = start;
  const f = () => { el.textContent = Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0'); t--; };
  f(); window.__ft = setInterval(f, 1000);
}
"""

RENAME_JS = """
(newText) => {
  // 사이트가 다시 그려도 계속 바꾼다: `다음 분기로` 버튼 글자를 다른 이름으로
  clearInterval(window.__rn);
  window.__rn = setInterval(() => {
    document.querySelectorAll('button').forEach(b => {
      if (b.innerText.trim() === '다음 분기로') b.textContent = newText;
    });
  }, 100);
}
"""

injected = {"notice": 0, "rank": 0, "alert": 0}


def main():
    rename = sys.argv[sys.argv.index("--rename") + 1] if "--rename" in sys.argv else None
    orig_run_quarter = botmain.run_quarter
    orig_advance = site.advance_quarter

    def run_quarter(page, label, *a, **k):
        if rename:
            page.evaluate(RENAME_JS, rename)
        page.evaluate(TIMER_JS, 40)  # 가짜 남은 시간 표시(40초부터 줄어듦)
        page.evaluate(INJECT_JS, ["notice", 0]); injected["notice"] += 1
        if injected["notice"] == 1:
            page.evaluate(INJECT_JS, ["stuck", 0])  # 끝까지 안 닫히는 창(연타 방지 시험)
        return orig_run_quarter(page, label, *a, **k)

    def advance(page, wait=True):
        is_last = orig_advance(page, wait)
        if not is_last:
            q = len([1 for _ in range(injected["rank"])]) + 1
            page.evaluate(INJECT_JS, ["rank" if q % 2 else "rank_real", q]); injected["rank"] += 1
            page.evaluate(INJECT_JS, ["alert", q]); injected["alert"] += 1
        return is_last

    botmain.run_quarter = run_quarter
    site.advance_quarter = advance
    args = ["--practice", "팝업훈련"] + ([] if "--headed" in sys.argv else ["--headless"])
    botmain.main(args)
    print("주입한 가짜 창:", injected)


if __name__ == "__main__":
    main()
