# StandardPlatform MCP 서버

Claude(Claude Code/Desktop)에서 온톨로지를 읽고 채우게 하는 MCP 서버.
백엔드와 의존성이 충돌해 **별도 venv·프로세스**로 돌리고, REST API 로 통신한다.
에이전트가 자료를 분석하고 **타입·속성·관계를 정의하면 그대로 화면이 생기는** 것이
목적이다([ADR 0005](../docs/adr/0005-온톨로지-메타모델.md)).

## 설치·실행
```bash
cd mcp_server
python3.12 -m venv venv && ./venv/bin/pip install --require-hashes -r requirements.lock
PLATFORM_API_BASE=http://localhost:8030 ./venv/bin/python server.py
# → streamable-http, 기본 http://127.0.0.1:8042/mcp
```

**개발에서는 이 명령을 칠 일이 없다.** `backend` 의 `python run.py` 가 이 venv 가 있으면
MCP 서버를 자식으로 함께 띄운다(개발 백엔드 8041 → MCP 8042, Ctrl+C 로 같이 내림).
위 명령은 따로 띄우고 싶을 때(`MCP_DEV=0 python run.py` 로 자동 기동을 끄고)나 운영
호스트에서 손으로 확인할 때 쓴다. 포트는 백엔드 포트 +2 다(플랫폼마다 10씩 벌리는 규칙
안에서 8040 운영 · 8041 개발 · 8042 MCP). `MCP_HOST`/`MCP_PORT` 로 바꾼다.

## Claude Code 등록 (사용자별 토큰)
```bash
claude mcp add --transport http standardplatform http://<host>:8042/mcp \
  --header "Authorization: Bearer <내 토큰>"

claude mcp list        # standardplatform: http://<host>:8042/mcp (HTTP) - ✔ Connected
```
이후 Claude 에게 "이 표를 시뮬레이션 툴로 넣어줘" 라고 하면 `ontology_schema` →
`objects_import(apply=false)` → 확인 → `apply=true` 로 들어간다.

> ### 토큰 얻는 법 — **화면의 「내 정보」(`/me`) → 액세스 토큰 발급**
>
> 이름과 범위를 고르고 발급하면 토큰이 한 번 보인다(그때 복사). 범위:
> - `read` — 스키마와 객체 읽기(SPARQL `rdf_query` 포함 — `SELECT` · `ASK` 만. 경보의 「지금 확인」(`metric_alerts(check=True)`)도 적지도 알리지도 않는 읽기라 이 범위로 된다)
> - `objects:write` — 객체를 만들고 고치기(사진 · 파일 붙이기 포함 — 바이트는 셸의 `curl` 이 올린다)
> - `ontology:write` — **정의까지 고치기**(지표 정의 · 눈여겨볼 것의 처리 · 플랫폼 자기소개도 이 범위 — 사람의 권한이 그대로 막는다).
>   **지표에서 사람마다 하는 쓰기도 이 범위다** — 경보 걸기 · 고치기, 분석 저장 · 결과 남기기, 눈여겨볼 것
>   알림 받기. 내 것만 바꾸는 일이어도 그렇다 — `read` 나 `objects:write` 만 든 토큰이면 AUTH-0106 이다.
>   그 삭제(경보 · 저장한 분석 · 남긴 결과)는 토큰이면 시스템 관리자만이다(AUTH-0109 — 사람은 화면에서).
>
> 셋을 가른 이유: 한 범위로 묶으면 「객체만 넣게」 하려던 토큰이 **타입까지 지울
> 수 있다.** 토큰은 **저장소에 안 넣는다** — `claude mcp add` 의 기본 범위(local)는
> `~/.claude.json` 에 저장되고 커밋되지 않는다. `--scope project`(`.mcp.json`)로
> 두지 않는다.
>
> 토큰이 폐기되거나 만료되면 도구가 `GET /api/… → HTTP 401: [APP-AUTH-0101] 토큰이 유효하지
> 않습니다.` 로 **실패한다**(결과가 아니라 오류 — 아래 「HWAX 게이트웨이를 거칠 때」) — 그때
> 「내 정보」 에서 새로 발급해 `claude mcp add` 를 다시 하면 된다.

**인증은 서버가 아니라 백엔드가 한다.** 이 서버는 들어온 `Authorization` 헤더를
그대로 백엔드로 넘길 뿐이라, 같은 서버 하나를 여러 사람이 **각자 토큰으로** 쓴다
(만능 토큰이 없다).

**백엔드에 도구 이름을 싣는다**(ADR 0078) — 도구가 백엔드를 부를 때마다 `X-SP-Tool`(도구 이름) ·
`X-SP-Tool-Call`(이번 부름의 id) · `User-Agent: sp-mcp`. 백엔드의 요청 시간 기록이 그것을 남겨 관리 ›
서버 › 「느린 요청 · 큰 응답」 의 「AI 도구마다」 가 호출 · 0건 · 거절을 센다. 이름 · id 만이다 — 인자 ·
값 · 물음은 싣지 않는다.

**위험 도구는 시스템 관리자만.** 권한은 백엔드가 보되, `DESTRUCTIVE_TOOLS`(지우기 · 합치기 ·
되돌리기 · 덮어쓰기 · 멈추기 · 계획 적용 `job_apply` 등 20개)는 MCP 가 한 겹 더 좁힌다 — 부를 때마다
`GET /api/auth/me` 로 시스템 관리자인지 묻고, 아니면 백엔드에 아무것도 안 보내고
`{"error": …, "admin_only": true}` 를 돌려준다(미리 보기도). 화면에서는 부서 관리자도 자기 부서 것을
지우지만, AI 가 기계 속도로 부르는 것은 무게가 달라서다(ADR 0030). `extension_call` 은 읽기(GET)만
그대로 열린다.

