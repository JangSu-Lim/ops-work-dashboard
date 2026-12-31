# -*- coding: utf-8 -*-
"""
status_board.py — 팀 진행상황 미니 상황판

노션 업무 DB에서 '완료가 아닌 건'만 읽어와 브라우저 위젯으로 보여준다.
- 30초마다 자동 갱신 (화면을 켜두기만 하면 됨)
- 구분별(이슈 / 진행 중 / 대기 / 예정 / 계획)로 묶어서 표시
- 프로젝트성 업무는 프로젝트명(Rollup)을 앞에 괄호로 표기

실행:
    .venv\\Scripts\\python.exe status_board.py
    → http://127.0.0.1:8765 접속

환경변수 (.env 사용, morning_report.py와 동일)
    NOTION_TOKEN            노션 통합 토큰
    NOTION_WORK_DBS         "담당A:ID,담당B:ID,담당C:ID" (미설정 시 아래 기본값)
    BOARD_PEOPLE            표시할 담당자 (기본 "담당A". "담당A,담당B,담당C" 처럼 지정)
    BOARD_PORT              포트 (기본 8765)
    BOARD_REFRESH_SEC       갱신 주기 초 (기본 30)
    NOTION_PROP_*           속성명 (영역/구분/날짜/비고/업무 내용/프로젝트명)
"""
import os
import re
import sys
import json
import datetime
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from env_loader import load_env
    load_env()
except Exception:
    pass

import requests

# ───────────────────────── 설정 ─────────────────────────
NOTION_TOKEN = os.environ.get("NOTION_TOKEN", "")

PROP_AREA    = os.environ.get("NOTION_PROP_AREA", "영역")
PROP_KIND    = os.environ.get("NOTION_PROP_KIND", "구분")
PROP_DATE    = os.environ.get("NOTION_PROP_DATE", "날짜")
PROP_NOTE    = os.environ.get("NOTION_PROP_NOTE", "비고")
PROP_TITLE   = os.environ.get("NOTION_PROP_TITLE", "업무 내용")
PROP_PROJECT = os.environ.get("NOTION_PROP_PROJECT", "프로젝트명")   # Rollup

DEFAULT_WORK_DBS = [
    ("담당A", "REPLACE_WITH_NOTION_DB_ID_A"),
    ("담당B", "REPLACE_WITH_NOTION_DB_ID_B"),
    ("담당C", "REPLACE_WITH_NOTION_DB_ID_C"),
]

PORT        = int(os.environ.get("BOARD_PORT", "8765"))
REFRESH_SEC = int(os.environ.get("BOARD_REFRESH_SEC", "30"))
CACHE_SEC   = max(10, REFRESH_SEC - 5)      # 새로고침 폭주 방지용 서버 캐시

# 표시 순서: 급한 것부터. 완료는 아예 제외한다.
KIND_ORDER = ["진행 중", "이슈", "대기", "예정", "계획"]
KIND_ICON  = {"진행 중": "▶", "이슈": "⚠", "대기": "⏸", "예정": "◷", "계획": "◇"}


def _work_dbs():
    raw = os.environ.get("NOTION_WORK_DBS", "").strip()
    dbs = DEFAULT_WORK_DBS
    if raw:
        out = []
        for chunk in raw.split(","):
            if ":" in chunk:
                label, dbid = chunk.split(":", 1)
                if dbid.strip():
                    out.append((label.strip(), dbid.strip()))
        if out:
            dbs = out
    wanted = [p.strip() for p in os.environ.get("BOARD_PEOPLE", "담당A").split(",") if p.strip()]
    return [(name, dbid) for name, dbid in dbs if name in wanted] or dbs[:1]


# ───────────────────── 노션 속성 파싱 ─────────────────────
def _title_text(props, name):
    p = props.get(name)
    if not p:
        p = next((v for v in props.values() if v.get("type") == "title"), None)
    if not p:
        return ""
    return "".join(t.get("plain_text", "") for t in p.get("title", [])).strip()


