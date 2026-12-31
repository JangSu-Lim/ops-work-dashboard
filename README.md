# ops-work-dashboard — 팀 진행상황 미니 상황판

Notion 업무 DB에서 **완료가 아닌 업무만** 읽어 브라우저 한 화면에 보여주는 작은 대시보드입니다.
켜 두기만 하면 일정 주기로 자동 갱신됩니다.

![예시 화면 (가짜 데이터)](docs/example_status_board.png)

## 기능

- 업무를 구분별(진행 중 / 대기 / 이슈 / 예정 / 계획)로 묶어 표시. 그 밖의 구분은 맨 아래 **보류** 칸에 모음
- **⭐ 오늘 할 일**: 날짜가 오늘인 업무 + 기한이 지난 '예정' 업무를 맨 위에 모아 표시
- **👥 위임 건**: 비고의 `작업자 OOO` 표기에서 본인이 아닌 작업자가 있는 업무를 따로 표시
- 프로젝트에 연결된 업무는 프로젝트명(Notion Rollup)을 태그로 표시
- 항목을 누르면 비고가 펼쳐지고, Notion 원본 페이지로 이동 가능
- 서버 캐시로 새로고침이 몰려도 Notion API 호출을 제한

## 구조

| 파일 | 역할 |
|---|---|
| `status_board.py` | 상황판 서버 (Python 표준 `http.server` + `requests`). HTML/JS가 파일 안에 포함됨 |
| `env_loader.py` | 같은 폴더의 `.env`를 읽어 환경변수로 올림 (외부 패키지 불필요) |
| `run_status_board.bat` | (Windows) 서버를 백그라운드로 띄우고 응답을 확인한 뒤 브라우저를 엶 |
| `restart_status_board.bat` | (Windows) 같은 포트의 기존 서버를 끄고 다시 시작 |
| `docs/example_status_board.png` | 가짜 데이터로 만든 예시 화면 |

## 실행 방법

1. Python 3.8 이상과 `requests` 패키지를 준비합니다.
   ```bat
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install requests
   ```
2. 같은 폴더에 `.env`를 만들고 아래 '설정 키'를 채웁니다.
3. 실행합니다.
   ```bat
   run_status_board.bat
   ```
   또는 직접 실행 후 `http://127.0.0.1:8765` 에 접속합니다.
   ```bat
   .venv\Scripts\python.exe status_board.py
   ```

서버는 `127.0.0.1`에만 열리므로 실행한 PC에서만 볼 수 있습니다.

## 설정 키 (`.env`)

| 키 | 기본값 | 설명 |
|---|---|---|
| `NOTION_TOKEN` | (필수) | Notion 통합(Integration) 토큰 |
| `NOTION_WORK_DBS` | 코드의 `DEFAULT_WORK_DBS` | `이름:DB_ID,이름:DB_ID` 형식의 담당자별 업무 DB 목록 |
| `BOARD_PEOPLE` | `담당A` | 표시할 담당자 이름(쉼표 구분). 2명 이상이면 항목에 담당자 이름 표시 |
| `BOARD_SELF_NAME` | `홍길동` | 본인 이름. 위임 건 판별 시 이 이름은 작업자에서 제외 |
| `BOARD_PORT` | `8765` | 서버 포트 |
| `BOARD_REFRESH_SEC` | `30` | 화면 갱신 주기(초) |
| `NOTION_PROP_TITLE` | `업무 내용` | 제목 속성 이름 |
| `NOTION_PROP_AREA` | `영역` | 영역(선택) 속성 이름 |
| `NOTION_PROP_KIND` | `구분` | 구분(선택) 속성 이름. `완료`인 행은 제외 |
| `NOTION_PROP_DATE` | `날짜` | 날짜 속성 이름 |
| `NOTION_PROP_NOTE` | `비고` | 비고(텍스트) 속성 이름 |
| `NOTION_PROP_PROJECT` | `프로젝트명` | 프로젝트명(Rollup) 속성 이름 |

`.env` 예시 (값은 자리표시자):

```ini
NOTION_TOKEN=REPLACE_WITH_NOTION_TOKEN
NOTION_WORK_DBS=담당A:REPLACE_WITH_NOTION_DB_ID_A,담당B:REPLACE_WITH_NOTION_DB_ID_B
BOARD_PEOPLE=담당A
BOARD_SELF_NAME=홍길동
```

## Notion DB 준비

- 각 업무 DB에 위 속성(제목·영역·구분·날짜·비고·프로젝트명)이 있어야 합니다.
- 사용하는 Notion 통합에 각 DB를 공유해야 조회됩니다. 조회에 실패하면 콘솔에 `[경고] 이름 조회 실패`가 표시됩니다.
- 위임 건 표시는 비고에 `작업자 홍길동·김철수`처럼 적힌 경우에만 동작합니다.

## 설계 노트

설계 판단(결정 / 대안 / 선택과 이유 / 트레이드오프 / 검증 / 처음엔 몰랐던 것)은 [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md) 에 정리했다. 변경 이력은 [CHANGELOG.md](CHANGELOG.md).