## HWAX 게이트웨이를 거칠 때 (ADR 0028)

HWAX 포털에 붙은 설치에서는 사람들의 Claude 가 **포털의 게이트웨이**
(`https://<포털 호스트>/mcp-gw/mcp`, 포털 개인 토큰)에 붙고, 게이트웨이가 이 서버를
`http://<서버>:<MCP 포트>/mcp` 로 부른다 — Report Archive 와 같은 길이다. 포털 nginx 에 `/<id>/mcp`
경로는 없다. 사람이 이 설치의 토큰을 발급해 붙여 넣을 일도 없다:

- **사람별 위임** — 게이트웨이가 그 사람마다 백엔드의 `POST /api/auth/sso`(공유 비밀
  `HEAX_SSO_SECRET`)에서 **그 사람 명의의 액세스 토큰**(이름 「HWAX 게이트웨이(gateway)」, 하루)을
  받아 `Authorization: Bearer` 로 싣는다. 이 서버는 지금처럼 그것을 백엔드에 넘길 뿐이다 — 권한 ·
  부서 · 감사가 그 사람이고, 감사의 통로는 `hwax-gateway` 다.
- **401 은 오류로 올린다** — 백엔드가 토큰을 거절하면 도구가 `<METHOD> <경로> → HTTP 401: <서버의
  말>` 예외로 실패하고, FastMCP 가 그것을 `Error executing tool <이름>: …` 로 감싼다. 게이트웨이는
  **그 모양일 때만** 위임 토큰을 새로 받아 한 번 다시 부른다(`_TOKEN_REJECTED`). 401 이 아닌 오류는
  지금처럼 `{"error": "[코드] 서버의 말"}` 결과다(다시 부르면 같은 일이 두 번 돈다).
- **도구 이름 앞에 `<id>_`** — 같은 틀의 인스턴스는 도구 이름이 전부 같아서, 게이트웨이는 겹친
  이름에 백엔드 키(= slug)를 붙인다(`jajuverify_objects_list`). 인스턴스가 둘 이상이면 93개 전부,
  하나뿐이어도 다른 앱과 겹치는 `search` 같은 것은 붙는다.
- **바인딩 · Host 검사** — 게이트웨이가 닿게 `MCP_HOST=0.0.0.0`. `MCP_ALLOWED_HOSTS` 를 쓰면 게이트웨이가
  부르는 주소를 **포트까지** 넣는다(`<서버 주소>:<MCP 포트>` — 이중화면 B 도). 없으면 421 `Invalid Host
  header`. 비워 두면 Host 를 보지 않는다(사내망 — 인증은 백엔드가 한다).
- **소속 머리는 버린다** — 게이트웨이가 함께 싣는 `X-Heax-User-Affiliation` · `X-Heax-Aff-Proof` 는
  백엔드로 넘기지 않는다. 이 플랫폼은 보이는 것을 부서와 권한으로 정한다.
- **위험 도구** — `server.py` 의 `DESTRUCTIVE_TOOLS`(지우기 · 되돌리기 · 덮어쓰기 · 멈추기 20개)를
  게이트웨이의 범용 실행기 차단(`_INVOKE_DENY_EXACT`)에 넣어 달라고 요청한다 — 게이트웨이의 이름 규칙
  (`delete_` 로 **시작**)에는 우리 이름이 안 걸린다. 목록을 고치면 요청서 틀(`docs/[참고]
  HWAX포탈_연동_요청서.md`)도 같이 — 시험이 둘을 견준다. 이 20개는 **MCP 로는 시스템 관리자만** 쓴다
  (위 「위험 도구는 시스템 관리자만」) — 게이트웨이 차단과 별개로, 직접 바인딩이어도.

포털 쪽이 할 일은 인스턴스마다 `sudo APP_SLUG=<slug> ./deploy.sh hwax-request` 가 쓰는 요청서 한 장이다
(운영 안내서 9절).

## 사용 안내는 서버가 준다 — 설치할 것 없음

MCP 를 등록했으면 끝이다. 사용 안내(도구 선택 표·정의를 바꿀 때 순서·일괄 입력
형식)는 **서버가 쥐고**(`guide/GUIDE.md`) `get_guide()` 도구로 내려준다. 이 도구의
설명 자체가 "작업 시작 전에 먼저 부르라"고 되어 있고, **도구 설명은 항상 모델에게
보이므로 아무것도 안 깔아도 된다.**

> 안내를 고칠 땐 저장소의 `mcp_server/guide/GUIDE.md` 를 고친다 — 배포하면 모두에게
> 즉시 반영된다. 서버가 매 호출마다 읽으므로 재시작도 필요 없다.

### (선택) 스킬 스텁

`skill/standardplatform/` 은 짧은 **스텁**이다. 깔면 "온톨로지 관련 요청"에 Claude
Code 가 이걸 먼저 띄워 `get_guide()` 호출을 한 번 더 밀어준다. **안 깔아도 동작한다**
— 넛지가 조금 약해질 뿐이다.

```bash
mkdir -p ~/.claude/skills
cp -r skill/standardplatform ~/.claude/skills/standardplatform   # 선택. 한 번만.
```

스텁엔 안내 본문이 없으므로 **한 번 깔면 다시 복사할 일이 없다.**

## 도구 135개

수는 시험이 `server.py` 와 대조한다(`tests/test_server.py`) — 도구를 더하거나 빼면 이 표와 수를 함께 고친다.