def _select_text(prop):
    if not prop:
        return ""
    s = prop.get("select")
    return (s or {}).get("name", "") if s else ""


def _rich_text(prop):
    if not prop:
        return ""
    return "".join(t.get("plain_text", "") for t in (prop.get("rich_text") or [])).strip()


def _rollup_text(prop):
    """Rollup(프로젝트명) → 첫 값의 텍스트. 관계가 없으면 빈 문자열."""
    if not prop:
        return ""
    roll = prop.get("rollup") or {}
    for item in (roll.get("array") or []):
        t = item.get("type")
        if t == "title":
            return "".join(x.get("plain_text", "") for x in item.get("title", [])).strip()
        if t == "rich_text":
            return "".join(x.get("plain_text", "") for x in item.get("rich_text", [])).strip()
    return ""


def _date_start(prop):
    if not prop:
        return ""
    d = prop.get("date") or {}
    return (d.get("start") or "")[:10]


# ───────────────────── 노션 조회 ─────────────────────
def _query_db(headers, db_id):
    url = f"https://api.notion.com/v1/databases/{db_id}/query"
    payload = {
        "filter": {"property": PROP_KIND, "select": {"does_not_equal": "완료"}},
        "page_size": 100,
    }
    r = requests.post(url, headers=headers, json=payload, timeout=20)
    r.raise_for_status()
    rows = []
    for pg in r.json().get("results", []):
        props = pg.get("properties", {})
        title = _title_text(props, PROP_TITLE)
        if not title:
            continue
        rows.append({
            "title":   title,
            "area":    _select_text(props.get(PROP_AREA)) or "기타",
            "kind":    _select_text(props.get(PROP_KIND)) or "기타",
            "note":    _rich_text(props.get(PROP_NOTE)),
            "date":    _date_start(props.get(PROP_DATE)),
            "project": _rollup_text(props.get(PROP_PROJECT)),
            "url":     pg.get("url", ""),
        })
    return rows


def fetch_items():
    if not NOTION_TOKEN:
        raise RuntimeError("NOTION_TOKEN 이 설정되지 않았습니다 (.env 확인)")
    headers = {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }
    items = []
    for person, dbid in _work_dbs():
        try:
            for it in _query_db(headers, dbid):
                it["person"] = person
                items.append(it)
        except Exception as exc:
            print(f"[경고] {person} 조회 실패: {exc}", file=sys.stderr)
    return items


SELF_NAME = os.environ.get("BOARD_SELF_NAME", "홍길동")   # 본인 이름 (위임 건 판별용)


def _parse_workers(note: str):
    """비고에서 작업자 이름 목록을 뽑는다. '작업자 홍길동·김철수' → ['홍길동','김철수']"""
    m = re.search(r"작업자\s*[:：]?\s*([^/]+)", note or "")
    if not m:
        return []
    raw = m.group(1).split(" — ")[0].split(" - ")[0]
    out = []
    for part in re.split(r"[·,&]|\s*및\s*", raw):
        mm = re.match(r"([가-힣]{2,4})", part.strip())
        if mm and mm.group(1) not in out:
            out.append(mm.group(1))
    return out


