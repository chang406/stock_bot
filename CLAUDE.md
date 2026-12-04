# 프로젝트 개요
- 수업에서 SDD(명세 주도 개발)로 모의 주식 투자 봇을 만든다.
- 턴제 가상 주식 게임 사이트에서 분기마다 뉴스 기사 8건을 읽고, 수익률이 가장 높도록 거래한다.
- 수강생 봇끼리 같은 기사·같은 가격으로 겨루는 대회에 참가하고, 대회 후 만든 과정을 제출한다.
- 게임 규칙과 화면은 `PRD.md` 3절, 구현 세부는 `SPEC.md`에 있다.

# 제약
- 결과물은 Python 파일이다.
- 대회 중 봇은 Claude 등 LLM을 호출하지 않고, API key를 쓰지 않는다. Claude나 API가 없는 사람도 실행할 수 있어야 한다.
- 봇을 실행하면 대회 사이트를 연다. 사람은 이름과 대회 코드만 입력하고, 그 뒤는 봇이 진행한다.
- 이 사이트 전용으로 만든다.

# 기술 스택
- Python 3.11, Playwright(브라우저 자동화), kiwipiepy(한국어 형태소 분석), numpy

# 실행 커맨드 (프로젝트 루트, Windows)
- 환경 구성(최초 1회):
  - `python -m venv .venv`
  - `.venv\Scripts\python -m pip install -r requirements.txt`
  - `.venv\Scripts\python -m playwright install chromium`
- 게임 사이트 주소는 코드에 넣지 않는다. 모든 실행에 `--url <주소>`를 붙이거나 환경변수 `STOCK_GAME_URL`을 정한다.
- 대회: `.venv\Scripts\python -m bot.main`
  - 옵션: `--time-limit` `--margin` `--top-k`(기본 1) `--min-score`(기본 15) `--confirm` `--no-learn` `--keep-cash`
- 연습: `.venv\Scripts\python -m bot.main --practice 테스트봇 [--headless]`
- 연습 데이터 수집: `.venv\Scripts\python -m collector.collect [--games 20] [--interval 60] [--headed]`
- 오프라인 백테스트: `.venv\Scripts\python -m collector.backtest`

# 문서 구조
- `PRD.md`: 무엇을, 왜 만드는지
- `SPEC.md`: 어떻게 만드는지(현재 설계)
- `tasks/task(n).md`: 단계별 작업(목표, 범위, 완료 조건, 결과)
- `docs/log.md`: 개발 기록(프롬프트, 결정, 실패)
- 작업 순서: task 파일 읽기 → 구현 → 완료 조건 확인 → task 결과·`SPEC.md`·`docs/log.md` 갱신

# 규칙
- 내가 시킨 것 외에는 임의로 결정해 진행하지 않는다.
- 이해되지 않는 것이 있으면 혼자 진행하지 말고 묻는다.
- 단순히 에이전트에게 만들게 하지 않고, 분석으로 요구사항을 찾아 명세를 구체화한다.
- 사용한 프롬프트, 요구사항, 기술 결정을 `docs/log.md`에 기록한다.
- 모든 문서는 `-다` 말투로 쓴다.