| 도구 | 무엇 |
| --- | --- |
| `get_guide` | 사용 안내 — **먼저 이것부터** |
| `whoami` · `search` | 이 토큰의 주인(내 부서 · 역할)과 **어느 플랫폼인가**(`platform`) · **타입을 모를 때** 이름·식별자·별칭으로 전부 찾기 |
| `platform_profile` · `platform_profile_update` | **이 플랫폼의 자기소개** — 사람이 쓴 소개(무엇을 하러 오는 곳 · 정본은 어디)와 **지금 담긴 것**(조회 때 센다 — 기록 · 축과 건수, 들어오는 곳, 정본이 바깥인 타입, 지표), 쓴 뒤 달라진 것(`stale`). 고치기는 미리 보기 뒤 저장(시스템 관리자). 같은 틀로 띄운 플랫폼 여럿이 붙으면 도구가 전부 같아서, **접속 때 그 사람의 토큰으로** 센 소개가 안내문 첫머리에 실려 어디에 물을지 가른다 |
| `ontology_schema` | 묶음·타입·속성·관계 전부 |
| `slide_templates` · `slides_list` · `slide_get` · `slide_create` · `slide_candidates` · `slide_update` | **장표**(ADR 0037) — 여러 기록을 정형 배치(틀) 한 장에. 틀 보기 · 장표 찾기(이 객체가 쓰인 장표 — `object_id`) · 읽기(기록마다 칸 이름 → 값 · 연결 항목 줄, 살아 있는 값) · 만들기(틀 + 주제) · 선택 영역의 후보 · 제목 · 글 · 선택 고치기. **AI 가 쓴 글은 「AI 초안」 으로 표시**되고 사람이 고치면 풀린다. 기록의 값 · 연결은 객체 도구로, pptx 는 화면에서 |
| `slide_template_save` | **장표 틀 만들기 · 고치기**(시스템 관리자) — 주제 하나로 세워 본 모양(영역마다 실릴 기록 · `problem`)을 먼저 보이고, 고칠 때 빠지는 영역 키를 말한 뒤 저장. 배치는 사람이 정한다 |
| `ontology_import` | 정의를 한 트랜잭션으로. **기본은 미리 보기**(`apply=false`) |
| `object_resolve` | **이름 하나가 어느 객체인가** — `exact`/`candidates`/`none`. 이름으로 가리키기 전에 부른다 |
| `objects_resolve_many` | 이름 **여럿을 한 번에**(500개까지) — 넣기 전에 「없는 것 · 여럿과 맞는 것」 을 먼저 걸러 묶음 전체가 거절되지 않게 |
| `objects_list` · `object_get` | 객체 읽기 — 화면과 같은 조건 거르기, 조건 묶음을 빼는 **제외**(`exclude`, 주소의 `nf<번호>.`) · 같은 선 하나에서 함께 맞는 **같은 관계 묶음**(`edge`, 주소의 `fe<번호>.` — ADR 0043) 포함 (`object_get` 은 관련 객체까지). **이어진 칸** `columns=[주소…]` — 줄마다 상대의 값을 한 번에(칸마다 20개 · `more`), 줄마다 `object_get` 하지 않게. **0건이면 `diagnosis` 가 붙는다**. 긴 글 칸은 잘라 준다(목록 300자 · 상세 6,000자씩, `clipped` · `text_from`) |
| `objects_similar` | **비슷한 기록**(ADR 0022) — 축 태그(참조 칸)가 많이 겹치는 같은 타입의 기록, 드문 태그가 겹칠수록 위에. 겹친 태그(왜 비슷한가)와 함께. 기록 대신 태그 묶음으로도 |
| `objects_summary` · `object_fields` | 통계(서버가 센다 — 화면의 「통계」 와 같다) · 다른 타입의 칸 주소(`ref.vendor.country` 등, 선의 칸 `out.<관계>~<관계 속성>` — `edge: true`) |
| `object_history` · `object_references` · `object_rollup` · `quality_report` | 이력(기록마다 그 줄의 근거 `evidence` — ADR 0110) · 가리키는 것 · 아래 전부의 합(수량 반영 · 말단만 · 곱 — ADR 0040) · 품질 — 화면의 읽기와 대칭. `object_get(evidence=True)` 는 칸마다 지금 값의 근거 |
| `graph_neighbors` · `graph_overview` | **이것과 이어진 것들**(한 걸음 너머, 질의어 없이 — `direction` 으로 한쪽 선만) · 타입 사이의 지형 — 화면의 지식 그래프와 같은 길 |
| `graph_reach` | **영향 범위** — 고른 관계 · 참조 칸을 한 방향으로 끝까지(20단). 타입별 · 단계별 수와 노드마다 가장 가까운 길 하나(ADR 0047) |
| `graph_path` | **두 객체가 어떻게 이어져 있나** — 가장 짧은 길들(관계 · 참조 칸, 방향 무관). 상한에 닿으면 「찾다가 멈춤」 |
| `object_tree` · `audit_recent` | 계층 한 단계씩 · 누가 언제 무엇을 바꿨나(전체, 부서 관리자 이상 — 일의 묶음 · 사람 · 날짜로 거른다) |
| `object_explode` | **BOM 전개**(ADR 0040) — 트리 관계의 수량(관계 종류의 수량 칸)을 경로 따라 곱한다. 정리(객체마다 총수량) · 단계별(경로마다, 5,000줄 상한 · 잘림) · 어디에 쓰였나(맨 위 객체마다 총 몇 개). 수량 없음(1개로 셈) · 볼 수 없는 객체 수를 함께 |
| `object_lineage` · `lineage_repin` | **계보**(ADR 0041) — 무엇에서 만들어졌나(위 · 아래 사슬, 20단계) · 낡음(바로 · 위에서)과 까닭 · 영향 범위(이것으로 만든 것 n개 · 낡음 m개). 위 · 아래 각 100줄까지(`limit`, 서버 상한 500 — 잘리면 `truncated`). **다시 고정**은 사람이 정한 근거로(영향 없음 확인 · 다시 만들었음) — 위에서 낡음은 원천부터. 한 타입의 낡은 것만은 목록 조건 `lineage` |
| `bulk_edit` · `bulk_edit_undo` | 여러 객체의 **한 칸**을 같은 값으로 — 계획 먼저, `batch_id` 로 통째로 되돌리기 |
| `object_create` · `object_update` | 객체 쓰기 (`update` 는 보낸 것만) |
| `document_read` · `document_write` · `document_revisions` | 문서 속성(마크다운 · 백서 · 위키) 읽기 · 쓰기 · 판 목록 — 쓸 때 읽은 판을 `base_revision` 으로(ADR 0053) |
| `object_mentions` | **이 객체를 언급한 문서**(ADR 0053 · 0122) — 본문의 링크와 사람이 연결한 이름을 그 자리의 문장과 함께, 이름이 적혔는데 아직 확인 전인 문서는 따로. 확인 전을 정하는 것은 검토함의 「문서 속 이름」(`review_list(kind="document_name")` → `review_decide`, 사람이 미리 보기를 확인한 뒤) |
| `auto_profiles` · `auto_changes` · `auto_check` · `auto_submit` · `auto_status` · `auto_result` | **HWAX 포털 자동 파이프라인 엔진 전용 — 대화에서 부르지 않는다**(ADR 0124). 엔진이 서비스 계정으로 바뀐 과제를 받고(`auto_changes`), 앞 단계의 해석 결과를 「해석 결과」 객체(상태 「확인 전」)로 적어 과제에 잇는다(`auto_submit`, 같은 `idem_key` 면 하나). 실패는 계약의 꼴(`isError` + `{error, detail}`), 결과 기록 말고는 `readOnlyHint` |
| `objects_import` | 여러 행 한 번에(upsert). **작업이 된다** — 계획을 돌려주고, 적용은 `job_apply`. `aliases_mode="replace"` 면 파일에 없는 별칭을 지운다(기본은 더하기), 행의 `renamed_from`·`previous_keys` 로 **키를 바꾼다** |
| `aliases_pending` · `aliases_review` | **사람이 아직 안 본 별칭**(기계가 붙인 것) 목록 · 고른 것을 한 번에 확인/지우기. **확인은 사람의 판단이다** |
| `alias_candidates` · `alias_candidate_apply` | **못 찾은 말**(별칭 후보, ADR 0025) — 이름 풀이 · 검색 · 목록 검색이 아무것도 못 찾은 글자, 많이 · 여럿이 찾은 것부터(「이것 아닐까」 제안과 함께) · 그 객체의 별칭으로 붙이기(`attach`) · 무시(`ignore`) · 되돌리기(`restore`). **기본은 미리 보기**(`apply=false`), 제안은 짐작이라 사람이 고른다. 부서 관리자 이상 |
| `review_list` · `review_decide` | **검토함**(ADR 0027) — 사람이 판단할 일(별칭 후보 · 검수 대기 별칭 · 병합 후보 · 지워진 것을 가리키는 칸, 처리 길이 없는 적용 대기 계획 · 선 기다림은 링크만)을 원래 자리에서 읽어 한 줄(물음 · 근거 · 후보 · 추천 · 확신도)로 · 고른 것(`decisions`)이나 **추천대로 모두**(`recommended=True`, 확신도 문턱 기본 0.9)를 정하기. **늘 미리 보기 먼저**(`apply=false` — 막히는 것 · 복원할 수 없는 것을 따로 센다), 사람이 확인한 뒤 미리 보기의 `fingerprint` 로 `apply=true`. 처리는 원래 기능 · 감사 기록 그대로, 결정은 기록(추천을 따랐나)에 남는다. 큰 묶음은 작업. 부서 관리자 이상 |
| `bundle_import` | 정의 · 객체 · 관계를 한 묶음으로 — 작업이 되어 한 번에 미리 보기, 적용은 `job_apply`(전부 아니면 무) |
| `bundle_runs` · `bundle_undo` | **넣은 판을 통째로 되돌린다** — 목록에서 번호를 찾고, 기본은 계획(사람 확인 뒤 `apply=True`). 되돌릴 기록은 30일 보관 |
| `job_status` · `job_apply` · `jobs_list` · `job_cancel` · `jobs_purge` | 작업이 어디까지 됐나(`next` 가 종류마다 다음 할 일을 말한다) · 사람이 확인한 계획 적용(`job_ids` 로 여럿) · 작업 목록(상태 · 종류 · 내 것으로 거르기)과 워커 생존 · 멈추기(여럿도) · 기한 지난 작업 파일 · 끝난 기록 정리(시스템 관리자) |
| `relation_add` · `relation_update` · `relation_remove` · `relations_import` | 객체 둘을 잇기 (**근거를 적는다**) · 근거 · 속성 · **유효 기간** 고치기 · 끊기(틀리게 이은 것을 되돌리는 자리). `relations_import(mode="replace")` 는 **파일에 없는 선을 끊음으로** 계획에 올린다(`replace_type` 은 그 타입 전체에서). 유효 기간을 받는 관계 종류(`effectivity`)면 `valid_from`(포함) · `valid_to`(제외). 계보 관계(`lineage_source`)면 맺는 순간 원천의 개정이 박힌다(고정) |
| `relation_propose` · `relation_proposals` · `relation_proposal_decide` | **제안된 관계**(ADR 0042) — 추론 · 추출한(확실하지 않은) 선을 관계가 아니라 **제안**으로 남기기(여러 줄, 줄마다 확신도 · 근거, `origin_ref` 로 출처 묶음) · 객체 하나 또는 전체의 제안 보기 · 사람이 정한 확정 · 거절 · 철회. 확정 전의 제안은 트리 · 롤업 · 지표 · 코어 API 에 안 섞인다. 양 끝을 볼 수만 있으면 제안되고, 확정은 출발 객체를 수정할 수 있는 사람만(「관계 추가」 와 같은 검사). 사용자가 사실로 말한 선은 `relation_add` |
| `datasources_list` · `datasource_save` · `datasource_sync` · `datasource_runs` · `datasource_preview` | 바깥 시스템(OData · REST · 파일 · 다른 플랫폼)에서 읽어 채우기 — 계획 먼저. 소스 하나 · 다른 플랫폼 칸 대응 초안 · RA 게시판(`datasources_list(slug, suggest=, boards=)`) · 만들기 · 고치기 · RA 보고서 기록 타입(`datasource_save` — **인증 비밀은 받지 않는다**, 화면에서) · 지난 실행 기록(실패 이유 · 미룬 관계) · 앞 몇 행을 칸 대응한 모습 |
| `fill_priorities` | **어디부터 채우나**(ADR 0025) — 타입마다 필수 칸 · 칸별 채움률 · 선이 없는 관계 · 지워진 것을 가리키는 칸 · 별칭 없는 객체 · 객체 없는 타입을 세고, 쓰는 곳(필수 · 지표 · 코어 공개 · 뷰 · 개수 제약)으로 가중해 줄 세운다. 줄마다 「이것을 채우면 무엇이 좋아지나」(`gain`)와 빈 것만 거른 화면(`link`). 큰 타입은 표본 어림(`estimated` · `notes`). 「무엇이 나쁜가」 는 `quality_report` |
| `server_maintenance` · `notifications` · `filestore_gc` | 홈의 「남은 일」(보는 사람의 권한대로) · 내 알림 · 첨부 저장소의 고아 파일 정리(계획 → `job_apply`, 시스템 관리자) |
| `extensions_schema` · `extension_call` | **이 설치에만 있는 기능**(확장)의 자리 목록 · 그 자리 부르기. 쓰기는 그 확장의 범위를 가진 토큰만 |
| `metric_list` · `metric_query` · `metric_define` | **지표** — 미리 세어 둔 값(ADR 0013). 비율 · 추이 · 코호트 · 기준 값 목록 · **구성비**(`composition`)는 목록을 받아 직접 세지 않고 여기서 읽는다. 정의는 계획 먼저(시스템 관리자). 기준은 주소거나 **규칙**(ADR 0015 — 첫 일치로 성격을 붙인다, 계획이 규칙마다의 수 · 막힌 규칙 · 기타의 몫을 말한다) |
| `call_examples` · `call_example_save` | **검증된 호출 예시**(ADR 0111) — 이 설치에서 사람이 맞다고 확인한 「질문 → 호출」 을 비슷한 질문(뜻 · 글자)에 돌려준다. 저장은 사람이 답이 맞다고 한 뒤에만, 시스템 관리자 · `ontology:write`. 서버 › AI 활용 › 「AI 호출 예시」 에서 보고 삭제한다 |
| `insights` · `insight_manage` | **눈여겨볼 것**(ADR 0032) — 플랫폼이 스스로 지표를 기준 값마다(증상 x 모델 같은 조합까지) 훑어 찾은 변화 · 차이, 점수 높은 것부터. 「요즘 뭐가 이상해?」 에 먼저. 처리(그만 보기 · 되돌리기 · 지금 훑기 · 지표마다 끄기)는 `insight_manage` — 시스템 관리자, `ontology:write`, 모두 되돌릴 수 있다 |
| `metric_runs` · `metric_recompute` · `metric_home` | 계산 기록(전부/바뀐 기간만 · 그 까닭 · 실패 이유 · 규칙 판) · 지금 전부 다시 세기(시스템 관리자) · 부서 홈에 추이 그림으로 올리기/내리기(그 부서 관리자) |
| `metric_analyze` | **분석** — 세어 둔 셀 위의 통계(ADR 0014): 수명 · B수명, 순차 검정(전작 대비), 관리도, 계절 · 변화점, 파레토 · 집중도. 셀을 받아 직접 계산하지 않는다 — 주의(`caveats`)를 그대로 전한다 |
| `metric_alerts` · `metric_alert_save` | **내 경보와 최근 발생**(ADR 0016) — 지표를 다시 셀 때마다 저장한 분석을 돌려 처음 본 결론. 경보 하나의 발생 · 지금 확인(`check=True` — 읽기라 `read` 로 된다) · 걸기 · 이름 · 끄기(미리 보기가 지금 분석을 한 번 돌려 보인다 — 인자는 못 고친다, `ontology:write`) |
| `metric_analysis_save` | **분석을 이름 붙여 저장**(ADR 0118) — 그 인자로 지금 분석을 한 번 돌려 보인 뒤 저장한다. 결과는 저장하지 않고 열 때마다 다시 센다(저장은 내 것이어도 `ontology:write`). 다시 부르기는 `metric_analyze(saved=…)`, 지우기는 `config_delete(kind="metric_saved_analysis")` |
| `core_status` | **외부 공개(코어) 현황** — 공개 타입 · 읽을 수 있는 토큰 · 최근 수신, 그리고 **안 나가는 관계 종류 · 참조 속성**(사유 · 공개하면 나가는 타입). 시스템 관리자 |
| `workspaces` · `notices` · `webhooks` · `board` | **읽기만** — 부서 목록(트리) · 부서가 가진 것 · 가리키는 것, 공지, 웹훅 목록 · 보낸 기록, 게시판 글 · 댓글. 그 쓰기(부서 만들기 · 통폐합 · 공지 올리기 · 웹훅 다시 보내기 · 게시판 글쓰기)는 토큰에 안 열린다 — 「계정 · 부서 · 서버 관리는 어느 범위로도 안 열린다」, 게시판은 사람이 사람에게 쓰는 자리(사람이 화면에서) |
| `views` · `view_save` | **저장된 뷰** — 읽기 · 저장 · 고치기(부서와 함께 쓰는 뷰는 그 부서 관리자). 거르기는 `objects_list` 와 같은 모양 |
| `object_watch` · `object_years` | 객체 **지켜보기**(바뀌면 내 알림) · 내가 지켜보는 것 · 해마다 쓰는 축의 **연도 배정**(통째로 — 미리 보기 먼저) |
| `review_history` · `review_undo` | **검토함의 지난 결정** · 추천 정확도 · 최근 묶음 · 묶음 되돌리기(미리 보기 먼저) |
| `server_status` | **서버 상태**(판 · 스키마 · 디스크 · 백업 · 확장 · 정제 도구 키트) · 느린 경로 · 최악 사례 · 작업 소요(`performance`). 읽기만 — 확장 켜고 끄기는 화면에서. 시스템 관리자 |
| `export_start` | **파일로 내보내기**(객체 — 목록과 같은 거르기 · 관계) — 작업만 시작하고 파일은 사람이 화면의 「작업」 에서 받는다 |
| `data_rules` · `data_rule_save` | **데이터 규칙**(ADR 0120) — 「이 조건에 맞는 객체가 있으면 안 된다」 를 저장해 두고 밤마다 센다. 읽기는 규칙 · 위반 수(그 사람의 눈) · 위반 객체 · 확인 기록. 저장은 **두 번 부른다** — 표시 없이 부르면 미리 보기(지금 걸리는 수 · 예 · 주의)와 저장 표시만 돌려주고, **사람이 대화에서 「좋다」 고 한 뒤에** 같은 인자에 그 표시를 넣어야 저장된다(내용이 다르면 서버가 거절) |
| `object_actions` · `object_action_run` | **행동**(ADR 0121 2단계) — 타입에 정해 둔 변경 묶음(「단종 처리」 — 단계 = 단종 · 대체 부품 추가 · 부서에 알림)을 이름 하나로. 읽기는 이 객체에서 할 수 있는 행동(입력 · 무엇이 바뀌나 · 못 하면 까닭)과 실행 기록. 실행은 **두 번 부른다** — 표시 없이 부르면 해 보고 되돌린 미리 보기(바뀌는 칸 · 관계 · 알림 · 경고)와 실행 표시만 돌려주고, **사람이 대화에서 「좋다」 고 한 뒤에** 같은 입력에 그 표시를 넣어야 실행된다(입력이 다르거나 그 사이 객체가 바뀌면 서버가 거절). 상태 흐름의 「행동으로만」 걸음은 이 길로만 간다 |
| `config_delete` | **설정 지우기** — 지표 · 경보 · 저장한 분석(거기 남긴 결과도 함께) · 데이터 소스 · 뷰 · 장표 · 장표 틀 · 데이터 규칙. 미리 보기 먼저, 되살리는 길이 없다(위험 도구 — MCP 로는 시스템 관리자, 같은 자리를 REST 로 바로 불러도 토큰이면 시스템 관리자만) |
| `objects_census` | **전수 집계**(ADR 0079) — 묶음을 접거나 자르지 않고 전부, 묶음 합이 전체와 같은지의 검증값과 함께. 묶음이 많으면 작업이 만든다 |
| `table_infer` · `table_build` | **표에서 정의 제안받기** — 행 목록의 열마다 역할 · 종류를 제안(`table_infer`), 사람이 고친 열로 정의 스키마와 넣을 행을 만든다(`table_build`) |
| `ontology_propose` · `ontology_proposals` | **정의 제안**(ADR 0096) — 적용 대신 시스템 관리자의 검토함에 올리고, 올린 제안의 상태를 본다 |
| `ontology_check` | **정의 점검**(ADR 0092) — 지우거나 묶을 후보. 아무것도 안 바꾼다(시스템 관리자) |
| `ontology_rename` · `ontology_rename_option` · `ontology_retype` · `ontology_promote` | **정의 고치기** — 키 · slug 바꾸기(ADR 0093 · 0108), 고를 값 이름 바꾸기(저장값까지), 속성의 종류 바꾸기(저장값 변환, ADR 0007), 고를 값 → 코드표(참조 타입) 승격. 기본은 미리 보기 |
| `ontology_move` | **객체를 다른 타입으로 옮기기 · 타입 합치기**(ADR 0094) — 미리 보기 뒤 계획 작업 |
| `ontology_delete` · `ontology_restore` | 정의 하나 지우기(`?source=` 로 원천의 것도 — ADR 0090) · 정의를 그때의 모습(스냅샷)으로 되돌리기 — 위험 도구 |
| `objects_delete` · `object_restore` · `object_merge` | 객체 지우기(행은 남아 되살릴 수 있다 — ADR 0106) · 이력의 그 시점 값으로 되돌리기 · 같은 것 둘을 합치기 — 위험 도구(MCP 로는 시스템 관리자) |
| `attachment_upload_prepare` · `attachment_remove` | 사진 · 파일을 객체 · 자주검증 칸 · 문서의 그림 자리에 붙일 **curl 명령**(바이트는 MCP 를 안 지난다) · 붙은 첨부 떼기 |
| `graph_metrics` · `graph_query` | **그래프** — 밤에 센 지표(ADR 0067)를 한 번에 · 그래프 사본(Neo4j)에 Cypher 로 묻기(읽기만) |
| `rdf_schema` · `rdf_query` | 정의를 **OWL(Turtle)** 로 · **SPARQL** 로 묻기(읽기만 — SELECT · ASK) |

### 유효 기간과 기준일(ADR 0039)

관계 종류가 `effectivity` 면 선이 `valid_from`(포함) · `valid_to`(**제외** — 그날부터 무효)를 받는다
(반열린 [from, to) — 「3월 1일부터 바뀜」 을 앞 선의 끝날 = 뒤 선의 시작일 하나로 적는다). 읽는 도구
(`objects_list` · `objects_summary` · `object_get` · `object_tree` · `object_rollup` · `object_explode` · `graph_neighbors` ·
`graph_reach` · `graph_path` · `export_start`)는 **기준일 `as_of`**(비우면 오늘)를 받아 그날 유효한 선만 따라간다 —
유효 기간이 지난 선은 기본에서 빠진다. `object_get(all_periods=True)` 는 지난 · 앞으로의 선까지
(`period_state`). 날짜 밖의 적용 조건(옵션 · 시리얼)은 관계 칸으로 적되 조건으로는 아직 못 거른다.

### 계보와 낡음(ADR 0041)

관계 종류의 `lineage_source`(`src` · `dst` — 그 끝이 원천)가 **계보 관계**를, 타입의 `revision_key` 가
**개정 칸**을 정한다(둘 다 `ontology_import` · `ontology_schema` 에 실린다). 선은 맺는 순간 원천의 개정 ·
수정 시각을 박고(고정), 원천의 개정이 바뀌면 파생물이 **바로 낡음**, 그 아래가 **위에서 낡음**이다.
`object_lineage` 가 까닭 · 영향 범위를, 목록 조건 `f.lineage.eq=stale`(`direct` · `fresh`)이 한 타입의
낡은 것을 준다. `lineage_repin` 은 **사람이 정한 판단**(영향 없음 확인 · 다시 만들었음)을 적는 자리라
도구 설명이 AI 에게 스스로 고르지 말라고 한다 — 이 도구로 옮긴 고정은 되돌리는 도구가 없다. 위험
도구(`DESTRUCTIVE_TOOLS`)에는 넣지 않았다 — 값을 지우지 않고, 앞뒤 개정이 감사 · 이력에 남는다.

### 제안된 관계(ADR 0042)

**사용자가 사실로 말한 선은 `relation_add`, AI 가 추론 · 추출한 선은 `relation_propose`.** 제안은 따로
둔 표(`relation_proposals`)에 남아 확정 전에는 선을 읽는 어느 자리(트리 · 롤업 · 지표 · 코어 API · RDF ·
묶음)에도 안 섞인다. 확정은 화면 · 검토함(`proposed_relation`)에서 출발 객체를 수정할 수 있는 사람이
하고, 「관계 추가」 와 같은 길이라 개수 제약 · 순환 · 기간 겹침 · 계보 고정이 그대로 걸린다. 응답은 줄마다
`created` · `open` · `connected`(이미 이어짐) · `rejected_before`(거절된 적 있음 — `again` 으로만 다시) ·
`error`. `relation_proposal_decide` 는 위험 도구(`DESTRUCTIVE_TOOLS`)에 넣지 않았다 — 확정은 선 하나를
만드는 일로 `relation_add` 와 무게가 같고, 거절은 화면에서 다시 열 수 있으며, 철회는 제안한 사람의
작업 거리만 지운다. 대신 도구 설명이 「사람이 정한 것만 — 네가 제안한 것을 네가 확정하지 마라」 를 말한다.

### 왜 타입마다 도구를 안 만드나

타입 20개에 도구가 80개가 되고, **도구 목록이 길수록 모델은 엉뚱한 것을 고른다.**
도구는 타입 수와 상관없이 고정하고 `ontology_schema` 하나가 「지금 무엇이 있고 각 타입이 무엇을
받는가」 를 말한다 — **동적인 것은 도구가 아니라 스키마다.**

검증도 권한도 백엔드가 한다. 여기에 규칙을 두면 **MCP 로는 되는데 화면에서는 안
되는** 상태가 생기고, 그때 어느 쪽이 맞는지 알 방법이 없다.

## 헤매지 않게 두는 장치

도구를 늘리는 것만으로는 AI 가 잘 돌지 않는다. **틀린 답을 그럴듯하게 내는 자리**를
막는 장치가 따로 있다.

| 겹 | 무엇 | 어디 |
| --- | --- | --- |
| 상시 문맥 | 「하려는 일 → 부를 것」 표와 지켜야 할 셋 | `server.py` 의 `instructions` |
| 주문형 가이드 | 주제별 안내 — **서버가 최신본을 쥔다** | `get_guide` · `guide/GUIDE.md` |
| 해소 강제 | 이름이 하나로 안 정해지면 **판정을 준다** | `object_resolve` |
| 모름·빈 결과 구분 | 0건이 「없어서」 인지 「안 보여서」 인지 「조건이 좁아서」 인지 | `objects_list` 의 `diagnosis` |
| 쓰기 방어 | 이름이 여럿에 맞으면 **거절한다** | 백엔드(`bulk.py` 의 참조 풀이) |
| 위험 도구 | 지우기 · 되돌리기 · 계획 적용은 **시스템 관리자만**(미리 보기도) | `server.py` 의 `_admin_only` |
| 못 찾은 말 | 아무것도 못 찾은 이름을 모아 사람이 별칭으로 붙이면 **다음부터 찾힌다** | `alias_candidates` · `alias_candidate_apply` |
| 측정 | 실제로 덜 헤매게 됐는지 | `eval/score.py` |

## 측정 — `eval/`

고친 것이 도움이 됐는지는 **수로만 안다.** 자취를 켜고(기본은 꺼짐) 시나리오를 시킨 뒤
점수를 본다:

```bash
MCP_TRACE_FILE=~/mcp-trace.jsonl ./venv/bin/python server.py
# 시나리오는 eval/cases.md — 고치기 전과 후에 같은 것을 시킨다
./venv/bin/python eval/score.py ~/mcp-trace.jsonl --baseline 지난주.jsonl
```

자취에 남는 것은 **도구 이름 · 시간 · 판정 · 수**뿐이다. 객체 이름도 속성 값도 안
남긴다 — 남기면 그 파일 자체가 유출 경로가 된다.

**CI 에 넣지 않는다.** AI 의 답은 같은 물음에도 흔들리고, 흔들리는 수로 빌드를 막으면
사람은 그 시험을 끄는 법부터 배운다.

## 의존 — 범위와 잠금 (ADR 0113)

`requirements.txt` 는 **범위**(`mcp>=1.27,<2`)이고, 실제로 까는 것은 **잠금**(`requirements.lock` — 판과 해시까지
고정)이다. CI · 번들(휠 받기) · `deploy.sh`(휠 깔기)가 모두 잠금으로 `--require-hashes` 설치를 하므로, CI 가 시험한
판이 운영에 그대로 깔린다. 잠금은 운영 서버의 파이썬(3.12)으로 푼다.

```bash
./mcp_server/lock.sh              # 범위를 고쳤을 때 — 있는 고정은 되도록 둔다
./mcp_server/lock.sh --upgrade    # 범위 안의 최신으로 — 의존의 보안 고침을 받을 때
```

`tests/test_lock.py` 가 「고정마다 해시가 있다 · 잠금의 판이 범위 안이다 · 잠금을 푼 파이썬이 번들의 파이썬이다」 를
본다. `tests/test_paths.py` 는 도구가 부르는 REST 경로와 메서드가 `backend/openapi.json` 에 있는지 **코드를 읽어**
대조한다 — 도구 시험은 가짜 백엔드로 돌아 경로가 사라져도 통과하기 때문이다.

## 운영 배포

릴리스 번들의 `deploy.sh install`/`update` 가 **이 서버까지 자동 설치**한다 — 별도
venv 생성 + (번들에 동봉된 휠로) 오프라인 pip 설치 + `<slug>-mcp` systemd 서비스
기동까지. 번들은 잠금의 휠을 운영 서버 모양(파이썬 3.12 · linux x86_64)으로 받고, 못 받으면 빌드를 멈추며, 받은
휠만으로 깨끗한 venv 에 깔아 도구 목록이 소스와 같은지 본다. 자세한 것은
[운영 배포 가이드](../deploy/README_OPERATOR.md)의 「MCP 서버」.

## 시험

`mcp` 를 백엔드 venv 에 깔지 않는다(HTTP 스택이 바뀌어 그쪽 시험이 흔들린다).

```bash
cd mcp_server && python3.12 -m venv venv && ./venv/bin/pip install --require-hashes -r requirements.lock
./venv/bin/pip install pytest -r ../pipeline/requirements.txt
cd .. && mcp_server/venv/bin/python -m pytest mcp_server/tests
```

진짜 앱에 붙여 보는 시험은 백엔드 쪽에 있다(`backend/tests/api/test_mcp_tools.py`) —
가짜 `mcp` 로 도구 함수만 꺼내 TestClient 앱에 흘려보낸다. 라우터·권한·검증이
통째로 돈다.

## 겪게 될 것

| 증상 | 원인 |
| --- | --- |
| `ModuleNotFoundError: No module named 'mcp'` | venv 를 안 만들었거나 다른 python 으로 띄웠다. `./venv/bin/python server.py` |
| `claude mcp list` 에서 ✘ Failed | 서버가 안 떠 있다. 이 폴더에서 `server.py` 를 먼저 띄운다 |
| 도구가 `… → HTTP 401: [APP-AUTH-0100]` 로 실패 | 헤더가 안 갔다. `claude mcp add` 에 `--header "Authorization: Bearer ..."` |
| 도구가 `… → HTTP 401: [APP-AUTH-0101]` 로 실패 | 토큰이 폐기 · 만료됐다. 「내 정보」 에서 새로 발급(게이트웨이로 붙었으면 게이트웨이가 스스로 다시 받는다 — 그래도 실패하면 그 사람이 승인된 계정이 없거나 정지) |
| 도구가 `[APP-AUTH-0106] ... 범위가 없습니다` | 토큰 범위 부족. 「내 정보」 에서 범위를 넓혀 다시 발급 |
| `[APP-AUTH-0109] ... 시스템 관리자만 합니다` | 삭제 · 병합 · 복원 · 일괄 수정 · 계획의 적용 · 취소 같은 위험한 쓰기를 시스템 관리자가 아닌 사람의 토큰으로 REST 를 바로 불렀다 — 서버도 막는다(MCP 의 위험 도구와 같은 자리). 화면에서 하거나 시스템 관리자에게 요청한다. 정제 키트의 적용(묶음 가져오기 · 되돌리기 · 문서 올리기)은 막지 않는다 |
| 사진 업로드가 「들어온 주소를 알 수 없거나 주소의 모양이 아니어서」 로 실패 | 들어온 `Host` 가 호스트 이름[:포트] 모양이 아니다. `.env` 에 `MCP_PUBLIC_URL`(`<앱 주소>/mcp`)을 적는다. `X-Forwarded-Host` 만 넘기는 프록시 뒤면 MCP 유닛에 `MCP_TRUST_PROXY=1` |
| 421 `Invalid Host header` | 비-localhost 로 열었다. `MCP_ALLOWED_HOSTS` 를 지정하거나 비워 둔다(server.py 주석) — HWAX 게이트웨이가 부르는 주소는 포트까지 |