def build_payload():
    items = fetch_items()
    today = datetime.date.today().isoformat()

    # 각 항목에 today/overdue 플래그 부여
    for it in items:
        d = it["date"]
        it["today"] = (d == today)
        it["overdue"] = bool(d) and d < today and it["kind"] in ("예정", "계획")

    # ⭐ 오늘 할 일: 날짜가 오늘인 것 + 기한 지난 '예정'(밀린 할 일). 계획·완료는 제외.
    todo = [it for it in items
            if (it["today"] and it["kind"] != "계획") or (it["overdue"] and it["kind"] == "예정")]
    todo.sort(key=lambda x: (not x["overdue"], x["date"]))

    # 위임 건: 비고의 "작업자 OOO" 에서 본인을 뺀 사람만 담당자로 본다
    for it in items:
        workers = _parse_workers(it.get("note", ""))
        others = [n for n in workers if n != SELF_NAME]
        it["workers"] = workers
        it["assignee"] = " · ".join(others)   # 본인 단독이면 빈 문자열 → 위임 아님

    # 위임 건 섹션: 오늘 할 일과 동일 기준 (날짜=오늘 / 기한 지난 예정)
    # 날짜 없는 위임 건은 여기 넣지 않고 아래 구분별 칸에 그대로 둔다
    delegated = [it for it in items
                 if it["assignee"] and (
                     (it["today"] and it["kind"] != "계획")
                     or (it["overdue"] and it["kind"] == "예정"))]
    delegated.sort(key=lambda x: (not x["overdue"], x["date"]))

    groups = []
    for kind in KIND_ORDER:
        rows = [it for it in items if it["kind"] == kind]
        rows.sort(key=lambda x: (x["date"] == "", x["date"]))
        if rows:
            groups.append({"kind": kind, "icon": KIND_ICON.get(kind, "·"), "items": rows})

    etc = [it for it in items if it["kind"] not in KIND_ORDER]
    if etc:
        groups.append({"kind": "기타", "icon": "·", "items": etc})

    return {
        "updated": datetime.datetime.now().strftime("%H:%M:%S"),
        "today_str": today,
        "todo": todo,
        "delegated": delegated,
        "people": [p for p, _ in _work_dbs()],
        "total": len(items),
        "groups": groups,
    }


# ───────────────────── 캐시 ─────────────────────
_cache = {"at": 0.0, "data": None, "err": ""}
_lock = threading.Lock()


def cached_payload():
    import time
    with _lock:
        now = time.time()
        if _cache["data"] and now - _cache["at"] < CACHE_SEC:
            return _cache["data"], _cache["err"]
        try:
            _cache["data"] = build_payload()
            _cache["err"] = ""
        except Exception as exc:
            _cache["err"] = str(exc)
            if _cache["data"] is None:
                _cache["data"] = {"updated": "-", "people": [], "total": 0, "groups": []}
        _cache["at"] = now
        return _cache["data"], _cache["err"]


# ───────────────────── HTML ─────────────────────
HTML = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>진행상황</title>
<style>
  :root {
    --bg:#0e1116; --card:#151b24; --card2:#1a212c; --line:#252d39;
    --txt:#e6ebf2; --dim:#98a3b2; --faint:#5c6675;
    --issue:#f2685f; --run:#4cc463; --wait:#e0a83a; --soon:#63a9ff; --plan:#9aa4b2;
    --today:#8b7cf6;
  }
  * { box-sizing:border-box; }
  html,body { margin:0; }
  body {
    background:var(--bg); color:var(--txt);
    font:14px/1.5 "Pretendard","Malgun Gothic",system-ui,sans-serif;
    -webkit-font-smoothing:antialiased;
  }
  header {
    position:sticky; top:0; z-index:5; background:rgba(14,17,22,.9);
    backdrop-filter:blur(8px); border-bottom:1px solid var(--line);
    display:flex; align-items:center; gap:10px; padding:12px 18px;
  }
  h1 { margin:0; font-size:15px; font-weight:700; }
  .who { color:var(--dim); font-size:12px; }
  .meta { margin-left:auto; color:var(--faint); font-size:12px;
          font-family:ui-monospace,Consolas,monospace; }
  .err { background:#3d1d1d; color:#ffb4ae; padding:7px 18px; font-size:12px; }

  main { padding:20px; display:flex; flex-direction:column; gap:18px; max-width:1560px; margin:0 auto; }
  .rowgrid { display:grid; gap:18px; }
  .rowgrid.two { grid-template-columns:1fr 1fr; }
  @media (max-width:820px){ .rowgrid.two { grid-template-columns:1fr; } }

  .col {
    background:var(--card); border:1px solid var(--line); border-radius:12px;
    overflow:hidden; display:flex; flex-direction:column;
  }
  .col > h2 {
    margin:0; padding:13px 16px; font-size:14px; font-weight:700; letter-spacing:.03em;
    display:flex; align-items:center; gap:9px;
    border-bottom:1px solid var(--line); background:var(--card2);
  }
  .col > h2 .dot { width:9px; height:9px; border-radius:50%; flex:none; }
  .col > h2 .n {
    margin-left:auto; color:var(--faint); font-weight:600; font-size:11.5px;
    font-family:ui-monospace,Consolas,monospace;
    background:var(--bg); border:1px solid var(--line); border-radius:20px; padding:1px 9px;
  }
  .k-issue { border-color:rgba(242,104,95,.4); }
  .k-issue > h2 { color:var(--issue); background:rgba(242,104,95,.08); }
  .k-issue > h2 .dot { background:var(--issue); }
  .k-today { border-color:rgba(139,124,246,.55); box-shadow:0 0 0 1px rgba(139,124,246,.25); }
  .k-today > h2 { color:#b6acf9; background:rgba(139,124,246,.12); font-size:15px; }
  .k-today > h2 .dot { background:var(--today); }
  .col.k-today .row .bar::before { background:var(--today); }
  .k-run   > h2 { color:var(--run); }   .k-run   > h2 .dot { background:var(--run); }
  .k-wait  > h2 { color:var(--wait); }  .k-wait  > h2 .dot { background:var(--wait); }
  .k-soon  > h2 { color:var(--soon); }  .k-soon  > h2 .dot { background:var(--soon); }
  .k-plan  > h2 { color:var(--plan); }  .k-plan  > h2 .dot { background:var(--plan); }

  .items { padding:5px; display:flex; flex-direction:column; gap:2px; }
  .col.empty-col .items { padding:0; }
  .col .none { padding:16px 14px; color:var(--faint); font-size:12px; text-align:center; }

  .row { border-radius:8px; }
  .row .bar {
    display:flex; align-items:center; gap:11px; padding:11px 13px; cursor:pointer;
    border-radius:9px;
  }
  .row .bar:hover { background:var(--card2); }
  .row.open .bar { background:var(--card2); }
  .proj {
    color:var(--soon); font-size:11px; flex:none; font-weight:600;
    max-width:160px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;
    background:rgba(99,169,255,.12); border-radius:5px; padding:2px 6px;
  }
  .person { color:var(--faint); font-size:10.5px; flex:none; }
  .title { flex:1; min-width:0; font-size:14.5px;
           overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .row.open .title { white-space:normal; font-weight:600; }
  .d { flex:none; color:var(--faint); font-size:11px;
       font-family:ui-monospace,Consolas,monospace; }
  .d.today { color:var(--run); font-weight:600; }
  .d.over  { color:var(--issue); font-weight:700; }
  .hasnote { flex:none; color:var(--faint); font-size:9px; width:9px; transition:transform .15s; }
  .row.open .hasnote { transform:rotate(90deg); color:var(--dim); }

  /* ⭐ 오늘 할 일 항목의 원래 구분 뱃지 */
  .kbadge { flex:none; font-size:10px; font-weight:700; letter-spacing:.02em;
            border-radius:5px; padding:2px 7px; line-height:1.4;
            border:1px solid transparent; white-space:nowrap; }
  .kbadge.k-run   { color:var(--run);   background:rgba(76,196,99,.14);  border-color:rgba(76,196,99,.38); }
  .kbadge.k-wait  { color:var(--wait);  background:rgba(224,168,58,.14); border-color:rgba(224,168,58,.38); }
  .kbadge.k-soon  { color:var(--soon);  background:rgba(99,169,255,.14); border-color:rgba(99,169,255,.38); }
  .kbadge.k-issue { color:var(--issue); background:rgba(242,104,95,.14); border-color:rgba(242,104,95,.38); }
  .kbadge.k-plan  { color:var(--plan);  background:rgba(154,164,178,.14);border-color:rgba(154,164,178,.38); }

  .detail { display:none; padding:2px 12px 11px 12px; }
  .row.open .detail { display:block; }
  .detail .note { color:var(--dim); font-size:13px; line-height:1.65;
                  white-space:pre-wrap; word-break:break-word; }
  .detail .open-notion {
    display:inline-block; margin-top:8px; font-size:10.5px; color:var(--soon);
    text-decoration:none; border:1px solid var(--line); border-radius:6px; padding:3px 10px;
  }
  .detail .open-notion:hover { border-color:var(--soon); background:rgba(99,169,255,.08); }

  /* 이슈 구역: 항목을 가로로 흐르게 (넓은 띠 활용) */
  .col.k-issue .items { flex-direction:row; flex-wrap:wrap; }
  .col.k-issue .row { flex:1 1 420px; min-width:340px; }

  /* 오늘 할 일: 고정 폭 그리드로 정렬 (마지막 줄이 늘어나 벌어지지 않게) */
  .col.k-today .items {
    display:grid; grid-template-columns:repeat(auto-fill, minmax(440px, 1fr));
    gap:2px 10px; align-content:start;
  }
  .col.k-today .row { min-width:0; }

  /* 위임 건: 오늘 할 일과 같은 그리드 배치 */
  .col.k-dele .items {
    display:grid; grid-template-columns:repeat(auto-fill, minmax(440px, 1fr));
    gap:2px 10px; align-content:start;
  }
  .col.k-dele .row { min-width:0; }
  .col.k-dele h2 .dot { background:var(--soon); }

  /* 작업자 배지 */
  .asg { flex:none; font-size:10px; font-weight:700; border-radius:5px;
         padding:2px 7px; line-height:1.4; white-space:nowrap;
         color:var(--soon); background:rgba(99,169,255,.14);
         border:1px solid rgba(99,169,255,.38); }

  .allempty { text-align:center; color:var(--faint); padding:60px 16px; }
</style>
</head>
<body>
<header>
  <h1>진행상황</h1>
  <span class="who" id="who"></span>
  <span class="meta"><span id="total">·</span>건 · <span id="upd">–</span></span>
</header>
<div id="err" class="err" style="display:none"></div>
<main id="board"><div class="allempty">불러오는 중…</div></main>

<script>
const REFRESH = __REFRESH__ * 1000;
const esc = s => (s||"").replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const showPerson = __MULTI__;

const CLS = {"오늘 할 일":"today","위임":"dele","진행 중":"run","이슈":"issue","대기":"wait","예정":"soon","계획":"plan","기타":"plan"};
const openRows = new Set();
const rowKey = it => (it.person||"") + "|" + it.title;

function colHTML(kind, items, label) {
  const cls = CLS[kind] || "plan";
  const head = label || kind;
  const showKind = (kind === "오늘 할 일" || kind === "위임");   // 오늘 할 일·위임 칸에서 원래 구분 뱃지 표시
  const body = items.length
    ? `<div class="items">${items.map(it => rowHTML(it, showKind)).join("")}</div>`
    : `<div class="none">없음</div>`;
  return `<section class="col k-${cls}${items.length?'':' empty-col'}">
    <h2><span class="dot"></span>${esc(head)}<span class="n">${items.length}</span></h2>
    ${body}
  </section>`;
}

function rowHTML(it, showKind) {
  const key = rowKey(it);
  const open = openRows.has(key) ? ' open' : '';
  const dcls = it.overdue ? 'over' : (it.today ? 'today' : '');
  const kcls = CLS[it.kind] || 'plan';
  const badge = `<span class="kbadge k-${kcls}">${esc(it.kind)}</span>`;
  const dateEl = it.date ? `<span class="d ${dcls}">${esc(it.date.slice(5))}</span>` : '';
  const proj = it.project ? `<span class="proj">${esc(it.project)}</span>` : '';
  const person = showPerson ? `<span class="person">${esc(it.person)}</span>` : '';
  const note = `<span class="hasnote">${it.note ? '▸' : ''}</span>`;
  const asg = it.assignee ? `<span class="asg">${esc(it.assignee)}</span>` : '';

  // 오늘 할 일: [날짜] [상태] 내용 순 (뱃지·날짜를 앞으로 붙임)
  const bar = showKind
    ? `${proj}${dateEl}${badge}${asg}<span class="title">${esc(it.title)}</span>${note}`
    : `${proj}${person}${asg}<span class="title">${esc(it.title)}</span>${dateEl}${note}`;

  return `<div class="row${open}" data-key="${esc(key)}">
    <div class="bar">
      ${bar}
    </div>
    <div class="detail">
      ${it.note ? `<div class="note">${esc(it.note)}</div>` : '<div class="note" style="color:var(--faint)">상세 없음</div>'}
      <a class="open-notion" href="${esc(it.url)}" target="_blank" rel="noopener">노션에서 열기 ↗</a>
    </div>
  </div>`;
}

function render(d, err) {
  document.getElementById('upd').textContent = d.updated;
  document.getElementById('total').textContent = d.total;
  document.getElementById('who').textContent = d.people.join(' · ');
  const e = document.getElementById('err');
  if (err) { e.style.display='block'; e.textContent=err; } else { e.style.display='none'; }

  // 오늘 할 일 / 위임 건에 이미 나온 항목은 아래 구분별 칸에서 제외 (중복 표시 방지)
  const shown = new Set();
  (d.todo || []).forEach(it => shown.add(rowKey(it)));
  (d.delegated || []).forEach(it => shown.add(rowKey(it)));

  const byKind = {};
  d.groups.forEach(g => { byKind[g.kind] = g.items.filter(it => !shown.has(rowKey(it))); });
  const get = k => byKind[k] || [];

  const board = document.getElementById('board');
  if (!d.total) { board.innerHTML = '<div class="allempty">미완료 업무가 없습니다 🎉</div>'; return; }

  // ⭐ 오늘 할 일 (날짜=오늘 + 기한 지난 미완) — 있으면 맨 위 전체폭
  const todo = d.todo || [];
  const todoRow = todo.length
    ? `<div class="rowgrid">${colHTML("오늘 할 일", todo, "⭐ 오늘 할 일")}</div>` : "";

  // 👥 위임 건 (비고에 '작업자 OOO' 표기된 건)
  const dele = d.delegated || [];
  const deleRow = dele.length
    ? `<div class="rowgrid">${colHTML("위임", dele, "👥 위임 건 (타인 작업)")}</div>` : "";

  board.innerHTML =
    todoRow +
    deleRow +
    `<div class="rowgrid two">${colHTML("진행 중", get("진행 중"))}${colHTML("대기", get("대기"))}</div>` +
    `<div class="rowgrid">${colHTML("이슈", get("이슈"))}</div>` +
    `<div class="rowgrid two">${colHTML("예정", get("예정"))}${colHTML("계획", get("계획"))}</div>` +
    (get("기타").length ? `<div class="rowgrid">${colHTML("기타", get("기타"), "보류")}</div>` : "");

  board.querySelectorAll('.row').forEach(r => {
    r.querySelector('.bar').addEventListener('click', () => {
      const k = r.dataset.key;
      if (r.classList.toggle('open')) openRows.add(k); else openRows.delete(k);
    });
  });
}

async function tick() {
  try {
    const r = await fetch('/api/status', {cache:'no-store'});
    const j = await r.json();
    render(j.data, j.error);
  } catch (e) {
    document.getElementById('err').style.display='block';
    document.getElementById('err').textContent='서버에 연결할 수 없습니다';
  }
}
tick();
setInterval(tick, REFRESH);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass                                     # 콘솔 조용히

    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/status"):
            data, err = cached_payload()
            self._send(200, json.dumps({"data": data, "error": err}, ensure_ascii=False),
                       "application/json")
        elif self.path in ("/", "/index.html"):
            multi = "true" if len(_work_dbs()) > 1 else "false"
            html = HTML.replace("__REFRESH__", str(REFRESH_SEC)).replace("__MULTI__", multi)
            self._send(200, html, "text/html")
        else:
            self._send(404, "not found", "text/plain")


def main():
    people = ", ".join(p for p, _ in _work_dbs())
    print(f"진행상황 상황판 → http://127.0.0.1:{PORT}   (대상: {people}, {REFRESH_SEC}초 갱신)")
    print("종료: Ctrl+C")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass