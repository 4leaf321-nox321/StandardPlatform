<!-- StandardPlatform MCP 사용 가이드 — **서버가 쥔다.**

로컬 스킬(~/.claude/skills)에 본문을 두면 사람마다 복사 시점이 달라 낡는다.
그래서 본문은 여기 두고 로컬엔 짧은 스텁만 남긴다. `get_guide(topic)` 이 여기서
읽어 준다. 이 파일만 고치면 모두에게 즉시 반영된다(서버 재시작도 필요 없다).

주제 구분자: `<!--@ 주제이름 -->`. 순서는 상관없다. -->
GUIDE_VERSION: 2026-12-19a

<!--@ overview -->
## 무엇을 하려는가 → 어떤 도구

| 하려는 일 | 도구 | 주의 |
|---|---|---|
| 지금 무엇이 정의돼 있나 | `ontology_schema` | **다른 도구보다 먼저** |
| 내가 누구고 어느 부서인가 | `whoami` | `object_create` 의 `workspace_slug` 는 여기서 — 짐작하지 않는다 |
| **이 플랫폼이 무엇을 담나 · 같은 도구의 플랫폼이 여럿** | `whoami` 의 `platform` · `get_guide(topic="platforms")` | 0건은 「이 플랫폼에는 없다」 — 다른 플랫폼에 있을 수 있다 |
| 이 플랫폼의 자기소개 적기 | `platform_profile` → `platform_profile_update(apply=false)` → 사람 확인 → `apply=true` | **시스템 관리자만.** 로그인 없이 읽힌다 — 비밀을 적지 않는다 |
| **여러 도구를 엮거나 처음 보는 꼴의 질문** — 「작년 국가별 접수 수」 「모델마다 불량률 추이」 | 먼저 `call_examples(question=<물은 말 그대로>)` | 이 설치에서 사람이 맞다고 확인한 「질문 → 호출」(ADR 0111) — 짜임을 본뜨고 값(이름 · 날짜 · `$ref`)은 이 질문에 맞게. `stale` 이면 본뜨지 않는다. 비면 평소대로. **사람이 답이 맞다고 말하면** `call_example_save(question, calls)` 로 남긴다(시스템 관리자만, 헤맨 호출은 뺀다) |
| **어느 타입에 있는지 모른다** | `search(q)` | `types[]` 가 타입별 건수. 타입을 알면 `objects_list` · `object_resolve` |
| **어디를 빼고 찾기** — 「스마트폰 군만 빼고」 | `search(q, exclude_types=[…], exclude_groups=[…])` | 타입 · 인터페이스 · 묶음 slug 는 `ontology_schema` 에서. 모르는 이름은 `[SEARCH-0001]`, 답의 `excluded` 가 뺀 것 |
| 원천(엑셀 · PPT · PDF · Word)을 정제해 온톨로지로 만들기 전에 | `get_guide(topic="modeling")` | **무엇을 타입 · 속성 · 관계로 만드나** — 판단이 서지 않으면 만들지 않는다 |
| 타입·속성·관계 종류를 만들거나 고치기 | `ontology_import(apply=false)` → 사람 확인 → `apply=true, expected_fingerprint=<미리 보기의 fingerprint>` | 미리 보기를 건너뛰지 않는다. 그 사이 계획이 바뀌면 ONTOLOGY-0114 — 다시 미리 보고 사람에게 |
| **정의를 제안하기**(시스템 관리자가 아니다 · 문서에서 뽑은 정의를 관리자가 확인해야 한다) | `ontology_propose(schema, note=, origin_ref=)` → 나중에 `ontology_proposals` | 아무것도 안 바꾼다. 관리자가 검토함에서 계획을 읽고 적용 · 거절한다. `note` 에 근거(어느 문서의 무엇)를 꼭 |
| **표(엑셀 · CSV)로 기록 타입을 만들고 축에 잇기** | `table_infer(rows)` → 사람 확인 → `table_build` → `ontology_import` → `objects_import` | **시스템 관리자만.** 참조 후보를 스스로 확정하지 않는다 — `one` · `many` · `none` 과 못 찾은 견본을 보인다 |
| 정의 정리 — 안 쓰는 속성 · 빈 타입 · 따로 있는 같은 속성 찾기 | `ontology_check()` → 줄마다 `next` 의 미리 보기 → 사람 확인 | **시스템 관리자만.** 후보일 뿐 — 목록을 사람에게 보이고 하나씩. 한꺼번에 지우지 않는다 |
| 정의 지우기(묶음 · 타입 · 인터페이스 · 관계 종류 · 속성) | `ontology_delete(apply=false)` → 사람 확인 → `apply=true` | **시스템 관리자만.** `blocking` 은 우회하지 않는다 — 먼저 할 일을 사람에게. 원천이 잠근 정의(`managed_by`)는 그 원천이 제 것을 치울 때만 `source=<그 이름>` |
| 키 · slug 바꾸기(`w` → `weight`, `part2` → `part`, 관계 `rel1` · 인터페이스 · 공통 속성 · 관계 속성) | `ontology_rename(apply=false)` → 사람 확인 → `apply=true, expected_fingerprint=<계획의 fingerprint>` | **시스템 관리자만.** 보이는 이름은 `ontology_import` 의 label — 이것은 주소 · 인자에 박히는 이름이다. `warnings` 의 바깥 자리(키트 · 레시피 · 수신 시스템)를 사람에게 함께 |
| 같은 개념의 두 타입 합치기(`협력사` 300건 → `공급사`) | `ontology_move(apply=false)` → 사람 확인 → `apply=true, expected_fingerprint=<계획의 fingerprint>` | **시스템 관리자만.** 칸 대응(`fields`)과 버림 · 겹치는 객체 병합은 **사람이 정한 것만** |
| 속성 종류 변경 · 고를 값 이름 변경 · 코드표 승격 | `ontology_retype` · `ontology_rename_option` · `ontology_promote` — 모두 `apply=false` 먼저 | 저장값도 함께 바뀐다. 대체 값은 **사람이 정한 것만** |
| 정의를 그때로 되돌리기 | `ontology_restore()` → 스냅샷 고르기 → `ontology_restore(id)` → 사람 확인 → `apply=true, expected_fingerprint=<계획의 fingerprint>` | 그 뒤에 새로 만든 정의는 안 지운다 |
| **이름으로 무언가를 가리킨다** | `object_resolve(type_slug, name)` | `candidates` 면 **고르지 말고 사람에게 묻는다** |
| 이름 **여럿**을 한 번에 | `objects_resolve_many(type_slug, names)` | 여러 줄을 넣기 전에 한 번. 왕복이 줄 수만큼 늘지 않는다 |
| 객체 찾기 | `objects_list(type_slug, q=, properties=, conditions=)` | 화면과 같은 거르기. **0건이면 `diagnosis` 를 읽는다** |
| **목록을 끝까지 다 받기** — 수천 · 수만 줄 | `objects_list(cursor="start", limit=2000)` → 응답의 `next_cursor` 를 그대로 다음 `cursor` 로 | `offset` 으로 넘기면 뒤로 갈수록 느려진다(2,000만 건 표). 커서는 id 차례 · 전체 수는 첫 쪽에서만(ADR 0079). **세려면 받지 말고 통계 · 전수 집계** |
| **긴 글(백서 · 위키 페이지) 읽기 · 쓰기** | `document_read` → `document_write(body, base_revision)` · 판 목록 `document_revisions` · 판 · sha256 만 `document_read(body=False)` | 문서 속성(`data_type: document`)만. **읽은 판을 `base_revision` 으로** — 그사이 바뀌었으면 거절된다(덮어쓰지 않는다). 객체는 `[이름](/o/<타입>/<id>)` 링크로 가리킨다. **로컬 파일(Word 에서 꺼낸 것 · 여러 건)은 옮겨 적지 않는다** — 정제 키트의 `document_push` |
| **이 객체가 나온 문서**(회의록 · 보고서 · 백서) | `object_mentions(object_id)` — 링크 · 연결한 이름(문장과 함께), 확인 전은 `unconfirmed` 로 따로. 확인 전을 정하기는 `review_list(kind="document_name")` → `review_decide`(사람 확인 뒤) |
| 여러 타입을 한 개념으로 — 「설비 전부」 | `objects_list(<인터페이스 slug>)` · `objects_summary(<인터페이스>, group_by="type")` | **읽기만.** 줄의 `type_slug` 가 실제 타입 — 상세 · 고치기는 그것으로 |
| 몇 건인가 — 부서별·등급별·개발사 국가별 | `objects_summary(type_slug, group_by=, conditions=)` | **목록을 받아 직접 세지 않는다.** 「(비어 있음)」·「그 밖에」·`overlap` 을 함께 말한다 |
| **비율 · 추이 · 코호트** — 「판매월별 누적 인입률」 「생산월 x 공장별 건수」 | `metric_list` → `metric_query(slug, shape=)` | **미리 세어 둔 값**이다 — `computed_at` · `stale` · `overlap` 을 함께 말한다. 없으면 `metric_define(apply=false)` 로 제안 |
| **성격으로 분류한 구성비 추이** — 「제품결함 · NTF · 고객과실 · SW 의 몫이 어떻게 바뀌나」 | `metric_list` 의 `dims[].kind="rule"` → `metric_query(slug, shape="series", split=<규칙 기준>, composition=true)` | 성격은 사람이 정한 **규칙**이 붙인다 — 네가 기록을 받아 가르지 않는다. 규칙 기준이 없으면 `metric_define(apply=false)` 로 제안(`get_guide(topic="metrics")` 의 「규칙 기준」) |
| **세어 둔 수에서 추론** — 「B10 수명」 「전작보다 나빠졌나」 「관리도 신호」 「언제 바뀌었나」 「몰려 있나」 | `metric_list` 의 `analyses` → `metric_analyze(slug, recipe, options=)` | **셀을 받아 직접 계산하지 않는다.** `caveats` 를 그대로 전하고, `unreachable` 인 B수명은 값이 없다 — `get_guide(topic="metrics")` 의 「분석」 |
| **전작의 몇 배인가** — 「새 모델 인입률이 전작의 몇 배 · 시장마다 전부」 | `metric_analyze(slug, "ratio", options={"target", "reference_via", "by"})` | 배율은 **95% 구간과 함께**. `by` 는 값 **전부**(시장 전수표). `unclear` 는 「같다」 가 아니다(ADR 0082) |
| **요즘 무엇이 울렸나** — 「내 경보」 「새로 나빠진 모델 있나」 | `metric_alerts(slug=)` · 경보 하나는 `alert_id`(`check=True` 면 지금 확인) | 발생은 「그때 처음 본 결론」 — 지금도 그런지는 `metric_analyze` 로 |
| **이름 붙은 분석** — 「대책 효과 분석 다시」 「저장해 둔 그 관리도」 · 「이 인자로 저장해 둬」 | `metric_list` 의 `saved_analyses` → `metric_analyze(slug, saved=id)` · 저장은 `metric_analysis_save(apply=false)` → 사람 확인 → `apply=true` | 결과가 아니라 **인자**를 저장한다 — 열 때마다 지금 셀에서 다시 센다. `problem` 이 있으면 지표 정의가 바뀌어 안 맞는다 — 그 까닭을 전한다. 부서와 함께(`workspace`)는 그 부서 관리자만, 사람이 그렇게 말했을 때만. 지우기는 `config_delete(kind="metric_saved_analysis")` |
| **「나빠지면 알려 줘」** — 경보 걸기 · 이름 · 끄기 | `metric_alert_save(apply=false)` → 사람 확인 → `apply=true` | 미리 보기가 지금 분석을 한 번 돌려 보인다. 인자는 못 고친다 — 새로 걸고 옛 것은 `config_delete(kind="metric_alert")` |
| **요즘 뭐가 이상한가 · 무엇부터 볼까** | `insights()` → 근거는 `metric_analyze` 로 같은 인자 | 플랫폼이 스스로 훑은 **후보**다 — 「몇 배 · 몇 건」 · q · 잠정을 그대로 옮기고 원인을 단정하지 않는다. 비었다고 「이상 없음」 이 아니다(그 지표의 셀이 든 부서를 다 봐야 보인다). 결론마다 `url`(그 분석 화면)을 함께 |
| 「그건 확인했어」 · 지금 다시 훑기 · 잡음뿐인 지표 끄기 | `insight_manage(action="dismiss" · "restore" · "scan" · "mute" · "unmute")` | **시스템 관리자.** 모두 되돌릴 수 있다. 사람이 확인했다고 한 결론만 내린다 — 네 판단으로 내리지 않는다 |
| 「이 지표에 뭐가 새로 서면 알려 줘」 · 알림 그만 | `insight_manage(action="watch" · "unwatch", metric=)` · 켠 것은 `insights(watching=True)` | **사람 자신의** 알림 받기(ADR 0109) — 훑기 한 번에 한 통, 판정 유보는 풀릴 때. 그 지표의 결론이 보이는 사람만 켠다. 사람이 말한 지표만 |
| 지표 값이 이상하다 · 언제 셌나 · 왜 그대로인가 | `metric_runs(slug)` → (시스템 관리자) `metric_recompute(slug)` | 실패한 계산은 옛 값을 두고 이유를 남긴다. 평소에는 타이머가 바뀐 기간만 센다 — `mode` · `note` |
| 지표를 **부서 홈**에 올리기 · 내리기 | `metric_home(slug, workspace_slug, split=)` · `remove=true` | **그 부서 관리자만.** 홈은 부서 모두가 보는 자리 — 사용자가 올리자고 한 것만 |
| 다른 타입의 칸으로 거르거나 세기(「미국 기업이 만든 툴」 · 「모델의 과제의 프로젝트별 건수」) | `object_fields` → 주소를 `conditions`·`group_by` 에 | 두 걸음까지 준다. 주소를 추측하지 않는다 |
| **「X 만」 · 「X 가 없는」** — 「공급사 S 만 대는 부품(단독 공급)」 「부품 X 만 든 제품」 「S 가 대지 않는 부품」 | `conditions` 의 `eq` + 제외 묶음의 `ne`(같은 관계 묶음) — 「다른 타입의 칸」 의 `ne` | `ne` 는 자리마다 뜻이 다르다 — 관계 자체의 `ne X` 는 「X 가 하나도 없다」 라 `eq X` 와 함께 걸면 늘 0건. 두 목록을 받아 빼지 않는다 |
| **몇 개 이어졌나로** — 「공급사가 하나뿐인 부품」 「부품이 열 개 넘는 제품」 「불합격 시험이 8건 이상인 모델」 | `conditions` 의 `count_eq` · `count_gte` · `count_lte`(관계 자체 · 나를 가리키는 것 · 참조 칸) — 「무엇이」 몇 개면 같은 `"edge"` 묶음에 그 조건을 함께 | 서로 다른 상대를 센다. **하나씩 열어 세지 않는다** · 기록을 받아 세지 않는다(`find` 의 「개수」) |
| **앞 목록의 결과로 다시 거르기** — 「EU 판매 모델에 든 부품 전부」 「한국 업체 부품이 든 제품」 | 조건의 값 대신 `"from": {"type", "conditions"}`(부분 목록 — `in` · `under` · `above`) | **앞 목록의 id 를 받아 다시 넣지 않는다** — 서버가 한 번에 세운다(10만 개까지) |
| **이것을 담은 것 전부** — 「부품 X 를 담은 모델」 「이 어셈블리가 들어간 상위 전부」 | `objects_list(<위 타입>, conditions=[{"field": "id", "op": "above", "value": <X id>}])` | 트리는 X 의 타입의 것(구성) — 위 타입에 트리가 없어도 된다. 수량 · 경로까지면 `object_explode(mode="where_used")` |
| **N건 이상인 것 전부** — 「기록이 8건 넘는 모델 전부」 | `objects_summary(group_by=<그 칸>, min_value=8, limit=500, offset=)` 또는 위 「몇 개 이어졌나」 | 막대는 기본 30개에서 접힌다 — `groups` 까지 쪽으로. 문턱 아래는 `below_*` |
| **표가 답인 수 — 묶음 전부** — 「시장 165곳 각각의 건수」 「모델 3천 개마다 몇 건」 | `objects_census(type_slug, group_by=)` | 접지도 자르지도 않는다 · **`check`(묶음 합 = 전체?)를 함께 말한다**. 5,000 묶음이 넘으면 작업 — `cursor=<next_cursor>` 로 이어 받는다(ADR 0079) |
| **선의 값으로 거르기** — 「부품 X 가 4개 이상 들어간 제품」 「옵션 B 에서만 들어가는 부품」 | `object_fields` 의 `edge: true` 주소(`out.<관계>~<관계 속성>`) → `conditions`(같은 선이면 `"edge": <번호>` 로 묶기) | 안 묶으면 조건마다 「이어진 것 중 하나라도」 — **다른 선끼리 맞아도 걸린다** |
| **목록에 상대의 값도** — 「제품마다 기본 모델 이름」 「모델마다 기록 몇 건(20건까지)」 | `objects_list(columns=[<주소>…])` | **줄마다 `object_get` 하지 않는다.** 칸마다 20개까지 · `more` 면 더 있다(수는 `objects_summary`) |
| 객체 하나 자세히(관련 객체까지) | `object_get` | 긴 글 칸은 6,000자씩 — `clipped` 면 `text_from` 으로 이어 읽는다 |
| **보고서에 묻기** — 「모델 X 의 강성 해석 보고서」 「지난 분기 CAE 보고서 요지」 | `get_guide(topic="reports")` → `objects_list(<보고서 타입>, q=)` → `object_get` | 목록의 본문은 앞부분뿐. 답에 원문 주소(`url`)를 붙이고, 「원본에서 내려감」 이면 그렇게 말한다 |
| **비슷한 과거 사례** — 「이 이슈와 비슷한 보고」 「이 부품 · 메커니즘 조합을 다룬 것」 | `objects_similar(type_slug, object_id=)` 또는 `tags={참조 칸: [id]}` | 축 태그가 겹친 것 — 드문 태그가 겹칠수록 위. `shared`(왜 비슷한가)를 함께 말하고, 본문 비교는 `object_get` 으로 읽어서 |
| 언제 누가 무엇을 바꿨나 — 이 객체 | `object_history` | 되돌리기는 `object_restore(entry_id)` — **시점은 사람이 정한다** |
| **이 값은 어디서 왔나** — 「이 개발사 값의 출처」 「근거 문서 · 쪽」 | `object_get(evidence=True)` · 기록마다는 `object_history` 의 `evidence` | 칸마다 그 칸을 마지막으로 바꾼 줄의 근거(파일 · 시트 · 행 · 쪽 · 인용 · 확신도, ADR 0110). 값을 옮길 때 근거를 함께 말한다. `evidence` 가 null 이면 **근거 없이 바뀐 값**(화면 · MCP 로 수정) — 사유는 `object_history` 의 `reason` |
| 어제 무슨 일이 있었나 — 전체 · 「지난주에 정의를 누가 바꿨나」 | `audit_recent(group=, actor=, since=, until=)` | **부서 관리자 이상.** 일의 묶음 · 사람 · 날짜로 거르고, 사람에게는 `action_label` 로 전한다. 대상의 이름으로는 못 거른다 — 객체 하나면 `object_history` |
| 계층(트리)을 한 단계씩 | `object_tree(parent=)` | **깊이 전부**는 `objects_list(conditions=[{"field": "id", "op": "under", "value": <id>}])` — 그 객체와 그 아래 전부 |
| **그 날짜의 구성** — 「3월 기준 BOM」 「예전에 들어 있던 부품」 「다음 달부터 바뀌는 것」 | 트리 · 목록 · 통계 · 롤업 · 그래프 · 길 도구의 `as_of="YYYY-MM-DD"` · `object_get(all_periods=True)` | **기본은 오늘**이라 유효 기간이 지난 선은 안 보인다 — 「없다」 로 답하기 전에 그때의 날짜로 다시 묻는다. 답에 「○월 ○일 기준」 을 붙인다(`relations` 주제) |
| **이것과 이어진 것들**(한 걸음 너머) | `graph_neighbors(object_id, depth=, relations=, types=, direction=)` | 화면의 지식 그래프와 같은 길. `direction="in"` 이면 나를 가리키는 쪽만. **`truncated` 면 잘린 것** — 좁혀서 다시 |
| **이것에 기대는 것 전부**(영향 범위) — 「이 부품이 바뀌면 무엇이 흔들리나」 | `graph_reach(object_id, relations=[...], direction="in")` | 고른 관계 · 참조 칸만 **끝까지**(20단) 거꾸로. `by_type` · `levels` 를 먼저 읽는다. **`truncated` 면 전부가 아니다.** 트리 · BOM · 계보로 정해 둔 관계면 그 도구가 먼저 |
| **두 객체가 어떻게 이어져 있나** | `graph_path(source_id, target_id, max_depth=, relations=, types=)` | 가장 짧은 길들. **`truncated` 면 「없다」 가 아니라 「찾다가 멈춤」** — 좁혀서 다시 |
| 어느 타입에서 어디로 갈 수 있나 | `graph_overview` | 관계 이름을 짐작하지 않는다 — 질의를 쓰기 전에 |
| **전체를 훑는 그래프 물음** — 「가장 많은 모델이 기대는 부품」 「함께 엮이는 무리」 「구성이 비슷한 모델」 「빠지면 무리가 끊기는 다리」 | `graph_metrics(action="status")` → `top` · `object` · `clusters` · `cluster` | **밤에 센 사본**(ADR 0067) — `run.computed_at` 을 함께 말한다. 모델마다 펼쳐 세지 않는다(5,000번). 판이 없으면 「아직 안 셌다」 지 「없다」 가 아니다(`relations` 주제의 「밤에 센 그래프 지표」) |
| **SPARQL 로** — 「SPARQL 로 보여 줘」 「다른 시스템에서 SPARQL 로 묻고 싶다」 「설비(상위 클래스)인 것 전부」 | `rdf_schema` → `rdf_query` · 바깥 시스템은 `/api/rdf/sparql`(표준 SPARQL 1.1 Protocol) | 엮어 묻기는 `graph_query` 가 먼저. 답의 `source=copy` 면 밤에 세운 사본 — `copied_at` 을 함께, 길을 **부분 질의로 먼저** 쓴다(`sparql` 주제) |
| **관계 여럿을 제멋대로 엮는 물음** — 「불합격 8건 이상 모델의 BOM 중 최근 설계 변경 부품의 공급사 순위」 「이 공급사 부품이 든 모델이 팔리는 시장의 서비스 건」 | `graph_query(action="status")` → `schema` → `query`(Cypher 읽기 한 문장) | **밤에 실은 사본**(설치마다 Neo4j) — `copy.copied_at` 을 함께 말한다. 한 객체에서 출발 · 조건으로 세기는 SP 도구가 먼저(지금 값). 이름은 `schema` 에서, 걸음 상한(`*1..20`)을 꼭 (`relations` 주제의 「그래프 사본」) |
| 지우기·합치기 전에 무엇이 걸렸나 | `object_references` | 안 보이는 것은 수만(조회를 부서로 좁힌 설치) |
| 어셈블리 총 무게처럼 「아래 전부」 의 합 | `object_rollup` | `missing` 을 함께 말한다. `weighted` 면 수량 반영(총수량만큼 셌다) |
| **제품 하나에 이 부품이 몇 개** · 「이 부품은 어디에 쓰였나」 | `object_explode(mode="summary"·"indented"·"where_used", as_of=)` | 관계의 수량을 경로 따라 곱한다. `totals.missing`(수량 없음 — 1개로 셈) · `hidden` · `truncated` 를 함께 말한다. `quantity_key` 가 비었으면 「수량 칸이 없어 모두 1개로 셌다」 |
| **무엇에서 만들어졌나 · 낡았나** — 「이 결과는 어느 도면 기준?」 「도면이 바뀌면 무엇을 다시 봐야 하나」 | `object_lineage` · 한 타입에서 낡은 것만은 `objects_list(conditions=[{"field": "lineage", "op": "eq", "value": "stale"}])` | `reasons` · `impact` 를 그대로 옮긴다. 풀기(`lineage_repin`)는 **사람이 정한 뒤에만** — 위에서 낡음은 원천부터(`relations` 주제) |
| **요즘 챙길 것** — 승인 대기 · 실패한 작업 · 멎은 지표 · 동기화 실패 | `server_maintenance` | 홈의 「남은 일」 과 같다. 보는 사람의 권한대로 |
| 내 알림 — 지켜보는 것이 바뀜 · 경보 · 내 작업이 끝남 | `notifications(unread_only=)` | 읽음 처리는 안 한다(사람이 화면에서 본 것으로 둔다) |
| 무엇이 나빠지고 있나(필수값·고아·끊긴 참조·중복) | `quality_report` | 볼 수 있는 것만 |
| **데이터 규칙** — 「규칙 위반 뭐 있어?」 · 「양산인데 규격서 없는 부품은 없어야 해 — 규칙으로 걸어 둬」 | 읽기 `data_rules(type_slug=, rule=)` · 저장은 `data_rule_save(...)`(표시 없이) → **사람 확인** → 같은 인자에 `confirm=` | 조건은 `objects_list` 와 같은 문법이고 **맞으면 위반**이다. 날짜에는 `today-30d` 같은 오늘 기준을 쓴다. **저장 표시는 사람이 그 미리 보기에 「좋다」 고 한 뒤에만 넣는다** — 짐작으로, 앞서 다른 규칙에 받은 「좋다」 로 넣지 않는다. 범위를 말하지 않았으면 전사 · 부서를 묻는다. 고치기 · 끄기는 화면, 지우기는 `config_delete(kind="data_rule")` |
| **행동** — 「이 부품 단종 처리해 줘」 · 「검토 요청 올려」 | `object_actions(object_id)` → `object_action_run(...)`(표시 없이) → **사람 확인** → 같은 입력에 `confirm=` | 타입에 행동(`types[].actions`)이 있으면 칸을 하나씩 고치지 않고 행동으로 한다. **실행 표시는 사람이 그 미리 보기에 「좋다」 고 한 뒤에만 넣는다.** `can_run` 이 거짓이면 `why` 를 전한다 |
| **상태 흐름이 있는 칸 바꾸기** — 「단계를 양산으로」 「개발로 되돌려」 | `ontology_schema` 의 `types[].flows` 를 먼저 보고 → `object_update` | 지금 값에서 갈 수 있는 값(`steps` 의 `from` 이 지금 값인 걸음)을 사람에게 말한다. `block` 이면 흐름 밖은 `[FLOWS-0001]` 로 거절되고 **토큰으로는 넘지 못한다** — 그 객체의 관리자가 화면에서 사유를 적고 저장한다고 전한다. 사이 값을 거쳐 가며 맞추지 않는다. `warn` 이면 저장되고 답의 `flow_warnings` 를 전한다 |
| **어디부터 채우나** — 「지금 무엇을 먼저 채워야 하나」 | `fill_priorities(type_slug=)` | 쓰는 곳(필수 · 지표 · 코어 공개 · 뷰)으로 가중한 줄. `gain` · `link` 를 함께 전하고, `estimated` 면 「약」 을 붙인다 |
| **못 찾은 이름을 별칭으로** — 「이걸로는 왜 안 찾혀?」 | `alias_candidates` → 사람 확인 → `alias_candidate_apply(action="attach", object_id=, apply=true)` | `suggestions` 는 짐작 — **어느 객체인지 사람이 정한다.** 아닌 말은 `ignore` |
| **판단을 기다리는 일 한꺼번에** — 「검토할 것 뭐 있어?」 「확실한 것은 추천대로 해」 | `review_list` → 사람 확인 → `review_decide(..., apply=false)` → 사람 확인 → 같은 인자에 `apply=true, fingerprint=` | 별칭 후보 · 검수 대기 별칭 · 병합 후보 · 지워진 것을 가리키는 칸 · 낡은 파생물을 한 곳에서. **추천대로 모두(`recommended=True`)는 사람이 그러라고 했을 때만.** 병합은 복원이 없다 |
| 객체 하나 만들기 | `object_create` | 정의에 없는 속성 키는 거절된다 |
| 객체 고치기 | `object_update` | **보낸 키만** 병합. 비우려면 `null`. 식별자 · 상태 · 유효 연도 · 별칭도 — 유효 연도를 비우려면 `clear=["valid_to_year"]` |
| **사진 · 파일 붙이기** | `attachment_upload_prepare` → 셸에서 `curl` | **파일을 읽거나 base64 로 옮기지 않는다** — 바이트는 셸이 직접 올린다. 셸이 없으면 사람에게 화면에서 |
| 잘못 붙인 첨부 떼기 | `attachment_remove(attachment_id)` | 사람이 떼라고 한 것만 |
| 객체 지우기(하나 · 여럿) | `objects_delete(apply=false)` → 사람 확인 → `apply=true` | 가리키는 것이 있으면 그 줄은 거절(`block`). `detach` 는 사람이 고른 뒤에만. 그만 쓰는 것이면 `status="deprecated"` |
| 같은 것이 둘 — 합치기 | `object_merge(apply=false)` → 사람 확인 → `apply=true` | **되돌리기 없음.** 어느 쪽이 남을지는 사람이 정한다 |
| 여러 객체의 **한 칸**을 같은 값으로 | `bulk_edit(apply=false)` → `apply=true` | `batch_id` 를 사용자에게 알린다 — `bulk_edit_undo` 가 통째로 되돌린다 |
| 정제 도구가 만든 묶음(정의 · 객체 · 관계)이 어떻게 들어갈지 | `bundle_import(bundle)` → 사람 확인 → `job_apply` | **넣는 것은 사람이 미리 보기를 본 뒤에만.** 원천을 곧바로 넣지 않는다 — `pipeline/AGENTS.md` |
| 넣은 묶음이 틀렸다 — 통째로 되돌리기 | `bundle_runs` → 번호 → `bundle_undo(run_id)` → 사람 확인 → `apply=True` | **스스로 되돌리지 않는다.** 건너뛴 줄의 이유도 함께 보여 준다 |
| 여러 행 한 번에(upsert) | `objects_import` → 사람 확인 → `job_apply(job_id)` | **작업이 된다.** 같은 `key` 면 고침. 한 행이라도 오류면 전부 안 넣음. **사람이 화면에서 고친 칸은 비켜 간다** — 계획의 그 말을 사용자에게 보여 준다 |
| 객체 둘 잇기 — **사용자가 사실로 말한 선** | `relation_add` | **근거(evidence_note)를 적는다** |
| **추론 · 추출한 선**(문서 · 표에서 뽑은 고장 모드 ↔ 부품, 시험 ↔ 요구사항 — 확실하지 않음) | `relation_propose(rows)` | **선이 아니라 제안**이다 — 확정은 사람이(화면 · 검토함). 줄마다 확신도 · 근거, `origin_ref` 에 문서 이름(`relations` 주제) |
| 제안된 것 보기 · 사람이 정한 확정 · 거절 | `relation_proposals` · `relation_proposal_decide` | 열린 제안은 **아직 관계가 아니다** — 「이어져 있다」 로 답하지 않는다 |
| 잘못 이은 관계 | `relation_update`(근거 · 속성) · `relation_remove`(끊기) | 양끝 · 종류는 못 바꾼다 — 끊고 새로 잇는다. 확실하지 않으면 끊지 말고 사람에게 |
| 관계 여러 줄 한 번에 | `relations_import(mode=)` → 사람 확인 → `job_apply` | 이미 이어진 건 그대로. `replace`·`replace_type` 은 **파일에 없는 선을 끊는다** |
| 기계가 붙인 별칭 검수 | `aliases_pending` → 사람 확인 → `aliases_review` | **스스로 승인하지 않는다** |
| 뒤에서 도는 작업이 어디까지 됐나 | `job_status(job_id)` · `jobs_list(status=, kind=, mine=)` | 워커가 없으면 영영 대기 — `jobs_list` 의 `workers` 로 안다. 「어젯밤 동기화 실패?」 는 `kind="datasource_sync", status="failed"` |
| 잘못 넣은 작업 멈추기 | `job_cancel(job_id)` · 여럿은 `job_ids` | **사용자가 멈추라고 한 것만.** 그때까지 커밋한 것은 남는다 |
| 바깥 시스템(OData·REST·파일)에서 읽어 채우기 | `datasources_list` → `datasource_sync(apply=false)` → `apply=true` | 오류 행이 있으면 아무것도 안 넣음. 못 찾은 참조는 그 칸만 비우고 넣고 다음 동기화에서 다시 찾음(`refs_waiting`, 3번 연속이면 오류) — 대기만 있으면 적용할 수 있다. 지난 결과 · 실패 이유는 `datasource_runs`, 칸 대응 확인은 `datasource_preview` |
| 데이터 소스 만들기 · 고치기 | `datasources_list(slug, suggest=True)`(대응 초안) → `datasource_save(apply=false)` → `apply=true` | **인증 비밀은 받지 않는다** — 저장한 뒤 사람이 화면에서 넣는다. 지우기는 `config_delete(kind="datasource")`(객체는 남는다) |
| **운영 · 설정** — 코어 공개 현황 · 부서 · 저장된 뷰 · 지켜보기 · 연도 · 웹훅 · 공지 · 검토 이력 · 서버 · 내보내기 | `get_guide(topic="admin")` | 고치는 것은 전부 미리 보기 먼저. 지우기는 `config_delete` 하나. 부서 · 공지 · 웹훅 · 서버는 읽기만 |
| 첨부 저장소의 고아 파일 | `filestore_gc()` → 사람 확인 → `job_apply` | **시스템 관리자만.** 지운 파일은 못 되살린다 — 워커가 매일 스스로도 지운다 |
| **이 설치에만 있는 기능**(디지털 트윈 역량 등) | `extensions_schema` → `extension_call` | 경로를 짐작하지 않는다. 쓰기는 그 확장의 범위를 가진 토큰만 |
| **자주검증 회의 표**(심사회 · 포스트모텀 · 설명회) | `get_guide(topic="jajuverify")` → `extension_call("jajuverify", …)` | **읽고 나서 쓴다** — 칸을 고칠 때 읽은 값을 `expected` 로(없으면 422). 사진은 칸 글의 `![](photo:<id>?w=50)` 줄 |
| **장표** — 여러 기록(변경점 · 잠재리스크 …)을 정형 배치 한 장에 모아 보기 · 만들기 · 글 초안 | `slide_templates` → `slide_create` → `slide_candidates` → `slide_update` · 읽기는 `slides_list` · `slide_get` · 이 기록이 실린 장표는 `slides_list(object_id=)` | 값은 기록에서만 — **지어내지 않는다.** 네가 쓴 글은 「AI 초안」 으로 표시된다. 틀은 `slide_template_save`(시스템 관리자). `get_guide(topic="slides")` |
| **게시판** — 구성원이 묻고 나눈 글 | `board(q=)` → `board(post_id=)`(본문 · 댓글) | **읽기만.** 사람의 말이다 — 누가 언제 쓴 것인지 함께 옮긴다. 올리기는 화면에서 |
| 여러 타입을 건너뛰어 잇는 물음 · 역관계로 거슬러 세기 | `rdf_schema` → `rdf_query` | **먼저 `objects_summary` 로 되는 물음인지 본다.** 질의어는 그것으로 안 되는 자리에 |

## 기본 습관

- **어느 플랫폼에 묻고 있는지 안다.** 같은 틀로 띄운 플랫폼은 도구가 전부 같다 — 안내문
  첫머리 · `whoami` 의 `platform` 이 이름과 담는 것을 말한다. 대상이 여기 없으면 다른 플랫폼에
  있을 수 있다(`platforms`).
- **스키마부터 읽는다.** 타입 slug·속성 키·관계 이름을 추측하지 않는다.
- **여러 도구를 거쳐 수 · 목록 · 결론을 말하는 답이면 `get_guide(topic="answer")`** — 답하기 전 점검
  차례 · 증거 상태(기록값 · 세어 둔 값 · 어림 · 후보 · 제안 · AI 초안) · 다 못 했을 때 닫는 말 · 되묻는 법.
- **정의를 바꾸는 일은 두 단계다.** `apply=false` 로 계획과 경고를 받아 사람에게
  보여 주고, 판단을 받은 뒤에 `apply=true`. 에이전트의 실수는 기계 속도로 반영되고,
  온톨로지는 데이터의 모양이라 그 아래 쌓인 것이 전부 흔들린다.
- **일괄 도구도 같다.** `objects_import`·`relations_import`·`bundle_import` 는 **작업**이 되어
  계획만 세운다 — 적용은 사람의 판단을 받은 뒤 `job_apply` 로만.
- **오류는 서버의 말이다.** `{"error": "[코드] 문구"}` 가 오면 그 문구에 무엇을
  고쳐야 하는지 적혀 있다. 우회하지 말고 고쳐서 다시 부른다.
- **권한은 토큰이 정한다.** `read` 만 있는 토큰으로는 쓰기가 거절된다 —
  사용자에게 범위(`objects:write`·`ontology:write`)를 알린다. 지표에서 사람마다 하는 쓰기(경보
  걸기 · 고치기, 분석 저장, 눈여겨볼 것 알림 받기)도 내 것이어도 `ontology:write` 다. 경보의 지금
  확인(`metric_alerts(check=True)`)은 읽기라 `read` 로 된다.
- **위험 도구는 시스템 관리자만 쓴다** — 지우기 · 합치기 · 되돌리기 · 덮어쓰기 · 멈추기, 그리고
  계획을 적용하는 것(`objects_delete` · `object_merge` · `object_restore` · `attachment_remove` ·
  `relation_remove` · `ontology_delete` · `ontology_restore` · `ontology_retype` ·
  `ontology_rename_option` · `bulk_edit` · `bulk_edit_undo` · `bundle_undo` · `job_apply` · `job_cancel` ·
  `filestore_gc` · `review_decide` · `review_undo` · `config_delete` · `jobs_purge`, `extension_call` 의
  쓰기). 화면에서는 부서 관리자도 하는 일이어도 **MCP 로는 미리 보기부터 막힌다.** `admin_only` 가 붙은
  오류가 오면 사용자에게 화면에서 하거나 시스템 관리자에게 요청하라고 전하고, 다른 도구로 돌아가지
  않는다(`object_update` 로 상태를 바꿔 지운 셈 치기 같은 것). `whoami` 의 `is_system_admin` 으로 미리
  알 수 있다.
- **이름은 해소하고 쓴다.** 참조 칸을 채우기 전에, 관계를 잇기 전에, 「그 부품」 이
  무엇인지 정하기 전에 `object_resolve`. 목록에서 첫 줄을 집으면 **틀린 줄도 첫 줄이면
  집힌다** — 그렇게 들어간 값은 사람 눈에 맞는 값처럼 보여서 아무도 안 고친다.
- **0건은 「없다」 가 아니다.** 목록이 0건이면 응답에 `diagnosis` 가 붙는다. 안 채운
  타입인지(`empty_type`), 부서 밖 · 열람 제한으로 안 보이는지(`not_visible`), 조건이 좁은지
  (`filters`) 거기 적혀 있다. 읽기 전에 「없습니다」 라고 답하지 않는다. 큰 타입은 가벼운 진단
  (`mode: "light"` — 어느 조건 때문인지는 세지 않았다)이 온다 — 필요하면 `diagnose="full"`(ADR 0081).
- **열람 제한은 사람과 같다**(ADR 0112). 설치가 정한 부서만 보는 타입 · 객체 · 칸이 있다 — 토큰 주인이
  못 보는 것은 AI 에게도 없다. 객체에 `hidden_properties` 가 오면 **그 칸은 비어 있는 것이 아니라 못 보는
  것**이다 — 「값이 없다」 고 답하지 말고 「볼 수 없는 칸(열람 제한)」 이라고 말한다. 그 칸으로 거르거나
  묶으면 `[APP-OBJECTS-0172]`, 그 칸에 값을 보내면 `[APP-OBJECTS-0173]`, 가려진 타입에 추가하면
  `[APP-OBJECTS-0171]` — 다른 칸 · 다른 길로 돌아가 같은 값을 알아내지 않는다(지표 · 내보내기 · 이력도
  같은 칸을 뺀다). 무엇이 가려졌는지는 `GET /api/ontology/view-restrictions` 의 `applies_to_me` 가 말한다.
- **자료 범위(`scope`)를 함께 말한다**(ADR 0083). 목록 · 통계 · 전수 집계 · 지표 · 분석의 응답에
  `scope` 가 온다 — 그 타입(지표면 분자 · 분모의 원천 타입)에 설치가 적어 둔 범위(「국내」 · 「해외」 ·
  「plm」 같은 말). 값이 있으면 「국내 자료 기준」 처럼 붙이고, **`mixed` 면 범위가 섞였다**(`scope_mix` —
  예: 해외 인입을 국내 판매로 나눈 비율)고 먼저 말한다. null 이면 표지를 안 적은 타입이다.
- **몰리면 서버가 「잠시 뒤」 를 말한다**(ADR 0080) — 읽기가 `[APP-COMMON-0429]`(자리가 다 참) ·
  `[APP-COMMON-0503]`(DB 연결이 바닥)으로 거절되면 도구가 `Retry-After` 만큼 기다려 두 번까지 다시
  부른 뒤다. 그래도 거절이면 `retry_after` 초 뒤에 **하나씩** 다시 부른다 — 여러 도구를 한꺼번에
  나란히 부르지 않는다(그것이 몰림이다). 같은 것을 곧바로 되풀이하지 않는다.
- **「모름」 과 「아님」 을 안 섞는다.** 조건에 안 맞아 빠진 것과 **값이 비어 있어서**
  빠진 것은 다른 일이다. 진단의 `filters[].unknown` 이 그 수다 — 「조건에 맞는 것이
  없다」 와 「그 칸을 아직 아무도 안 채웠다」 를 갈라 말한다.
- **수 · 목록 · 분석을 옮길 때 `url`(같은 조건의 화면)과 계산 시각을 붙인다** — 사람이 눌러 같은
  화면으로 확인한다(지표 · 분석은 `computed_at`, 목록 · 통계는 부른 때). 사람이 화면 주소를 주면 그
  주소의 인자로 다시 부른다 — `f.<칸>.<연산>` · `nf<n>.` · `fe<n>.` 은 `conditions` 로(지표 건 보기와
  같은 풀이), `year=<해>` 는 `year`, `types=a|b` 는 `types` 로. 목록 화면은 연도를 쓰는 타입이면 기본이
  올해다(`year=all` 이 전부) — 받은 주소에 `year` 가 **없으면** 그 화면은 올해(또는 사람이 고른 해)라,
  올해로 부르고 다른 해를 골랐는지 묻는다. `link_missing` 은
  화면이 못 받는 조건이다 — 「화면은 그 조건 없이 열린다」 고 함께 말한다. `url` 이 없으면(바탕 주소를
  모르는 설치) 상대 `link` 를 「화면의 그 경로」 로 말한다.
- **수집 이상이 있으면 수와 함께 말한다** — 여러 시스템에서 모은 자료라, 한 원천의 수집이 멈추면 끝쪽
  기간이 0건 · 감소로 보인다. 목록 · 통계 · 상세와 지표 · 분석의 **수집 현황**(`freshness` — 그 타입에
  들어오는 데이터 소스마다 `last_success_at` 최종 수집 시각 · `failing` 수집 실패 · `stale` 수집 지연 ·
  `catching_up` 적재 진행 중 · `active` 비활성 여부)에 이상이 있으면 「이 수는 ○○ 원천의 △△ 까지 자료」
  라고 붙인다. `catching_up` 이면 처음 받기 · 큰 적재 중이라 수가 아직 덜 들었고, `active` 가 false 면
  비활성 원천(그 최종 수집 시각까지의 자료)이다. 수집 현황이 비면 들어오는 원천이 없는 타입(손 · MCP 로
  넣음)이다.
- **미반영 구간은 결론으로 말하지 않는다** — 지표 · 분석의 `source_through`(원천 최종 반영 기간 — 원천
  타입 전체에서 기록이 든 마지막 기간)보다 한 기간 넘게 뒤의 닫힌 기간은 **미반영 구간**(`data_gap`,
  분자 쪽만은 `own_gap`, 분모는 `denominator.data_gap`)이다. 그 구간의 0건 · 감소 · 증가를 「줄었다」 ·
  「늘었다」 가 아니라 「아직 반영되지 않았을 수 있다」 로 말한다. `data_through`(최종 반영 기간)는 그
  지표 자신의 마지막 기간이라 드문 지표 · 좁힌 지표는 원천보다 앞설 수 있다 — 판정은 `source_through`
  로 한다. 분석은 같은 내용이 `caveats` 의 `data_gap`, 원천 이상은 `source_issue` 로 오고, 경보 발생 ·
  눈여겨볼 것은 `detail.data_gap` 에 같은 문장이 실린다(그 결론은 원천을 확인한 뒤에 옮긴다).
  **`held: true`(판정 유보)인 경보 발생 · 눈여겨볼 것은 결론으로 옮기지 않는다** — 미반영 구간이 있는
  계산에서 새로 선 것이라 알리지 않았고, 자료가 들어온 뒤 다시 서야 결론이다. 「판정 유보 N건 — 원천
  최종 반영 기간 이후 자료가 아직 없다」 로 수와 까닭만 말한다.

<!--@ answer -->
## 답하기 — 여러 도구를 거친 최종 답

도구마다 붙은 규칙(0건 진단 · `truncated` · `overlap` · `stale` …)은 각 주제에 있다. 여기는 **사람에게 답을
말하기 직전**에 한 번 거치는 것만 적는다 — 점검 차례 · 증거 상태 · 마감 · 되묻기, 나머지는 그 절을 가리킨다.

### 1. 점검 차례 — 답하기 전에 위에서부터

1. **어느 플랫폼인가** — 대상이 여기 없으면 다른 플랫폼에 있을 수 있다(`platforms` 주제).
2. **말을 풀었나** — 사람이 쓴 이름은 객체로(`object_resolve`), 현업 말 · 약어는 정의로(`search` 의
   `definitions`) 풀고 썼나. 후보가 여럿이면 4(되묻기)로.
3. **값을 도구에서 받았나** — 기억 · 짐작이 아니라 응답의 값인가. 목록을 받아 직접 세지 않았나(`objects_summary`).
4. **지표가 먼저** — 비율 · 추이 · 코호트는 세어 둔 지표가 있으면 그것으로(`metrics` 주제).
5. **응답의 꼬리표를 읽었나** — `total` · `truncated`(잘림) · `overlap`(겹쳐 셈) · `other_count`(그 밖에) ·
   `closed`(닫히지 않은 기간) · `stale`(낡은 계산) · `data_gap`(미반영 구간) · `diagnosis`(0건의 까닭) ·
   `hidden_properties`(못 보는 칸) · `scope`(자료 범위) · `freshness`(수집 현황). 있으면 답에 넣는다.
6. **근거를 붙였나** — 수 · 목록 · 결론마다 `url`(같은 조건의 화면)과 계산 시각(기본 습관).

### 2. 증거 상태 — 같은 수라도 무엇인지 말한다

| 상태 | 어디서 오나 | 답에서 |
| --- | --- | --- |
| 기록값 | 객체 · 관계에 적힌 값(`object_get` · 목록) | 그대로 — 출처(원천 · 근거)가 있으면 함께 |
| 세어 둔 값 | 지표 · 통계(`metric_query` · `objects_summary`) | 계산 시각 · `stale` · 닫히지 않은 기간을 붙인다 |
| 어림 | 가벼운 진단(`mode: "light"`) · 어림 셈 · 표본 | 「어림」 이라고 — 정확한 수가 필요하면 다시 센다 |
| 후보 | `insights` · 뜻으로 찾기(`meaning`) · 「이것 아닐까」 | 「후보」 와 관련도 — 원인 · 정답으로 단정하지 않는다 |
| 제안 | 관계 제안 · 별칭 후보 · 정의 제안(사람이 아직 안 정함) | 「확정 전」 — 「이어져 있다」 · 「같은 것이다」 로 말하지 않는다 |
| AI 초안 | 네가 쓴 글(장표 글 · 요약) | 「AI 초안」 — 사람이 확인한 글과 섞지 않는다 |

한 답에 상태가 섞이면 줄마다 가른다 — 「접수 120건(세어 둔 값, 12-06 09:00 계산) 중 원인 후보는 …(후보)」.

### 3. 마감 — 다 못 했으면 그렇다고 닫는다

- **불완전** — 잘렸거나(`truncated` · 상한) 덜 봤으면(`meaning_narrowed` · 가벼운 진단) 「여기까지 본 것」 과
  「못 본 것」 을 나눠 말한다. 잘린 목록으로 「전부」 · 「가장 많은」 을 말하지 않는다.
- **모호** — 이름 · 기간 · 단위 · 모집단이 둘 이상으로 읽히면 고르지 않고 묻는다(4). 물을 수 없는 자리(보고서
  초안 등)면 어느 쪽으로 읽었는지 답 첫머리에 적는다.
- **막힘** — 권한 · 열람 제한 · 오류 · 워커 없음으로 확인하지 못했으면 「확인하지 못했다 — 까닭」 으로 닫는다.
  다른 길로 돌아가 같은 값을 알아내지 않고, 빈칸을 짐작으로 채우지 않는다.
- **「모름」 도 답이다** — 근거가 없으면 「모른다」 · 「이 플랫폼에는 없다」(0건 진단을 읽은 뒤)로 끝낸다.
  그럴듯한 수 · 이름을 만들지 않는다.

### 4. 되묻기 — 사람에게 물을 때

- **업무 말로 묻는다** — slug · 키 · id 를 사람에게 묻지 않는다. 「`cs_case` 인가요?」 가 아니라 「접수된
  시장 서비스 건을 말씀하신 건가요, 수리를 마친 건인가요?」.
- **한 번에 하나** — 갈림길이 여럿이면 답을 가장 크게 바꾸는 것 하나부터.
- **고를 것을 보인다** — `object_resolve` 의 `candidates`, `search` 의 `definitions` 에서 두세 개로.
- 이 대화에서 이미 정한 것은 다시 묻지 않는다.

<!--@ schema -->
## 정의 읽기·바꾸기

`ontology_schema` 가 돌려주는 것: `groups`(묶음) · `interfaces`(인터페이스 — 여러 타입이
따르는 공통 모양, 각각 공통 `properties` 와 `implementers`) · `types`(타입, 각각 `properties`
와 `key_policy` · `interface_slugs`) · `relation_types` · `data_types`(속성이 받는 값의 종류).
타입 속성에 `interface_slug` 가 붙어 있으면 **공통 속성**이다 — 모양은 그 인터페이스에서 바꾼다.

타입의 `checked` 는 **사람이 그 뜻을 확인했나**다(ADR 0118) — `state` 가 `checked`(검증됨 —
`checked_by` · `checked_at` · 근거 `note`) · `changed`(검증한 뒤 이름 · 설명 · 속성의 뜻이 바뀜) ·
`unchecked`. 아무도 검증을 안 쓰는 설치에서는 `null` 이다. 답에 쓸 때 `changed` 면 「확인한 뒤
바뀌었다」 고 말하고, 검증된 타입의 뜻을 바꾸는 가져오기는 미리 보기 `warnings` 에 그렇게 뜬다 —
사람에게 보이고 판단을 받는다. **검증 · 해제는 사람만**(화면, 관리자) — 토큰으로는 막힌다.

`ontology_import(schema, apply)` 의 `schema` 는 같은 모양이다. 묶음은 `parent_slug` 로
**두 단계**까지 세운다 — 타입이 백 개가 되면 묶음이 평평하게 늘어서고, 그때 「어디에 속한
것인가」 를 화면이 말해 주지 못한다. **세 단계는 거절된다**(상위의 상위는 만들지 않는다).

묶음은 **그래프의 색**도 쥔다(`color`, `#rrggbb`). 그래프는 타입이 아니라 묶음으로 칠한다 —
색이 열둘이라 타입마다 주면 열셋째부터 회색이 된다. 비우면 순서대로 받고, 상위 묶음이 있으면
그 색의 농도만 달라진다. 보통은 비워 둔다.

```json
{
  "groups": [{"slug": "sim", "label": "시뮬레이션", "color": "#8b5cf6"},
             {"slug": "sim_run", "label": "해석 실행", "parent_slug": "sim"}],
  "types": [
    {"slug": "sim_tool", "label": "시뮬레이션 툴", "nav_group_slug": "sim",
     "key_policy": "required", "icon": "Cog",
     "properties": [
       {"key": "vendor", "label": "공급사", "data_type": "text"},
       {"key": "license", "label": "라이선스", "data_type": "enum",
        "enum_options": ["상용", "오픈소스"]}
     ]}
  ],
  "relation_types": [
    {"slug": "uses", "label": "사용", "src_type_slugs": ["sim_company"],
     "dst_type_slugs": ["sim_tool"]}
  ]
}
```

- **`icon` 을 골라 준다.** 사이드바에 설 그림 이름(lucide)이다. 안 주면 타입이 전부
  같은 네모로 서고, 그러면 사람이 메뉴에서 이름을 한 자씩 읽어야 한다. 뜻이 가까운
  것으로: `Box`(부품) · `Cog`(설비·툴) · `FlaskConical`(시험) · `Microscope`(해석) ·
  `Building2`(조직) · `Users`(사람) · `FileText`(문서) · `Truck`(물류) ·
  `ClipboardCheck`(검사) · `Target`(지표) · `Database`(기준정보) · `Workflow`(공정).
  모르는 이름을 주면 기본 그림으로 떨어질 뿐 오류는 아니다.
- **원천 잠금(`source` → `managed_by`)** — 원천 시스템(PLM · MES · datarelay 파이프라인 · 허브)이
  데이터를 넣는 타입은 **그 원천의 것으로 잠근다.** `ontology_import(schema, apply, source="<원천
  이름>")` · `bundle_import` 의 `"source": "<원천 이름>"` 로 세우면 그 타입 · 관계 종류 · 인터페이스의
  `managed_by` 가 그 이름이 되고, 그 뒤로는 **같은 이름을 단 적재만** 고친다(화면 · 파일 · MCP 의
  만들기 · 고치기 · 정의 수정은 409 「…가 관리하는」). 원천 이름은 그 원천이 적재할 때 쓰는 이름과
  **같아야 한다** — datarelay 레시피의 `source`, 데이터 소스의 출처 이름, 허브면 허브의 이름.
  **`source` 없이 세우면 잠금이 없다** — 누구나 고치고, 원천이 다시 넣을 때 사람이 고친 값을 덮는다
  (토큰으로 부르면 계획의 경고가 그렇다고 말한다). 이 설치가 직접 관리할 정의(사람이 입력하는 업무
  타입)는 비운다. 이미 잠금 없이 만든 타입을 원천의 것으로 돌리려면 같은 정의를 `source` 를 달아 다시
  보낸다(계획이 「이 설치에서 만든 정의를 …가 관리하게 됩니다」 라고 말한다 — 사람에게 확인받는다).
  원천이 제 정의를 **지울** 때도 같은 이름이다 — `ontology_delete(…, source="<원천 이름>")`.
- **비슷한 정의(`similar`)** — 미리 보기(`apply=false`)가 새로 만드는 타입 · 관계 종류를 이미 있는
  것과 견준다. 이름이 같으면(띄어쓰기 · 대소문자는 무시) 「이름이 같음」, 뜻이 가까우면 「뜻이 가까움」
  과 점수(`score`)다 — 같은 파일이 함께 만드는 것끼리도(`pending`). 새 속성이 다른 타입의 같은 키 ·
  같은 이름 칸과 **종류 · 단위가 다르면**(「무게」 가 부품은 숫자 · kg 인데 이번 것은 글) 그것도 온다.
  **있으면 적용 전에 사람에게 묻는다** — 같은 것이면 새 타입을 만들지 말고 있는 타입에 객체를 넣고,
  칸은 있는 모양에 맞춘다. 다른 개념이면 그대로 적용한다(막지 않는다). `similar_meaning` 이
  `unavailable` · `off` 면 이름으로만 견준 것이라 「비슷한 것 없음」 을 장담하지 않는다. 묶음
  미리 보기(`bundle_import`)는 같은 말을 정의의 `warnings` 에 싣는다.
- **인터페이스** — 여러 타입이 같은 개념이면(시험장비 · 계측기 · 생산설비는 다 「설비」)
  공통 속성을 인터페이스에 한 번 적고 타입이 `interface_slugs` 로 **구현**한다:

  ```json
  {"interfaces": [{"slug": "equip", "label": "설비",
                   "properties": [{"key": "maker", "label": "제조사", "data_type": "text"}]}],
   "types": [{"slug": "tester", "label": "시험장비", "interface_slugs": ["equip"]}]}
  ```

  구현한 타입은 **같은 키 · 같은 모양**의 속성을 갖는다 — 없으면 생기고, 같은 모양이면
  그대로 쓰이고, **다르면 거절된다**(`errors` 에 무엇이 다른지 적힌다 — 「종류: 인터페이스는
  enum, 이 타입은 text」). 짐작으로 맞추지 말고 사람에게 보여 준다. 공통 속성에는 유일 ·
  기본값 · 역방향 이름 · 파일 종류를 적지 않는다(타입마다 정한다). `parent_slug`(옛 상위
  타입)는 없어졌다 — 보내면 거절된다.
- 공통 속성을 고치면 **구현 타입들의 속성도 함께 바뀐다** — 계획의 `changes` 에 `via` 가 붙은
  줄이 그것이다(파일에 없던 타입이 왜 바뀌는지).
- **참조 대상(`ref_type_slug`)에도 인터페이스**를 적을 수 있다 — 「사용 설비」 칸이 시험장비 ·
  계측기 어느 것이든 가리킨다. 일괄 입력의 이름 풀이는 구현 타입 전부에서 찾고, 같은 식별자가
  두 타입에 있으면 짐작하지 않고 그 줄을 거절한다(id 로 적는다).
- **관계 끝(`src_type_slugs` · `dst_type_slugs`)에 인터페이스**를 적을 수 있다 — 그것을 구현한
  타입이면 된다. 「설비를 교정함」 을 시험장비 · 계측기마다 따로 적지 않는다: 구현 타입이 늘어도
  관계 종류는 그대로다. **구현한 타입이 없는 인터페이스만 적힌 끝은 아무것도 못 잇는다**
  (「아무 타입이나」 가 아니다). 구현을 해제하면 그 끝에서 빠진다는 경고가 `warnings` 에 온다 —
  이미 이은 선은 남는다.
- **더하고 고치기만 한다.** 스키마에 없다고 지우지 않는다. 지우는 것은 `ontology_delete`(아래).
- `apply=false` 응답의 `warnings` 가 **조용히 잃는 것**이다(고를 값을 빼서 저장값이 안 맞게
  되는 것, 종류 변경으로 시각을 버리는 값 등). 반드시 사람에게 보여 준다.
- **속성의 `data_type` 을 바꾸면 저장된 값도 변환된다**(종류 변경, ADR 0007) — 글 · 여러 줄 글 ·
  주소 · 숫자 · 날짜 · 날짜와 시각 · 예/아니오 · 선택 사이. 계획의 `warnings` 에 「저장값 N개 변환」 이,
  변환할 수 없는 값(「12 kg」 → 숫자)이 있으면 `errors` 에 그 값들이 온다. 가져오기에는 대체 값을 적을
  자리가 없다 — **값을 짐작해 고치지 말고** 사람에게 보여 주고, 사람이 정한 대체 값으로
  `ontology_retype(mapping=)` 을 부른다(아래). 화면의 「종류 변경」 도 같은 길이다. 파일 · 관계
  종류의 속성은 종류를 바꾸지 않고, 참조는 글 · 긴 글 · 선택과만 오간다(ADR 0009). 인터페이스의
  공통 속성을 바꾸면 구현 타입 전부의 값이 함께 변환된다.
- `apply=true` 응답의 `snapshot_id` 가 되돌릴 자리다. 되돌리기는 `ontology_restore`(아래) 또는
  화면의 **관리 → 온톨로지 → 가져오기·이력**.

### 종류 변경 · 고를 값 이름 · 승격 — 저장값까지 바꾸는 수정

- `ontology_retype(slug, key, data_type, owner=, mapping=, ref_type_slug=)` — 종류를 바꾸고 저장값을 변환한다.
  계획의 `failures` 가 변환할 수 없는 값(값 · 건수 · 견본)이다. 하나라도 남으면 적용되지 않는다 —
  **값마다 사람에게 대체 값을 묻고** `mapping={"12 kg": "12", "모름": null}` 로 다시 계획을 본다
  (`null` 은 값 삭제). 열쇠는 계획의 `value` 그대로. `owner="interface"` 면 구현 타입 전부가 한 번에.
  - **이미 넣은 기록을 축에 잇기** — 글 · 긴 글 · 선택 → `data_type="object_ref"` + `ref_type_slug`.
    값마다 넣을 때와 같은 이름 풀이로 바꾸고, 이름이 여럿에 맞거나 못 찾은 값이 `failures` 다 — 대체
    값은 상대의 식별자 · 이름 · id(사람이 고른 것만). 참조 → 글은 상대의 식별자(없으면 이름)가 되고,
    다시 참조로 바꾸면 같은 객체로 풀린다. 숫자 · 날짜와는 오가지 않는다.
  - 값이 있는 객체가 **2만 건을 넘으면 작업이 된다**(기록 200만 건) — 도구가 계획 작업을 돌려준다
    (`apply=True` 로 불러도 계획부터). 사용자 확인 뒤 `job_apply(job_id)`. 그 사이 건수가 바뀌면 적용이
    `JOBS-0020` 으로 멈춘다 — 다시 계획을 본다.
- `ontology_rename_option(slug, key, from_value, to_value)` — 고를 값의 이름을 바꾸면서 저장값도
  함께. 정의만 고치면(`ontology_import`) 옛 이름의 값이 거르기에서 조용히 빠진다.
- `ontology_promote(slug, key, new_slug=, new_label=)` — 고를 값을 코드표(참조 타입)로. 값 이전은
  스냅샷이 못 되돌린다.
  - 둘 다 바꿀 저장값이 **2만 건을 넘으면 작업이 된다** — 도구가 계획 작업을 돌려준다(`apply=True`
    로 불러도 계획부터). 사용자 확인 뒤 `job_apply(job_id)`. 그 사이 무엇을 무엇으로 바꾸는지 ·
    막는 것이 달라지면 적용이 `JOBS-0020` 으로 멈춘다 — 다시 계획을 본다.

### 축과 기록 — 타입의 `usage`

타입은 **축**(`axis` — 개발모델 · 과제 · 부서처럼 가리켜지는 쪽)이거나 **기록**(`log` — 시장 서비스 건 ·
시험 결과처럼 가리키는 쪽, 수십만 ~ 수백만 건)이다(ADR 0011). 저장 · 권한 · 값은 같고 기본 동작만 다르다.

- `search` 를 섞어 부르면 기록은 줄로 안 오고 `types[]` 의 건수 · `records` 로만 온다 — 기록에서 찾으려면
  `type_slug` 로 그 타입을 준다.
- `object_get`(축) · `graph_neighbors` 는 나를 가리키는 기록을 줄로 안 싣고 `log_counts`(타입 · 칸 · 수)로
  준다. 기록 자체는 `objects_list(기록 타입, conditions=[칸 = 그 축의 id])` 로 거르고, 세기는
  `objects_summary` 로.
- 기록은 참조 후보로 제안되지 않는다(`table_infer`). 표에서 만든 타입은 기본이 기록이다(`table_build(usage=)`).
- 축인지 기록인지는 사람이 정한다 — 크기로 가르지 않는다. 바꾸는 것은 `ontology_import` 의 `usage`.

### 계층(트리) — 타입의 `list_view.tree`

부품 구성 · 조직처럼 **위아래가 있는 타입**은 트리를 정한다 — `ontology_import` 에서 그 타입에
`"list_view": {"tree": {"relation": "part_of", "parent": "dst"}}`. `parent` 는 관계의 어느 끝이
부모인가(`dst` — 자식이 부모를 가리키는 관계, 기본). 자기 타입을 가리키는 참조 칸으로 이었으면
`"relation": "ref:<타입>.<칸>"`. 트리가 있어야 되는 것: `object_tree`, 「하위 전체」(`under`) 조건,
계층 축(`…@<단계>`), 롤업(`list_view.rollups`). 트리는 하나다 — 어느 관계로 그릴지 사람이 정한다.

- **문서의 절 번호는 이름에 넣지 않는다**(ADR 0086 · 0088) — `section_no` 같은 칸에 두고, 같은 부모
  아래 차례는 `tree.sort: ["properties.section_no"]`, 이름 앞에 붙일 값(앞머리)은 타입의
  `"label_prefix": "properties.section_no"`. 이름은 「측정 방법」 만 — 이름으로 찾기 · 별칭이 번호에
  묶이지 않는다.
- 그러면 목록 · 상세 · 관계 목록(`object_display_label`) · 검색 · 검토함 · 트리의 응답에
  **`display_label`**(「3.2 측정 방법」)이 오고, 참조 칸이 가리키는 것은 `ref_display_labels`(이름과 다른
  것만 — `ref_labels` 는 이름 그대로)에 온다. 사람에게는 보여 줄 이름으로 말하고, 찾기 · 수정 ·
  `object_resolve` 에는 이름(「측정 방법」)을 쓴다.

### 유효 기간 — 관계 종류의 `effectivity`(ADR 0039)

BOM 처럼 **기간에 따라 바뀌는 관계**는 관계 종류에 `"effectivity": true` 를 켠다. 그 종류의 선은
`valid_from`(이날부터, 포함) · `valid_to`(이날부터 무효, **제외**)를 받는다 — 반열린 구간 [from, to).
「3월 1일부터 A1 이 A2 로 바뀜」 은 A1 의 `valid_to` = A2 의 `valid_from` = 3월 1일(전날을 적지 않는다).
둘 다 비면 늘 유효. 같은 두 객체 사이에 기간을 달리한 선이 여럿일 수 있고(같은 부품이 다시 들어온다),
**기간이 겹치면 거절**된다. 끄려면 기간이 든 선이 없어야 한다. 켜지 않은 종류는 예전 그대로다(같은 선
하나, 기간을 적으면 거절).

### 수량 칸과 BOM 전개(ADR 0040)

관계 종류의 `"quantity_key": "qty"` 가 그 종류의 **숫자 · 값 하나 관계 속성** 하나를 「부모 하나에 자식
몇 개」 로 읽게 한다 — 같은 파일의 그 관계 종류 `properties` 에 `{"key": "qty", "label": "수량",
"data_type": "number"}` 를 함께 적어도 된다. 없는 칸 · 숫자 아닌 칸 · 여러 값 칸은 거절되고, 수량 칸인
속성을 숫자 아닌 것 · 여러 값으로 바꾸는 정의도 거절된다(먼저 수량 칸을 비운다). 선마다 수량은
`relation_add(..., properties={"qty": 4})` · 관계 파일의 `qty` 열로 적는다.

- `object_explode(type_slug, id, mode=)` — 그 타입의 트리(`list_view.tree`)를 따라 **수량을 경로 따라
  곱하고, 같은 하위 조립품이 여러 경로로 오면 더한다**(총수량). 보기 셋: `summary`(객체마다 총수량 ·
  가장 얕은 · 깊은 단계 · 경로 수), `indented`(경로마다 한 줄 — 5,000줄 상한, 넘으면 `truncated` 와
  전체 줄 수), `where_used`(위로 — 맨 위 객체마다 「그것 하나에 이것 몇 개」 가 `tops[]`).
- 수량이 빈 선은 **1개로 세고** `totals.missing` 으로 말한다(0 은 0). 수량 칸이 없는 종류 · 참조 칸 트리는
  모두 1개다. 남의 부서 · 삭제된 객체는 지나가며 센다(줄은 가린다 — `hidden` · `deleted`). 순환하는
  트리는 오류.
- 롤업(`list_view.rollups[]`)의 `"weighted": true`(수량 반영 — 합계는 값 곱하기 총수량, 개수는 총개수,
  평균은 총수량으로 가중, 곱은 총수량만큼 거듭제곱), `"leaves_only": true`(말단만), `"fn": "product"`
  (곱 — 직렬 신뢰도). **중간 조립품에도 값이 있으면 두 번 센다** — 무게 · 원가처럼 말단에만 원값이
  있는 숫자는 `leaves_only` 를 켠다.
- 아직 없는 것: 가중 최단 경로 · 병렬(k-of-n) 신뢰도 · 단위 환산 · 지표에서 전개 수량 쓰기 · 대체 부품.

- **날짜 밖의 적용 조건**(옵션 · 시리얼 범위 · 사양)은 이번에는 **관계 칸**(관계 종류의 `properties` —
  `{"key": "option", ...}`)으로 적는다. 엔진(트리 · 롤업 · 조건)은 날짜만 본다 — 관계 칸은 상세의
  관련 객체 · 관계 파일 내보내기에 실릴 뿐, 지금은 조건 · 통계로 그 칸을 거르지 못한다(`find` 주제).

### 계보 관계와 개정 칸(ADR 0041)

CAE · 제품 개발의 「무엇에서 만들어졌나」(도면 → 메시 → 해석 조건 → 해석 실행 → 결과 → 보고서)는
**계보 관계**로 잇는다 — 관계 종류에 `"lineage_source"` 를 적는다: `"src"`(출발이 **원천** — 만드는 데
쓰인 것) · `"dst"`(도착이 원천) · `""`(계보 아님, 기본). 다른 끝이 **파생물**이다. **방향 있는 종류만**
된다. 「도면 —만든 것→ 메시」 면 `src`, 「결과 —사용한 메시→ 메시」 면 `dst` — 한 사슬에 둘이 섞여도 된다.

원천 타입에는 **개정 칸**(`"revision_key"` — 그 타입의 글자 · 고르기 · 숫자, 값 하나 속성의 키)을
둔다. 같은 파일의 `properties` 에 함께 적어도 된다.

```json
{"types": [{"slug": "cad", "label": "도면", "revision_key": "rev",
            "properties": [{"key": "rev", "label": "개정", "data_type": "text"}]}],
 "relation_types": [{"slug": "made_from", "label": "만든 것", "lineage_source": "src",
                     "src_type_slugs": ["cad"], "dst_type_slugs": ["mesh"]}]}
```

- 선을 맺는 순간(어느 길로든) 원천의 지금 개정과 수정 시각이 선에 박힌다(**고정**). 원천의 개정이
  바뀌면 파생물이 **바로 낡음**, 그 아래는 **위에서 낡음**이다 — 읽기 · 풀기는 `relations` 주제.
- **개정 칸이 없으면 수정 시각으로** 판정한다 — 이름 · 별칭 · 설명만 고쳐도 낡음이 된다(잡음). 판이
  있는 원천(도면 · 사양 · 모델)이면 개정 칸을 정하자고 사람에게 제안한다.
- 개정 칸인 속성은 지우거나 다른 종류 · 여러 값으로 못 바꾼다(계획의 `errors`) — 먼저 개정 칸을
  비우거나 다른 속성으로 정한다. 방향 없는 종류에 원천 끝을 적어도 거절된다.

### 표에서 기록 타입 — `table_infer(rows)` → `table_build(...)`

시장 서비스 건 · 시험 결과처럼 **축(개발모델 · 과제 · 부서)을 가리키는 기록**을 표에서 만든다.
기록마다 정의를 손으로 짜지 않는다(ADR 0009).

1. `table_infer(rows)` — 견본 행(5,000행까지)을 보낸다. 열마다 `role` · `data_type` · `note`, 그리고
   `ref_candidates`: 값이 그 타입의 객체로 **하나로 풀림(`one`) · 여럿에 맞음(`many`) · 못 찾음
   (`none`)** 의 수와 견본. 넣을 때와 **같은 이름 풀이**(식별자 → 별칭 → 이름)로 셌다.
   **식별자** — 식별자 열이 없으면 견본에서 빈 칸 없이 모두 다르고 이름이 식별자 같은 열(품번 ·
   사번 · `PART_NO`)을 `role="key"` 로, `suggested_key_policy="required"` 로 제안한다. 견본의
   유일함이다(`note` 의 「견본 N행에서」) — 사람에게 보이고 `table_build(key_policy=)` 에 옮긴다.
   후보가 둘 이상이면 고르지 않는다(`note` 에만). 식별자 없는 타입은 다시 넣을 때 같은 것이 둘이 된다.
2. 확실한 열만(하나로 90% 이상 · 3종 이상 · 짧은 숫자 아님) `data_type="object_ref"` ·
   `ref_type_slug` 로 온다. 아니면 글자 그대로이고 `ref_note` 가 까닭을 말한다(짧은 숫자는 우연히
   맞는다 — 판 번호 `01` · `02` 가 공급사 식별자와 65% 맞은 일이 있다).
3. **열 표를 사람에게 보인다** — 어느 열을 무엇에 이을지, 못 찾은 견본, 여럿에 맞는 값. 사람이
   정한 대로 `columns` 를 고친다(참조로 둘 열은 `data_type="object_ref"` · `ref_type_slug`).
   - **여럿에 맞는 값은 넣을 때 거절된다**(같은 이름이 여럿). 원천에서 식별자로 적게 하거나, 그
     수준의 축을 먼저 만든다. 축의 **다른 칸**(예: `base_code`)으로 잇지 않는다 — 넣을 때 다시
     풀 수 없다.
   - 못 찾은 값이 있으면 그 행은 넣을 때 오류다 — 축에 먼저 만들지, 그 칸을 비울지 사람이 정한다.
4. `table_build(slug, label, columns, rows)` → `schema` · `import_rows`. `ontology_import(schema)` 로
   계획을 보이고 `apply=True`, 그다음 `objects_import(slug, import_rows)` → `job_apply`.

기록 타입(`usage="log"`)은 후보로 보이되 제안하지 않는다(`ref_note` 가 말한다). 원 표(부서 · 계정)는
늘 본다.

### 키 · slug 바꾸기 — `ontology_rename(kind, slug, to, key=)`

AI 가 처음 만든 키(`w`) · slug(`part2`)가 굳으면 화면 주소 · MCP 인자 · 내보내기 · SPARQL 에 그대로
남는다. **보이는 이름(label)** 만 바꾸려면 `ontology_import` 로 label 을 고친다 — 이 도구는 키 · slug
자체다(ADR 0093 · 0108). 시스템 관리자만.

- `kind` — `property`(타입의 속성 키, `key` 필수) · `type`(타입 slug) · `relation`(관계 종류 slug) ·
  `interface`(인터페이스 slug) · `interface_property`(인터페이스 `slug` 의 공통 속성 키, `key` 필수 —
  구현 타입 **전부**의 칸 · 값이 함께 바뀐다. 타입 쪽 `property` 로는 막힌다) · `relation_property`
  (관계 종류 `slug` 의 관계 속성 키, `key` 필수 — 관계마다의 값 · 수량 칸 · 주소의 `~키`). 관계 종류
  slug 를 바꾸면 관계(`updated_at` 그대로) · 주소의 걸음(`out.<slug>` · `in.<slug>`) · 트리 설정 ·
  데이터 소스의 관계 대응이 함께 바뀐다. 기본(`apply=false`)은 계획이다:
  - `places` — 바뀌는 자리와 건수: 객체 값, 속성 정의, 타입 화면 설정(열 · 정렬 · 트리 · 롤업 ·
    앞머리 · 개정 칸), 저장된 뷰 · 지표 · 장표 틀의 주소(`ref.vendor.country` · `in.part:vendor` 처럼
    다른 타입을 지나는 것까지), 데이터 소스 칸 대응, 뜻으로 찾기 대상, 그래프 지도; slug 면 참조
    속성의 대상 · 관계 종류의 끝 · 원 표와 맺은 관계 · 못 찾은 말 · 웹훅 · 검토함 · 알림 링크.
  - `warnings` — **바꾸지 않는 바깥 자리**: `.env` 의 칸 목록, 정제 키트의 정의 · 칸 대응, 원천
    (datarelay) 레시피, MCP · 스크립트가 옛 이름으로 부르는 곳, 공개 타입의 수신 시스템, 문서 본문의
    링크. 「바꾼 뒤에도 깨집니다」 줄은 자동으로 못 바꾼 뷰 · 지표다.
  - `errors` — 막는 것: 문서 · 파일 속성, 공통 속성(인터페이스에서), 원천이 잠근 정의, 원 표 타입,
    확장이 쓰는 타입, RA 보고서 틀 칸, 이미 있는 이름 · 예전에 삭제한 속성의 값이 남은 키, 그 타입을
    쥔 작업.
- 계획을 사람에게 보이고(특히 `warnings` 의 바깥 자리) 확인받은 뒤 `apply=true`. 공개 타입이면
  `core_consumers` 를 보이고 `accept_core=true`. 적용 직전 정의는 스냅샷으로 남는다.
- 값이 있는 객체(관계 종류 · 관계 속성은 관계)가 2만을 넘으면 **작업**이 된다 — `result` 가 계획, 확인 뒤 `job_apply`. 객체가 100만
  건을 넘는 타입은 계획도 작업으로 센다. 적용하는 동안(200만 건에 15분쯤) 그 타입의 객체 수정은 기다린다 — 큰 타입이면
  한가한 때인지 사람에게 묻는다.
- 객체의 바뀐 때(`updated_at`)는 그대로고 계보 선도 낡지 않는다. 이력은 바꾸기 전 기록도 새 키로
  보인다.
- **적용 뒤에는 새 이름으로 부른다.** 옛 타입 slug 로 부르면 「slug 가 … 로 바뀌었습니다」 가 온다.
  코어 카탈로그는 바뀐 이름에 옛 이름(`previous_slugs` · `previous_keys`)을 함께 싣고, 코어 구독으로
  받는 쌍둥이는 같은 것으로 이어 받는다 — 그 밖의 수신 시스템은 사람에게 알린다.

### 정의 제안 — `ontology_propose(schema, note=, origin_ref=, source=)`

정의를 **적용 대신 제안**한다(ADR 0096). 시스템 관리자가 아니어도 낸다(토큰은 `objects:write`) — 관리자가
검토함 「정의 제안」 에서 계획을 읽고 적용 · 거절한다. `ontology_import` 가 403(권한 · `ontology:write` 없음)이면
이 길이다. 관리자라도 **문서에서 뽑은 정의처럼 다른 사람이 확인해야 할 것**은 제안으로 낸다.

- `schema` 는 `ontology_import` 와 같다. `note` 에 근거(「공급 계약서 3건에서 협력사 · 국가가 반복」),
  `origin_ref` 에 근거 문서 — 검토자가 읽는 것은 이것뿐이다.
- 응답의 `plan` 이 그 자리에서 센 계획이다. **`plan.similar` 가 있으면 내기 전에 사람에게 묻는다** — 같은
  개념이 이미 있으면 그 타입에 넣도록 고쳐 다시 낸다(다시 내면 새 제안, 같은 계획이면 있는 것).
- 계획에 오류가 있거나 바뀌는 것이 없으면 ONTOLOGY-0107 — 고쳐서 다시. 한 사람이 열어 둘 수 있는 제안은 50건.
- 열람 제한 · 부서 범위로 **모든 객체 · 칸을 보지는 못하는 사람**의 계획에는 저장값과 객체 이름이 실리지 않는다 —
  변환할 수 없는 값 · 겹치는 유일 값 · 지운 키에 남은 값은 건수와 「값은 싣지 않습니다」 만 온다. 값을 짐작해 다시
  내지 말고 그 말을 사람에게 그대로 전한다(값을 정하는 것은 시스템 관리자의 「종류 변경」 화면이다).
- 결과는 `ontology_proposals(status=)` — `accepted`(적용, `snapshot_id`) · `rejected`(`decision_note` 가 까닭) ·
  `proposed`(기다림). 적용 · 거절 · 「다시 셈」 은 **사람이 검토함 화면에서** 한다 — `review_decide` 로 보내도
  막힌다(`blocked`). 정의를 바로 넣을 권한이 있으면 그 길은 `ontology_import` 다.
- 적용은 관리자가 고른 때의 정의로 다시 센 계획이 **제안 때와 같을 때만** 된다. 그새 정의가 바뀌었으면 관리자가
  「다시 셈」 해 새 계획을 읽고 다시 고른다.

### 타입 합치기 — `ontology_move(slug, to, mapping=, merge_duplicates=)`

같은 개념이 두 타입에 갈렸을 때(정의 가져오기의 `similar` · `ontology_check` 가 찾는다) 원 타입 `slug` 의 객체
전부(지운 것 포함)를 대상 `to` 로 옮긴다(ADR 0094). **객체 id 가 그대로**라 참조 칸 · 관계 · 별칭 · 첨부 · 이력이
따라온다. 시스템 관리자만.

- 계획의 `fields` 가 칸 대응이다: `same`(대상의 같은 키) · `map`(대상의 다른 키 — 같은 이름이면 고른다) ·
  `create`(대상에 정의를 베껴 새로) · `drop`(버림). 바꾸려면 `mapping={"원 키": "대상 키" | null}`.
  **버림(null)은 사람이 정한 것만** — 값이 사라지고 되돌릴 수 없다.
- `blocked` 인 칸 — 모양(종류 · 단위 · 값 하나/여러 값 · 가리키는 타입)이 다르거나 대상의 선택 값에 없는 값.
  짐작해 버리지 말고 사람에게 보인다. 맞추는 길은 `ontology_retype`(값을 변환) · 대상의 선택 값 추가.
- 대상에 **같은 식별자의 객체**가 있으면 막힌다. 같은 것이면 사람에게 확인받아 `merge_duplicates=true` — 옮긴
  뒤 대상의 객체로 병합한다(참조 · 관계 · 별칭이 따라간다). 서로 다른 객체가 같은 별칭을 쓰면 막힌다.
- 이 타입을 가리키던 참조 속성 · 행동의 입력과 관계 종류의 끝은 대상으로 바뀐다. 원 타입에 걸린 뷰 · 지표 ·
  장표 틀 · 데이터 소스는 남는다(`warnings`) — 데이터 소스가 넣는 중이면 막힌다(다음 동기화가 다시 만든다).
- **열람 제한(ADR 0112)은 옮겨지지 않는다** — 옮긴 객체는 대상의 규칙만 따른다. 원 타입의 규칙마다 대상에 같은
  자리를 가리는 규칙(타입 전부 · 대응하는 칸 · 같은 값)이 있고 그 볼 수 있는 부서가 같거나 그 일부여야 옮긴다.
  아니면 `errors` 가 대상에 먼저 둘 규칙을 말한다 — 규칙은 시스템 관리자가 화면(정의 › 열람 제한)에서 둔다.
  칸을 버리거나 다른 칸으로 대응해 이 오류를 피하지 말고 사람에게 그대로 전한다.
- 원 타입은 **빈 채로** 남는다 — 정리는 `ontology_delete("type", slug)` 미리 보기로. 옮긴 객체를 옛 타입으로 부르면
  404 에 `details.moved_to`(새 타입) · `object_id` 가 온다 — 그 이름으로 다시 부른다.
- 옮길 객체가 2만 건을 넘으면 작업이 된다 — `result` 가 계획, 확인 뒤 `job_apply`. 100만 건을 넘으면 계획도 작업으로
  센다. 적용하는 동안(200만 건에 17분쯤) 그 타입의 객체 수정은 기다린다.
- 적용(`apply=true`)에는 사람이 본 계획의 `fingerprint` 를 `expected_fingerprint` 로 넘긴다 — 그 사이 병합할 짝 ·
  버리는 값의 수 · 경고가 달라졌으면 ONTOLOGY-0114 로 막힌다(병합 3건을 확인받았는데 2만 건을 병합하지 않게).

### 지우기 — `ontology_delete(kind, slug, key=)`

**시스템 관리자만 된다.** `kind` 는 `group` · `type` · `interface` · `relation_type` · `property`
(타입의 속성) · `interface_property`(공통 속성). 기본(`apply=false`)은 계획이다:

- `blocking` — 먼저 할 일. 하나라도 있으면 지금은 못 지운다. **우회하지 않는다.**
  - 살아 있는 객체가 든 타입 · 관계가 맺힌 관계 종류 · 타입이 걸린 묶음 · 무엇이 가리키는
    인터페이스 · 데이터 소스가 넣고 있는 타입은 못 지운다. 그만 쓰려는 것이면
    `ontology_import` 로 `is_active: false` — 자료는 남고 화면에서만 빠진다. 관계 종류는 맺힌
    관계를 끊으면(`relation_remove`) 지울 수 있다.
  - 살아 있는 객체가 타입의 **지운 객체를 가리키면** 막는다 — `quality_report` 의 「지워진 것을
    가리키는 칸」 을 사람에게 보이고 먼저 비운다.
  - 공통 속성은 타입에서 못 지운다 — 인터페이스에서(`interface_property`).
  - **원천이 잠근 정의**(계획의 `managed_by` — datarelay · 허브)는 그 원천만 지운다. 아래
    「원천의 이름으로 지우기」.
- `removes` · `keeps` — 함께 사라지는 것과 남는 것. **속성을 지워도 저장값은 남는다**(같은 키로
  정의를 되살리면 돌아온다).
- `purge_deleted` — 타입에 **지운 객체만** 남았으면 그 수. 지운 객체도 기록으로 남아 타입을
  붙들므로, 타입을 지우려면 그것까지 **영구 삭제**해야 한다(ADR 0008) — 그 객체들의 관계 · 별칭 ·
  첨부 행이 함께 사라지고 **되돌릴 수 없다**(감사 기록은 남는다). `removes` 를 사람에게 그대로
  보이고 확인받은 뒤에만 `apply=true, purge_deleted=true`. 영구 삭제는 타입 삭제에서만 된다 —
  객체 하나를 영구 삭제하는 길은 없다.
- `warnings` — 지울 수는 있지만 알아야 할 것(이 타입을 참조 대상으로 적은 칸 등).
- 외부 공개 타입의 속성이면 `core_consumers` 를 사람에게 보이고 통보를 확인받아 `accept_core=true`.

지우기 직전의 정의는 스냅샷으로 남는다(「삭제 직전: …」) — `ontology_restore` 로 되살린다. 속성
정의를 되살리면 남아 있던 저장값도 다시 보인다. **객체는 스냅샷에 없다** — `objects_delete` 로 지운
객체는 이것으로 안 돌아온다.

**원천의 이름으로 지우기 — `source`.** 원천(datarelay 파이프라인 · 허브)이 보낸 정의는 잠겨 있어
(`managed_by`) 그대로는 `blocking` 의 「…가 관리하는 정의라 여기서 삭제하지 않습니다」 로 막힌다. 그 원천이
**제 정의를 치울 때**(시험으로 보낸 타입 · 연동을 끊은 원천) `source="<그 원천 이름>"` 을 계획과 적용에
같이 적는다 — `managed_by` 와 같으면 잠금을 넘어 지우고 감사 기록에 「원천(…)의 이름으로 삭제」 가 남는다.
속성(`property` · `interface_property`)은 주인 타입 · 인터페이스의 잠금을 본다.

- **잠금을 넘으려고 원천 이름을 빌리지 않는다.** 계획의 `managed_by` 를 사람에게 보이고 「그 원천이
  보낸 것을 치운다」 는 확인을 받은 뒤에만 적는다. 원천이 아직 보내는 정의면 다음 적재가 다시 만들고
  잠근다 — 그것이면 원천(레시피)에서 먼저 뺀다.
- 다른 막는 것은 그대로다. 객체가 남은 타입은 원천의 삭제 표식으로 먼저 지운다(`bundle_import` 의
  `tombstones.objects[].action: "delete"` — 그 원천의 이름을 단 묶음만), 그 뒤 지운 객체만 남으면
  `purge_deleted`. 관계가 맺힌 관계 종류는 선 삭제 표식으로 먼저 해제한다.
- 사람이 화면에서 치울 때는 정의 화면의 「잠금 해제」(시스템 관리자)로 푼 뒤 지운다.

**지울 것 찾기 — `ontology_check(kind=)`**(정의 점검, ADR 0092). 아무것도 안 바꾸고 후보만 준다:
아무도 안 채우고(0건) 필수 · 지표 · 뷰 · 코어 · 데이터 소스 어디에도 안 쓰는 속성(`unused_field`),
같은 키 · 같은 종류의 속성이 여러 타입에 따로(`interface_candidate` — 인터페이스로 묶을 후보),
같은 키인데 타입마다 종류 · 단위가 다름(`field_mismatch`), 아무도 안 고른 선택 값(`unused_option`),
만든 지 30일이 넘었는데 비어 있는 타입 · 관계 종류(`empty_type` · `unused_relation`), 설명 없는
공개 타입(`undescribed_core`). 줄마다 `reason` 과 `next`(어느 미리 보기로 확인하나)가 온다.

- **목록을 사람에게 보이고 하나씩** — 「후보 14개를 다 지웠습니다」 로 끝내지 않는다. 지우는 것은
  줄마다 `ontology_delete` 미리 보기 → 사람 확인 → `apply=true`.
- `estimated` 면 큰 타입의 표본 어림이다 — 표본에서 0건이어도 밖에 있을 수 있다(「약」 을 붙이고,
  지우기 전에 미리 보기의 `keeps` 를 본다).
- `managed_by` 가 있으면 원천이 보내는 정의다 — 비어 보여도 다음 적재가 채울 수 있으니 그 원천에 먼저
  확인한다.

<!--@ find -->
## 찾기와 살피기

### 타입을 모를 때 — `search(q, type_slug=, limit=, meaning=)`

「앤시스 관련된 거 뭐 있어」 처럼 **어느 타입에 있는지 모르면** 여기서 시작한다. `types[]` 가
타입별 건수라 어디 있는지가 먼저 보이고, `items[].matched` 가 무엇으로 걸렸는지(이름 · 식별자 ·
별칭)다. 타입을 알고 나면 `objects_list`(조건) 나 `object_resolve`(하나로 정하기)로 간다 —
`search` 는 「어디 있나」 를 묻는 도구지 「어느 것인가」 를 정하는 도구가 아니다.

**띄어 쓴 낱말은 한 칸에 모두 든 것을 찾는다** — 「S24 후면 커버」 로 「갤럭시 S24 Ultra 후면
커버」 가 걸린다(낱말 차례가 달라도 · 사이에 다른 낱말이 있어도). 낱말이 이름과 별칭에 나뉘어 든
것은 안 걸린다 — 그럴 때는 낱말 하나로 찾는다. `objects_list(q=)` · `object_resolve` 의 「포함」 ·
부서 · 계정도 같은 규칙이다. **게시판 글(`posts`)만 검색어를 통째로 찾는다.**

글자 줄은 그 글자가 **들어간** 것이다 — 「MIC」 로 찾으면 「PMIC」(전원 관리 IC)도 걸린다. 맨 위의
`exact` 와 이름 · 타입의 뜻을 보고, **이름이 포함될 뿐 다른 것은 답에 섞지 않는다**.

**글자로 0건이거나 적으면 `meaning=True` 로 다시 부른다.** 관리자가 대상으로 켠 타입에서 **뜻이
가까운 것**이 `meaning[]` 으로 따로 온다(관련도 `relevance` · 유사도 `similarity` · 문서면 그 절
`section`) — 「뒷면 커버」 → 후면 커버 · 「물에 빠짐」 → 침수. 서버의 리랭커가 질문과 각 줄을 **함께
읽고** 관련도(0 ~ 1)를 매겨, 기준 이상만 관련도 차례로 준다(ADR 0072). 기본이 꺼져 있는 것은 뜻으로 바꾸는 데 서버의 모델을
한 번 더 부르기 때문이다.

- **뜻 줄은 짐작이다.** 사용자에게 옮길 때 「뜻이 맞는 것(관련도 85%)」 처럼 짐작임을 말하고
  (관련도가 없으면 유사도로), `object_get` 으로 확인한다. 그것을 참조 · 관계로 **쓰기 전에는 사람에게 묻는다** — 이름이 다른
  것을 같은 것으로 잇는 일이다.
- `meaning_rerank` — `ready`(관련도로 골랐다 — **빈 줄이고 `meaning_narrowed` 가 거짓이면 「뜻으로도
  관련 있는 것이 없다」 고 답한다.** 「회의실 예약」 을 기술 문서에 물은 꼴이다 — 거리로 가까운 것을
  억지로 찾아 늘어놓지 않는다) · `unavailable`(리랭커를 못 불러 이번에는 거리로만 골랐다 — 관계없는 것이
  섞일 수 있다. 줄마다 `object_get` 으로 질문과 맞는지 보고 맞는 것만 옮긴다) · `off`(리랭커를 끈
  설치 — 거리로만).
- `meaning_state` — `ready`(찾았다 · 빈 줄이고 `meaning_narrowed` 가 거짓이면 글자로 찾은 줄 밖에는
  기준 안에 없다) · `off`(뜻으로 찾기를 껐거나 · 대상 타입이 없거나 · 고른 `type_slug` 가 대상이
  아니다 — 뜻으로는 못 찾았다) · `unavailable`(모델에 못 닿았다) · `slow`(뜻 찾기 질의가 시간 상한을
  넘어 끊었다 — 잠시 뒤 다시 찾거나 `type_slug` 로 좁힌다). `off` · `unavailable` · `slow` 를 「뜻으로도
  없다」 로 옮기지 않는다.
- `meaning_narrowed` 가 참이면 **다 보지 못해 덜 나왔을 수 있다**(범위가 커서 서버의 색인이 가까운
  것을 먼저 받고 타입 · 부서로 나중에 걸렀거나, 같은 글이 받는 수를 채웠다) — 「없다」 고 답하지 말고
  더 구체적인 말로 다시 찾거나, 타입을 알면 `objects_list(type_slug, q=)` 로 글자로 찾는다. 같은 말로
  `type_slug` 만 풀어 다시 부르는 것은 도움이 안 된다(같은 후보에서 거른다).
- 쪽을 넘기면(`offset`) 뜻 줄은 안 온다 — 첫 쪽에만.

### 먼저 — 이름 하나가 어느 객체인가: `object_resolve(type_slug, name)`

돌아오는 `match` 가 셋 중 하나다.

| `match` | 뜻 | 할 일 |
|---|---|---|
| `exact` | 하나로 정해졌다 | `object.id` 를 쓴다 |
| `candidates` | 여럿이거나, 이름의 일부만 겹친다 | **쓰지 않는다.** 후보를 사람에게 보여 주고 묻는다 |
| `none` | 없다 | 오타인지 아직 안 만든 것인지 사람에게 묻는다. **짐작해서 다른 것을 쓰지 않는다** |

식별자 → 별칭 → 이름 → 포함 차례로 맞추고, 앞에서 정해지면 뒤는 안 본다. 별칭이 있으니
「앤시스」 로 물어도 「Ansys」 가 나온다. **포함으로 하나만 걸려도 `exact` 가 아니다** —
포함은 짐작이고, 짐작을 확정으로 부르면 그 짐작이 그대로 저장된다.

**여러 개를 넣기 전에는 `objects_resolve_many(type_slug, names)` 로 한 번에 묻는다.**
한 줄에 한 번 물으면 이천 줄짜리 원천에 왕복이 이천 번이고, 그러고도 「없는 것」 하나가
묶음 전체를 거절시킨다. `counts` 가 몇 개가 안 풀렸는지 한 줄로 말하니, 사람에게 물을 것만
모아서 한 번에 묻는다.

### 여러 타입을 한 개념으로 — 인터페이스 slug

`objects_list` · `objects_summary` · `object_fields` · `object_resolve` · `objects_resolve_many` ·
`search(type_slug=)` 는 **인터페이스 slug** 도 받는다. 구현 타입 전부를 한 목록으로 묻는다 —
「설비 중 한국산」 이면 시험장비 · 계측기를 따로 묻고 더하지 않는다:

```
objects_list("equip", conditions=[{"field": "country", "op": "eq", "value": "KR"}])
objects_summary("equip", group_by="type")        # 어느 타입이 몇 건
```

- **읽기만이다.** 만들기 · 고치기 · 일괄 입력 · 트리는 타입으로 한다 — 인터페이스로 부르면
  `[OBJECTS-0092]` 로 거절된다. 줄마다 `type_slug` 가 그 객체의 실제 타입이다.
- 조건 · 기준은 **공통 속성**(구현 타입이 같은 키 · 같은 모양으로 가진다)으로 건다. 한 타입에만
  있는 칸은 그 타입으로 묻는다.
- 식별자는 타입마다 따로다 — `object_resolve` 가 두 타입에서 같은 식별자를 찾으면
  `candidates` 다. 후보의 `type_slug` 를 보고 사람에게 묻는다.
- 0건이고 `diagnosis.reason` 이 `no_implementers` 면 그 인터페이스를 **구현한 타입이 아직 없다** —
  객체가 없는 것과 다르다.

### 0건일 때 — 목록에 붙어 오는 `diagnosis`

`objects_list` 가 0건이면 응답에 `diagnosis` 가 붙는다:

```json
{"reason": "filters", "type_total": 240, "hidden": 0,
 "message": "…「등급 = Z」 하나만 빼면 240건입니다. 그 중 180건은 그 칸이 비어 있어서…",
 "filters": [{"label": "등급 = Z", "remaining": 240, "unknown": 180}],
 "next_steps": ["…"]}
```

- `empty_type` — 그 타입에 객체가 하나도 없다. 조건 문제가 아니다.
- `not_visible` — 있지만 안 보인다. **없는 것이 아니라 권한이 없는 것이다.** 까닭은 `hidden_by` 가
  가른다 — `department`(조회가 부서로 좁혀진 설치의 남의 부서)면 그 부서의 관리자에게,
  `view_restriction`(시스템 관리자가 정한 열람 제한)이면 **시스템 관리자에게** 요청하라고 전한다(부서
  관리자는 열람 제한을 바꿀 수 없다). 둘 다면 전체 진단은 몇 건씩인지 `message` 에 적고, 가벼운
  진단은 어느 쪽인지 세지 않았다고 말한다.
- `filters` — 조건이 좁다. `filters[].remaining` 이 「이 조건만 빼면 몇 건」,
  `unknown` 이 「그 칸에 **값이 없어서**」 빠진 수다(다른 타입의 칸이면 **이어진 것이
  아예 없는 것**도 여기 든다). `unknown` 이 `null` 이면 셀 수 없는 조건이다 —
  0 이 아니라 **모른다**.
- `values` — **고를 값 칸에 그 칸의 고를 값에 없는 값**으로 건 조건(「단계 = 양산중」). `near` 는 가까운
  고를 값(「양산」)이고 `options` 는 그 칸의 고를 값이다. **0건의 가장 흔한 까닭이라 먼저 본다** —
  `near` 는 짐작이니 사람에게 「『양산』 을 말씀하신 건가요?」 로 확인한 뒤 다시 묻는다.

**참조 칸은 id 로 건다.** 「모델 = S26」 처럼 참조 칸에 이름을 넣으면 `[APP-OBJECTS-0152]` 로 거절된다
(「id 가 아닙니다」) — `object_resolve` 로 id 를 먼저 찾는다. 예전에는 조용히 0건이었다.

사용자에게 옮길 때 셋을 섞지 않는다. 「없습니다」 와 「안 보입니다」 와 「조건에 맞는 것이
없습니다」 와 「그 칸을 아직 아무도 안 채웠습니다」 는 **서로 다른 다음 행동**을 부른다.

**큰 타입은 가벼운 진단이다**(ADR 0081). 조건마다 「그것만 빼면 몇 건」 을 세는 일은 2,000만 건
타입에서 0건 한 번에 세기가 열 번 남짓이라, 설치가 정한 크기(기본 100만)를 넘는 타입은 **다시 세지
않는다** — `mode: "light"` 이고 `filters` 가 비며, 빈 타입 · 부서 밖 · 고를 값 밖의 값(`values`)까지만
가른다. 부서로 좁힌 사람이면 `type_total` · `hidden` 이 null 일 수 있다(세지 않았다 — 0 이 아니다).
어느 조건 때문인지가 필요하면 `objects_list(..., diagnose="full")`(오래 걸릴 수 있다) 또는 조건을 하나씩
빼며 `objects_summary` 로 센다. 0건이 답인 줄 알면 `diagnose="off"`.

### 이름이 `none` 이면 — `near` 의 짐작

`object_resolve` 가 `none` 이면 축 타입(모델 · 부품 · 공급사)에서 이름 · 식별자 · 별칭의 **글자가 비슷한 것**이
`near` 에 3개까지 온다(「Ansys Fluet」 → 「Ansys Fluent」). **후보(`candidates`)가 아니다** — 그대로 쓰지 않고
사람에게 「『Ansys Fluent』 를 말씀하신 건가요?」 로 묻는다. 맞으면 그 id 를 쓰고, 그 말을 별칭으로 굳히면
다음부터 바로 풀린다(아래). 기록 타입에는 싣지 않는다. `objects_resolve_many` 는 기본으로 안 싣는다 —
`none` 인 줄만 `near=True` 로 다시 묻는다.

### 못 찾은 말은 남는다 — 별칭 후보

`object_resolve` 가 `none` 이거나, `search` 가 0건이거나, `objects_list` 가 **검색어 하나만으로**
0건이면 그 말이 서버에 남는다(별칭 후보 — 누가 찾았는지는 안 남고 몇 사람인지만). 사람이 그것을
어떤 객체의 별칭으로 붙이면 **다음부터 찾힌다** — 「앤시스」 로 못 찾던 것이 「Ansys」 로 풀린다.

1. `alias_candidates(type_slug=)` — 많이 · 여럿이 찾은 것부터. 줄마다 `suggestions`(이름 ·
   식별자 · 별칭이 비슷한 것)가 온다. **짐작이다** — 첫 줄을 고르지 않는다. `suggested_at` 이
   있으면 서버가 **미리 셈해 둔 것**이다(밤마다 다시) — 그 뒤에 만든 객체는 안 들 수 있다.
   `matched="meaning"` 은 글자가 아니라 **뜻이 가까운 것**이다(「뒷면 덮개」 → 「후면 커버」) —
   `score` 의 눈금이 글자 비슷함과 다르니(`scored_by`) 둘을 견주어 고르지 말고, 사람에게 「뜻이
   가까워 보인다」 고 말해 확인받는다.
2. 사람에게 「「앤시스」 를 Ansys 의 별칭으로 붙일까요?」 를 묻고 객체를 받는다(제안에 없으면
   `object_resolve` 로 정한다).
3. `alias_candidate_apply(candidate_id, object_id=, apply=false)` — 붙기 전 · 뒤 별칭과
   `warnings` · `blocking` 을 보인다. `blocking` 이 있으면(다른 객체가 그 별칭을 쓴다) **붙지
   않는다** — 사람에게 말한다.
4. 확인받으면 `apply=true`. 별칭이 될 말이 아니면(오타 · 엉뚱한 말) `action="ignore"`.

네가 찾다 못 찾은 말도 여기 남는다 — 같은 대화에서 사람이 「그건 Ansys 야」 라고 알려 주면,
그 말을 별칭으로 붙일지 물어볼 자리다(붙이는 것은 부서 관리자 이상).

**원천이 보낸 코드도 여기 선다**(ADR 0119) — 데이터 소스가 세 번 연속 못 찾은 참조 칸의 값,
`missing_refs="blank"` 묶음이 비운 참조 칸의 값(「생산실적의 제조사 칸 `M404`」 가 플랫폼의
`M-0404` 인가). 그런 줄은 `origins`(어느 원천이 **지금** 몇 줄로 가리키나 — 차례마다 덮어 5분마다
도는 소스도 수가 불지 않는다)와 `source_rows` 가 있고, `hits` · `people` 은 사람이 찾은 것만이라
0 일 수 있다. 숫자뿐인 코드도 남는다. 붙이면 데이터 소스는 **다음 동기화가 비운 칸을 채운다** —
사람에게 「지금 채워졌다」 가 아니라 「다음 받기부터 이어진다」 고 말한다. 가리키는 것이 다른 길로
들어와 풀리면 그 줄은 저절로 사라진다.

### 판단을 기다리는 일 — 검토함: `review_list` · `review_decide`

별칭 후보 · 기계가 붙인 별칭 · 이름이 같은 객체(병합 후보) · 지워진 것을 가리키는 칸 · 낡은
파생물 · 제안된 관계는 원래 자리가 다 다르다. 검토함은 그것을 **원래 자리에서 읽어** 한 줄(물음 · 근거 · 후보 · 추천 ·
확신도)로 세운다 — 처리도 원래 기능으로 간다(그래서 위의 `alias_candidate_apply` ·
`aliases_review` 와 결과가 같다). 「검토할 것 뭐 있어?」 · 「확실한 건 추천대로 해 줘」 에 쓴다.

1. `review_list(kind=, type_slug=, workspace=, min_confidence=, group=)` — `kinds` 가 종류마다 수
   (`total` 원래 자리에 있는 수 · `matched` 거르기에 맞는 수)를 센다. 요약은 그것으로. 줄의
   `reason` 이 확신도의 근거, `blocked` 가 이 토큰의 주인이 처리할 수 없는 까닭이다.
   `group=True` 면 같은 말 · 같은 지워진 객체 · 같은 출처의 줄이 한 줄로 접힌다(`members`).
   **`kinds[].late` 면 그 종류는 시간 안에 다 못 읽었다**(종류마다 시간 상한 — 한 종류가 느려도
   나머지는 온다). 앞의 `scanned` 건만 왔거나(0 이면 건너뜀) — 「없다」 가 아니다. 그 종류의
   `notes` 를 전하고 `review_list(kind=<그 종류>)` 로 다시 부른다. `recommendation="without"` 은
   추천이 없는 줄만이다 — 별칭 후보면 글자가 비슷한 객체도 뜻이 가까운 객체도 없는 말(대개 별칭
   감이 아니지만 「앤시스」 → Ansys 처럼 글자가 다른 이름일 수 있다). 선택지 설명이 「뜻으로
   찾음」 이면 글자가 아니라 뜻이 가까운 것이고, 그것만으로 추천이 된 줄은 확신도가 0.85 를 넘지
   않는다(자동 확인 밖) — 사람에게 그렇다고 말한다. 별칭 후보는 한 사람이 한 번에 몰아 찾은 말 ·
   30일 넘게 아무도 안 찾은 말은 안 선다 — `notes` 가 그 수를 말한다(그것들은 `alias_candidates` 에).
2. 사람에게 보이고 무엇을 할지 받는다. **추천은 규칙의 짐작이다** — 사람이 「추천대로」 라고
   말하지 않았으면 고르지 않는다.
3. `review_decide(decisions=[{kind, item_id, action, value?}])` 또는 「추천대로 모두」
   `review_decide(recommended=True, threshold=0.9, kind=, type_slug=)` — **기본이 미리 보기**
   (`apply=False`). `outcomes[].effect`(무엇이 무엇으로) · `counts.blocked`(막혀서 빠지는 것) ·
   `skipped`(문턱 아래라 안 고른 것) · `by_kind[].undoable`(복원할 수 있나 — **병합은 없다**)를
   사람에게 보인다. `unread` 가 있으면 한 번에 읽는 상한(별칭 후보 200줄) 밖은 고르지 않았다 —
   그것까지는 사람이 화면의 「전부 작업으로」 로 한다(작업이 전부 미리 보고 사람이 적용)고 전한다.
   밤마다 확실한 것을 「추천대로」 하는 **자동 확인**은 시스템 관리자가 화면에서 켠다 — 네가 켜지
   않는다.
4. 확인받으면 **같은 인자**에 `apply=True, fingerprint=<미리 보기의 값>`. 그 사이 바뀌었으면
   아무것도 안 하고 거절된다 — 다시 미리 보고 다시 묻는다. 적용하면 `batch_id` 가 온다 —
   복원은 화면(내 부서 › 검토함 › 최근 적용)에서 한다. 큰 묶음은 작업이 되어 `job` 으로 온다.

`action` 은 `accept`(추천대로) · `choose`(다른 것으로 — `value` 에 `choices[].value`) ·
`ignore`(무시 — 검수 대기 별칭에는 없다). 「적용을 기다리는 계획」 · 「선 기다림」 줄은 처리
길이 없다 — `url`(원래 화면, 없으면 `link` 를 「화면의 그 경로」 로)을 사람에게 전한다.

**제안된 관계**(`proposed_relation`, ADR 0042) — 열린 제안마다 한 줄(근거 · 확신도 · 출처 · 양 끝).
후보는 `accept`(확정) · `reject`(거절). 제안의 확신도가 0.5 이상이면 추천이 `accept` 이고 줄의 확신도가
그 값이다 — 「추천대로 모두」 는 문턱 이상만. 확신도가 없거나 낮으면 추천이 없다. 같은 `origin_ref`
의 줄은 `group=True` 로 접힌다. 복원(화면)은 확정한 관계를 해제하고 제안을 다시 연다(그 뒤 관계가
수정됐으면 하지 않는다). 네가 낸 제안을 네가 「추천대로 모두」 로 확정하지 않는다 — 사람이 말한 것만.

**문서 속 이름**(`document_name`, ADR 0122) — 문서 본문에 링크 없이 적힌 객체 이름마다 한 줄(그
문장 · 무엇으로 맞았나 · 몇 번 · 같은 말에 맞은 다른 객체). 후보는 `linked`(연결 — 그 객체의 「언급한
문서」 에) · `dismissed`(아님 — 계속 적혀 있어도 다시 묻지 않음). 같은 말에 맞은 다른 객체가 없을
때만 추천이 `linked` 이고, 확신도는 식별자 0.95 · 표기만 다른 식별자 0.9 · 이름 · 별칭 0.85 다 —
「추천대로 모두」(문턱 0.9)는 식별자로 맞은 것만 연결한다. 이름은 「후면 커버」 처럼 문장의 보통 말과
겹칠 수 있으니 문장을 사람에게 보이고 정하게 한다. 같은 문서의 같은 말은 `group=True` 로 접힌다
(「N10」 이 모델과 판매 모델에 다 맞으면 맞는 하나를 `linked`, 나머지를 `dismissed`). 본문은
고치지 않는다 — 링크를 넣고 싶으면 `document_write` 는 따로, 사람이 말한 것만.

**낡은 파생물**(`stale_lineage`, ADR 0041) — 바로 낡은 파생물마다 한 줄(어느 원천이 어떻게
바뀌었나). 후보는 `checked`(영향 없음 확인) · `rebuilt`(다시 만들었음)이고 추천은 `checked` 지만
**확신도가 없다** — 영향이 있는지는 규칙이 모른다. 줄마다 사람이 정한 것만 `decisions` 로 보낸다
(처리는 `lineage_repin` 과 같은 다시 고정, `relations` 주제의 계보).

### 어디부터 채우나 — `fill_priorities(type_slug=, limit=)`

「이 플랫폼에서 지금 무엇을 먼저 채워야 해?」 에 답하는 자리다. 품질(`quality_report`)이 「무엇이
나쁜가」 라면 이것은 「어디를 채우면 무엇이 좋아지나」 다.

- `priorities[]` — 줄 세운 것. `kind` 는 `field`(칸) · `relation`(선이 없는 관계) · `refs`(지워진
  것을 가리키는 칸) · `waiting`(데이터 소스가 끝점을 기다리는 선) · `aliases`(별칭 없는 객체 —
  못 찾은 말이 쌓인 타입에서만) · `empty_type`(객체가 하나도 없는 타입). 줄마다 `uses`(쓰는 곳),
  `gain`(채우면 좋아지는 것), `link`(빈 것만 거른 화면 주소 — 사람에게는 옆의 `url`).
- `types[]` — 타입마다 객체 수 · 필수 칸이 빈 객체 · 칸별 채움률(낮은 것부터) · 관계 · 별칭.
  `type_slug` 를 주면 그 타입의 칸이 전부 온다.
- **큰 타입은 표본 어림이다**(`estimated`, `sample_rows`, `notes`). 수를 전할 때 「약」 을 붙인다.
- 끝을 정하지 않은 관계 종류는 세지 않는다 — 어느 타입이 그 선을 가져야 하는지 정해지지 않았다.

### 데이터 규칙 — `data_rules` · `data_rule_save`(ADR 0120)

「이 조건에 맞는 객체가 있으면 안 된다」 를 저장해 두고 플랫폼이 밤마다 센다. 첫 확인은
기준선(이미 있던 위반)이라 알리지 않고, 그 뒤 새로 선 위반만 알림 받는 사람에게 한 통으로 간다.

- 읽기 — `data_rules()` 는 규칙 · 위반 수(이 토큰 주인의 눈) · 지난 확인 상태, `rule=<id>` 는
  위반 객체와 확인 기록. `last_run.state` 가 `broken` 이면 정의가 바뀌어 조건이 못 선다 —
  그 `message` 를 그대로 전하고 화면에서 고치라고 한다. `time` 이면 규칙 하나를 5분 안에 못
  셌다 — 조건을 좁히라고 전한다.
- 저장 — **두 번 부른다.** 첫 부름(표시 없음)은 저장하지 않고 미리 보기(범위 · 조건을 사람의
  말로 · 지금 걸리는 수 `matching` · 예 · 주의 `notes`)와 `confirm` 을 돌려준다. 그것을 사람에게
  보이고, **사람이 「좋다 · 저장해」 라고 한 뒤에만** 같은 인자에 `confirm` 을 넣어 다시 부른다.
  인자가 하나라도 다르면 서버가 거절한다(다시 미리 보고 다시 묻는다).
- `notes` 가 「절반이 넘게 맞는다」 면 조건이 거꾸로일 수 있다 — 규칙은 「맞으면 위반」 이다.
- 전사 규칙은 시스템 관리자, 부서 규칙(`workspace`)은 그 부서 관리자만 저장한다.
- **저장 때 경고** — `object_create` · `object_update` 의 답에 `rule_warnings` 가 있으면 저장은
  됐지만 그 객체가 그 규칙에 맞지 않는다. 사람에게 규칙 이름 · 근거를 알리고 고칠지 묻는다 —
  짐작으로 값을 지어 넣어 맞추지 않는다. `rule_warnings_note` 는 시간 안에 다 못 본 규칙이
  있다는 말이다(밤 확인이 센다). 다른 객체가 바뀌어 생긴 위반(부품이 단종돼 제품이 위반)은
  여기 오지 않는다 — `data_rules` 로 본다.

`objects_list(type_slug, q=, properties=, conditions=, status=, limit=, offset=, columns=)`:

- `q` 는 이름·식별자·검색 속성. `properties={"grade": "A"}` 는 「같음」 의 짧은 꼴.
- `conditions` 는 화면의 조건 줄과 같다 — **조건끼리는 모두 AND**(같은 칸에 둘을 걸어도 AND —
  `gte 10` + `lte 20` 이 범위다). 한 칸의 「A 또는 B」 는 `in` 의 값 `A|B` 로 쓴다:
  ```json
  [{"field": "power", "op": "gte", "value": "10"},
   {"field": "license", "op": "in", "value": "상용|오픈소스"},
   {"field": "vendor", "op": "notempty", "value": ""}]
  ```
  연산은 칸의 종류가 정한다(숫자·날짜 `eq ne gt gte lt lte in`, 글자 `eq ne contains
  starts in`, 선택·참조 `eq ne in`, 참/거짓 `eq`, 모두 `empty notempty`). 안 맞는 연산은
  서버가 `[코드] 문구` 로 거절한다 — 우회하지 말고 고친다. `ne` 는 **자리마다 뜻이 다르다** —
  아래 「다른 타입의 칸」 의 `ne` 를 먼저 읽는다.
- **하위 전체** — 참조 칸에 `"op": "under"` 면 **그 객체이거나, 가리키는 타입의 트리로 그 아래
  전부**다(「이 어셈블리 아래 전부에 달린 서비스 기록」). 목록의 객체 **자신**은 `"field": "id"`.
  걸음 끝의 참조 칸(`ref.model.part`) · 관계로 이어진 것(`out.<관계>`)에도 된다. 값은 객체 id,
  여럿이면 `|`. 트리(`list_view.tree`)가 없는 타입이면 거절한다 — 그때 「아래」 는 정해져 있지 않다.
  펼치는 깊이는 20단계까지.
- **제외** — 조건에 `"exclude": <번호>` 를 붙이면 같은 번호끼리 AND 로 묶어 **그 묶음에 맞는
  것을 뺀다**(「(SW 로 시작) 인 것은 빼고」). 묶음끼리 · 다른 조건과는 AND. 칸이 비어 비교가 안
  되는 기록은 남는다. 화면 주소는 `nf<번호>.<칸>.<연산>=<값>` 이다.
- **같은 관계 묶음** — 조건에 `"edge": <번호>` 를 붙이면 같은 번호끼리 **같은 선 하나**에서 함께
  맞아야 걸린다(아래 「다른 타입의 칸」 의 선의 칸). 제외와 함께면 `{"exclude": 1, "edge": 1}` —
  「(그 선이 X 이고 4개 이상) 인 것은 뺀다」. 화면 주소는 `fe<번호>.` · `nf<n>.fe<m>.` 이다.
- **이어진 칸** — `columns=["out.sku_base.label", "in.svc_case:model"]` 면 줄마다 그 주소의 값이
  `linked[<id>][<주소>] = {values: [{value, label}], more}` 로 온다(`linked_columns` 가 열 머리).
  **상대의 값이 필요하면 줄마다 `object_get` 하지 말고 `columns`** — 한 번에 온다. 칸마다 20개까지,
  이어진 것마다 값 하나(같은 값이 여러 번일 수 있다), `more: true` 면 더 있다(몇 개인지는 세지 않았다
  — 수는 `objects_summary`). 볼 수 없는 객체는 걷지 않는다. 주소는 조건과 같다(10개까지).
- 응답의 `total` 이 전체 수다. 한 쪽은 200까지. **몇 건인지 세려면 넘기지 말고 통계로.**

### 다른 타입의 칸 — `object_fields(type_slug)`

「미국 기업이 만든 툴」 은 기업 목록을 거치지 않는다. `object_fields` 가 주는 주소를
`conditions` 의 `field` 에 그대로 넣는다:

```json
[{"field": "ref.vendor.country", "op": "eq", "value": "미국"},
 {"field": "out.used_by", "op": "notempty", "value": ""}]
```

- `ref.<참조 칸>.<칸>` 참조 칸이 가리키는 것의 칸 · `out.<관계>` 관계로 이어진 것 자체(값은
  상대 id) · `out.<관계>.<칸>` 그것의 칸 · `in.<관계>[.<칸>]` 들어오는 관계.
- **나를 가리키는 것** — `in.<타입>:<참조 칸>[.<칸>]`. 축에서 기록으로 내려가는 물음이 이것이다:
  개발모델 목록에서 `{"field": "in.svc_case:model.symptom", "op": "eq", "value": "S07"}` 는 「증상 S07
  기록이 있는 모델」, `in.svc_case:model` 의 `empty` 는 「기록이 없는 모델」, 통계
  `group_by="in.svc_case:model.symptom"` 은 「증상별 모델 수」(모델마다 그 막대에 한 번). 그 걸음
  자체로는 묶지 않는다. 기록은 토큰 주인이 볼 수 있는 것만 잇는다. 지표의 기준으로는 못 쓴다.
- **두 걸음까지 준다** — 「개발사의 모회사의 국가」 는 `ref.vendor.ref.parent.country`, 「기록의 모델의
  과제의 프로젝트」 는 `ref.model.ref.task.project`. 같은 관계를 되짚는 걸음(끝이 출발한 쪽)은 없다.
  주소로는 넷까지 받지만 `object_fields` 에 없는 주소는 지어내지 않는다.
- 이어진 것이 여럿이면 **그중 하나라도** 맞으면 걸린다. 이어진 것이 **없는** 객체는 너머의 칸
  조건에 안 걸린다(`ne` 도). 「개발사가 없는 툴」 은 참조 칸 `vendor` 의 `empty` 로 묻는다.
- **`ne` 는 자리마다 뜻이 다르다 — 가장 자주 틀리는 곳.**
  - **값이 여럿일 수 있는 칸 자체** — 여러 값 칸, 참조 칸(`vendor`), 관계 자체(`out.<관계>` ·
    `in.<관계>`), 나를 가리키는 것(`in.<타입>:<칸>`): `ne X` 는 **「X 를 하나도 담지 않았다」** —
    `eq X` 의 정확한 반대다. 비어 있는 것(이어진 것이 없는 것)도 든다. 그래서 `eq X` 와 `ne X` 를
    함께 걸면 **늘 0건**이다.
  - **걸음 너머의 칸** — `ref.vendor.country` · `out.<관계>.<칸>` · 선의 칸 `~qty`, 그리고 같은 관계
    묶음(`edge`) 안의 관계 자체: `ne X` 는 **「이어진 것(그 선) 중 하나라도 X 가 아니다」**.
    이어진 것이 없으면 안 걸린다.
  - 「S 가 대지 않는 부품」 은 `{"field": "in.supplies", "op": "ne", "value": <S id>}` 하나.
    「**S 만** 대는 부품(단독 공급)」 은 `{"field": "in.supplies", "op": "eq", "value": <S id>}` +
    `{"field": "in.supplies", "op": "ne", "value": <S id>, "edge": 1, "exclude": 1}`(S 가 아닌
    공급 선이 하나라도 있는 것은 뺀다). 「X 만 든 제품」 · 「그 공급사 말고는 없는 것」 이 다 이
    모양이다. **두 목록을 받아 빼지 않는다.**
- **이어진 것의 개수** — 관계 자체(`out.<관계>` · `in.<관계>`) · 나를 가리키는 것(`in.<타입>:<칸>`) ·
  참조 칸에 `count_eq` · `count_gte` · `count_lte`(값은 0 이상의 정수 — **서로 다른 상대**의 수):
  「공급사가 하나뿐인 부품」 은 `{"field": "in.supplies", "op": "count_eq", "value": "1"}`,
  `count_eq 0` 은 `empty` 와 같다. **무엇이** 몇 개인지는 같은 `"edge"` 묶음에 넣는다 — 묶음의 다른
  조건에 맞는 선(기록)만 센다: 「불합격 시험이 8건 이상인 모델」 은
  `[{"field": "in.test:model", "op": "count_gte", "value": "8", "edge": 1},
  {"field": "in.test:model.result", "op": "eq", "value": "불합격", "edge": 1}]`. 나를 가리키는 것으로
  묶으면(관계 걸음이 없는 묶음) **같은 기록 하나**에서 함께 맞는다. 개수는 묶음이 함께 지나는 걸음
  자체에만 건다(`in.test:model.result` 에는 못 건다).
- **위 전부** — 목록의 자신에 `{"field": "id", "op": "above", "value": <X id>}` 면 **X 이거나 X 를
  (몇 단계 위든) 담은 것**이다 — 「부품 X 를 담은 모델」. 트리는 X 의 타입의 것(부품의 구성)이라
  모델 타입에 트리가 없어도 된다. 「하위 전체」(`under`)의 거울이고 깊이도 20단계까지.
- **부분 목록 — 앞 목록의 결과를 값으로.** 값 대신 `"from": {"type": <slug>, "conditions": [...],
  "q": , "status": }` 를 주면 서버가 **같은 요청 안에서** 그 목록을 세워 값으로 쓴다(`in` · `under` ·
  `above` 만, 10만 개까지, 보는 사람이 볼 수 있는 것만): 「EU 판매 모델에 든 부품 전부」 는 부품
  목록에서 `{"field": "id", "op": "under", "from": {"type": "model", "conditions":
  [{"field": "out.sold_in", "op": "eq", "value": <EU id>}]}}`. **앞 목록을 받아 id 를 다시 넣지
  않는다** — 수천 개면 주소가 4만 자를 넘어 끊기고, 그 id 가 네 맥락을 다 지나간다. 부분 목록 안에
  부분 목록은 아직 안 된다(두 단계면 안쪽을 먼저 좁힌다). 화면 주소는 `@<번호>` + `s<번호>.…`
  (화면은 아직 못 받는다 — `link_missing`).
- 참조 칸과 관계가 같은 이름일 수 있다 — `heading` 으로 가른다.
- `out.<관계>.<칸>` 의 칸은 **이어진 객체(상대)의 칸**이다. 선에 붙은 **관계 속성**(BOM 의 수량 · 적용
  옵션처럼 관계 종류의 `properties`)은 **선의 칸** `out.<관계>~<관계 속성>`(`in.<관계>~…` 도)으로
  거르고 센다 — `object_fields` 의 `edge: true` 줄. 유효 기간을 받는 종류는 `~valid_from` ·
  `~valid_to`(시작일 · 끝날)도 선의 칸이다. 선의 칸은 주소 끝에만 선다(`ref.model.out.bom~qty` 는
  되고 `out.bom~qty.label` 은 안 된다). 형별 연산은 객체의 칸과 같다(숫자 범위 · 고를 값 여럿은 「담고
  있나」). 관계 속성 중 참조 · 파일 칸은 못 쓴다.
- **같은 선 묶기 — 가장 흔한 함정.** 조건마다 「이어진 것 중 하나라도」 라서
  `[{"field": "out.bom", "op": "eq", "value": <X>}, {"field": "out.bom~qty", "op": "gte", "value": "4"}]`
  는 **X 1개 + 다른 부품 5개**인 제품도 건다(두 조건이 다른 선에서 맞는다). 「X 가 4개 이상」 이면 두
  조건에 같은 `"edge": 1` 을 붙인다 — 같은 번호의 조건은 그 묶음이 함께 지나는 **마지막 관계 걸음의
  선 하나**(그 선의 칸 · 상대 · 상대의 칸, 그 너머는 그 상대에서 「하나라도」)에서 모두 맞아야 걸린다.
  묶음 안에 관계 자체의 `empty` · `notempty` 는 못 건다(묶음은 이미 그 선이 있다는 뜻). 「옵션 B 에서만
  들어가는 부품」 은 부품 목록에서 `{"field": "in.bom~opts", "op": "eq", "value": "B"}` +
  `{"field": "in.bom~opts", "op": "ne", "value": "B", "exclude": 1}`(B 가 없는 선이 있는 것은 뺀다).
- 통계 `group_by="out.bom~qty"` 는 선마다 그 막대에 든다(제품마다 한 번 — `overlap`). `group_by` 와
  `split_by` 가 같은 관계 걸음(`out.bom.label` x `out.bom~qty`)이면 **같은 선**의 값끼리 나뉜다.
- **기준일** — 관계 걸음(`out.` · `in.`) · 「하위 전체」 · 계층 축은 `as_of`(비우면 오늘)에 **유효한
  관계만** 따라간다. 목록 · 통계 · 내보내기의 `as_of` 가 같은 뜻이다. 참조 칸 걸음(`ref.`)은 기간이
  없다(늘 유효).
- **낡은 것만** — 칸 `lineage`(그 객체 자신의 계보 낡음, ADR 0041): `{"field": "lineage", "op": "eq",
  "value": "stale"}`(바로 · 위에서) · `"direct"`(바로만) · `"fresh"`(낡지 않음), `ne` 도. 기준일과
  상관없이 **오늘의 판정**이다(`relations` 주제의 계보).
- 타입 사이의 **길 전부**는 `ontology_schema` 의 `relation_types` + `reference_edges` 다 — 참조 칸도
  `ref:<타입>.<칸>` 이라는 관계 모양으로 나온다(그래프 · 관련 객체가 같은 것을 쓴다).

### 통계 — `objects_summary(type_slug, group_by=, split_by=, metric=, metric_field=, order=, ...)`

「몇 건」 은 서버가 센다. 목록을 받아 세면 쪽 상한에서 틀린다. 거르기 인자는 `objects_list`
와 같아서 **같은 조건이면 total 이 같다.**

- `group_by`: `status`·`workspace`·`created_year`·`label`·`key`, 속성은 `properties.<키>`, 다른
  타입의 칸은 `object_fields` 의 주소. 쓸 수 있는 전부가 응답의 `group_options`. 걸음은 넷까지
  이어 적을 수 있다(`group_options` 에는 두 걸음까지 실린다).
- **계층 축** — 트리가 있는 타입을 가리키는 참조 칸 주소 끝에 `@<단계>` 를 붙이면 값을 그 트리의 한
  단계로 접어 센다(`properties.part@0` 은 뿌리별, `@1` 은 뿌리 바로 아래별). 그 단계보다 얕은 값과
  뿌리에서 닿지 않는 값(깊이 20단계 너머)은 자기 자신이다. 막대마다 `drill`(`{field, op}`)이 오면
  **그것이 그 막대의 조건**이다(`under` 또는 `eq`) — 주소(`…@1`)를 조건의 칸으로 쓰지 않는다. 여러 값
  칸이면 한 기록의 두 값이 같은 조상으로 모여도 그 칸에 **한 번**만 센다. 지표의 기준 주소에도 같은
  꼴을 쓴다. 부모가 여럿인 트리에서는 한 노드가 가까운 조상 하나에만 들어, 칸을 누른 목록이 칸의
  수보다 많을 수 있다 — 그렇다고 말한다.
- **걸리는 시간은 걸음 수가 아니라 지나가는 기록 수다.** 끝이 좁은 네 걸음(「그 부품이 교체된 기록이
  있는 프로젝트」)은 몇 초, 기록 2,000만 건을 다 지나가는 기준은 분 단위다. 목록 · 통계에는 **시간
  상한**(기본 60초)이 있어 넘으면 `[APP-COMMON-0504] 질의가 …초를 넘겨 멈췄습니다` 로 끊긴다 —
  같은 것을 다시 부르지 말고 **끝이 좁은 조건을 먼저 걸거나**(특정 부품 · 모델 · 기간), 자주 보는
  물음이면 **지표**(`metric_list` → `metric_query`, 없으면 `metric_define` 제안)로 묻는다.
- `metric` 이 `sum`·`avg`·`min`·`max` 면 `metric_field`(숫자 속성)가 필요하다.
- `order="asc"` 는 「가장 낮은 것」 을 찾을 때. **「월별 추이」 는 `grain="month"`** —
  `grain`(`day`·`week`·`month`·`quarter`·`year`)이 날짜 축을 그 단위로 묶고, 차례를 안 주면 날짜
  축은 시간순(`key`)이다. 날짜 칸의 `buckets[].key` 는 기간의 **시작일**, `range` 가 `{gte, lt}` 다.
- **날짜 축 시간순은 최근 30기간**(`recent`)이다 — 그 안의 빈 기간은 `count` 0 칸으로 서고, 더 앞
  기간은 「그 밖에(이전 기간)」 로 접힌다. 더 앞이 필요하면 **기간 조건**(`gte` · `lt`)으로 좁히거나
  응답의 `next_offset` 으로 다음 쪽을 받는다(`offset + len(buckets)` 로 셈하지 않는다 — 빈 기간도
  칸이다). 그림으로 옮기면 `chart_hint`(날짜 축은 꺾은선)를 따른다.
- 2100년부터의 기간(「종료 없음」 9999-12-31 · 먼 미래 오타)은 창의 끝을 정하지 않고 `later_groups` ·
  `later_count` 로 따로 센다 — 「그 뒤(2100년부터) N개 M건」 으로 옮기고, 보려면 `gte` 를 `later_from`
  으로 건다. `range.lt` 가 null 이면 끝이 열린 기간(9999년의 마지막 기간)이라 `gte` 하나만 건다.
- 옮길 때 **빼먹지 않는다**: `total` 은 객체 수, 「(비어 있음)」 도 한 칸, `other_groups`·
  `other_count` 가 0 이 아니면 「그 밖에 N종류 M건」, `overlap` 이 true 면 한 객체가 여러 칸에
  들어 **칸의 합이 total 보다 클 수 있다**. `url`(같은 조건의 통계 화면)과 부른 때를 함께 —
  `link_missing` 이 있으면 화면은 그 조건 없이 열린다.
- 「그 칸이 뭔데」 는 `buckets[].key` 를 조건 값으로 `objects_list` — 기준이 `properties.<키>`
  면 field `<키>`, 다른 타입의 칸이면 그 주소, key 가 null 이면 `empty`. **날짜 칸은 `range` 로** —
  `{field, op: "gte", value: range.gte}` 와 `{op: "lt", value: range.lt}` 둘(`eq` 는 0건).
- **세부 기준 값은 기본 12개**(큰 것부터) — 더 보려면 `split_limit`(200 까지) · `split_offset` 으로
  넘긴다(`split_offset + len(splits) < split_total` 면 다음 쪽). 이 쪽에 없는 값은 칸마다 `other_part`
  (「그 밖에 N종류」)로 묶여 `parts` 와 합이 칸의 `count` 다 — 「그 밖에」 를 빼고 옮기지 않는다.
- **묶음이 많거나 표가 답이면 `objects_census`**(전수 집계, ADR 0079) — 30개에서 접거나 500개로 자르지
  않고 묶음 **전부**, 그리고 `check`(묶음 건수의 합이 `total` 과 같은가). `check.matches` 가 false 면 그
  `message`(여러 값 기준이라 겹침 · 어느 묶음에도 안 든 기록)를 먼저 말한다. 5,000 묶음이 넘으면 작업이
  되고 도구가 첫 쪽을 기다려 붙인다 — 다음 쪽은 `objects_census(type_slug, cursor=<next_cursor>)`.

`object_history(type_slug, object_id)` — 언제·누가·어느 칸을 전→후. 값 기록의
`snapshot` 이 그 시점의 값 전체다. 되돌리기는 `object_restore(entry_id)` — 그 `snapshot` 을
사람에게 보이고 그가 고른 시점으로만. **쪽으로 온다** — `items` 는 최근 것부터 `limit`(기본
50)건, `next_before` 가 있으면 `before=<next_before>` 로 더 오래된 쪽을 읽는다(끝까지 안 읽고
「처음부터 그 값」 이라 하지 않는다). `counts` 가 값 기록 · 관계 기록 수다 — 관계가 수만 건인
객체는 `kind="object"`(값 기록만) · `kind="relation"` 으로 따로 넘긴다.

`object_references(type_slug, object_id)` — 이 객체를 가리키는 속성·관계. 지우거나
합치기 전에 본다. `hidden_*` 는 이 사람이 못 보는 것이라 수만 온다(기본 설치는 누구나 전부 보므로 0 —
조회를 부서로 좁힌 설치에서만 생긴다) — 0 이 아니면 지우지 않는다.

`quality_report(kind=)` — 필수값 빈 객체·관계 없는 객체·지워진 것을 가리키는 칸·이름이
같은 객체. 사용자가 「데이터 정리해 줘」 라고 하면 여기서 시작한다: 찾고, 사람에게
보여 주고, 판단을 받은 뒤 `object_update` 로 고친다.

<!--@ objects -->
## 객체 하나씩

- **`workspace_slug` 는 `whoami` 의 `home_workspace_slug`(또는 `memberships[]`)에서.** 비우면
  전역이 되어 시스템 관리자가 아니면 거절된다. 부서를 짐작해 넣지 않는다.
- **만들기 전에 `object_resolve(type_slug, label)`.** 이미 있는 것을 다른 표기로 또
  만들면 같은 것이 둘이 되고, 둘은 반드시 갈린다. `none` 일 때만 만든다.
- `object_create(type_slug, label, key=, properties=, workspace_slug=)` —
  `workspace_slug` 를 비우면 **전역** 객체라 시스템 관리자만 만들 수 있다.
  `key_policy` 가 `required` 인 타입은 `key` 가 있어야 한다.
  **누가 만드나:** 기록 타입(`usage=log`)은 그 부서의 **구성원**이면 넣고, 넣은 사람과 부서
  관리자가 고친다. 축 타입(모델 · 부품 …)은 그 부서의 관리자만. 거절되면 그 말을 사람에게 전한다.
- **다시 부를 수 있게 `idempotency_key=` 를 단다**(ADR 0107) — 만들 것마다 새로 지은 키(uuid 등).
  키는 **공백 없는 영문 · 숫자 · 기호 1~200자**다(`test-record-2026-12-05-3` — 한글은 요청 머리에
  실리지 않아 도구가 보내기 전에 거절한다. 그때는 키를 빼지 말고 새로 지어 다시 부른다).
  시간이 다 되거나 연결이 끊겨 들어갔는지 모르면 **같은 인자 · 같은 키로** 다시 부른다 — 이미
  들어갔으면 새로 만들지 않고 처음 것을 돌려준다(24시간). 식별자가 없는 기록 타입은 키 없이 다시
  부르면 같은 기록이 둘 생긴다. 같은 키로 다른 내용은 `[OBJECTS-0168]`, 그 뒤에 지운 것은
  `[OBJECTS-0169]` — 새 키로 다시 만든다.
- `object_update(type_slug, object_id, properties=)` — **보낸 키만** 병합한다.
  값을 비우려면 그 키에 `null`. 통째로 덮지 않는다. 유효 연도(`valid_from_year` · `valid_to_year`)는
  인자의 `null` 이 「안 보냄」 이라, 비우려면 `clear=["valid_to_year"]` 처럼 이름을 적는다(단종을
  취소해 「지금도 유효」 로). `aliases=` 를 다른 칸과 함께 주면 다른 칸을
  저장한 **뒤에** 별칭을 저장한다 — 다른 칸이 거절되면 별칭도 안 바뀐다. 다른 칸은 저장됐는데
  별칭만 거절되면 답의 `error` 곁에 `saved`(이미 저장된 객체)가 온다 — 「다른 칸은 저장됐고 별칭만
  거절됐다」 고 전하고 별칭만 다시 보낸다.
- 참조 속성(`data_type: object_ref`)에는 상대 객체의 **id** 를 넣는다. id 를 모르면
  `objects_list` 로 먼저 찾는다 — 찾기는 별칭에도 걸린다. 상대는 **그 칸의 대상 타입**이어야
  한다(`ref_type_slug` — 인터페이스면 그것을 구현한 타입). 아니면 `[OBJECTS-0094]` 로 거절된다 —
  대상이 인터페이스면 `objects_list(<인터페이스>)` · `object_resolve(<인터페이스>, 이름)` 로 찾는다.
- **별칭** — 같은 것을 다르게 부르면(「Ansys」 「앤시스」 「ANSYS Inc.」)
  `object_update(aliases=[...])` 로 다른 이름을 붙인다. 그 뒤로 파일·참조·찾기가 그 표기로도
  같은 객체를 찾는다. **같은 것을 새로 만들지 말고 별칭을 붙인다.** 이미 둘이 됐으면
  `object_merge(object_id, into=)` — 미리 보기로 두 객체와 지는 쪽을 가리키는 것을 사람에게 보이고,
  어느 쪽이 남을지 확인받은 뒤 `apply=true`. 지는 쪽 이름이 자동으로 별칭이 된다. 지는 쪽을 가리키는
  기록이 2만 건을 넘으면(인기 모델) 작업으로 돌고 도구가 기다린다 — 돌아온 `status` · `result` 를 전한다.
- **지우기** — `objects_delete(type_slug, ids, mode=)`. 미리 보기가 줄마다 지울지 · 거절할지를
  말한다. 적용은 **지울 수 있는 줄만 지우고 막힌 줄은 남긴다** — 무엇이 남았는지 사람에게 전한다.
  다른 것이 가리키는 객체는 기본(`block`)으로 거절된다 — `object_references` 를 사람에게
  보이고, 그가 「참조를 비우고 지운다」 고 정하면 `mode="detach"`(가리키는 기록이 2만 건 넘는 객체는 그
  줄이 작업으로 돌고 `rows[].job` 에 결과가 온다). 그만 쓰는 것이면 지우지 말고
  `object_update(status="deprecated")`. 지운 행도 기록으로 남는다.
- `object_get` 은 `object` · `properties_schema` · `related`(양방향) 를 함께 준다 —
  화면의 상세와 같은 것이다.
- `kind_class` 가 `system` 인 타입(부서·계정 등)은 **행이 없다** — 다른 표를 비춘다.
  `objects_list` 로 읽고 `object_ref`·관계의 상대로 쓸 수는 있지만, 만들거나 고치지는
  못한다(그 표의 화면에서 한다). 파일·`objects_import` 에서는 그 표의 식별자(부서면
  slug, 계정이면 로그인 아이디)로 적는다.

### 사진 · 파일 붙이기 — `attachment_upload_prepare` → 셸의 `curl`

**파일의 바이트는 모델(당신)을 거치지 않는다.** 파일을 열어 읽거나, base64 로 바꿔 도구 인자에
넣거나, 내용을 속성에 적지 않는다 — 1MB 가 수십만 토큰이고 그만큼 일을 못 한다. 받기도 같다:
첨부는 `object_get` 의 `attachments[]` 에 **이름 · 크기 · `is_image` · 가로세로만** 오고, 사진을
보려면 사람이 화면에서 본다.

1. 붙일 객체의 id 를 찾는다(`object_resolve`), 붙일 칸을 고른다 — `object_fields` · `ontology_schema`
   에서 `data_type: file` 인 칸. 칸의 `accept: image` 면 **서버가 이미지로 읽은 것(PNG · JPEG · GIF ·
   WebP)만** 붙는다 — PDF · 엑셀은 거절된다. 칸이 없으면 `field` 를 비운다(「그 밖의 첨부」).
2. `attachment_upload_prepare(type_slug, object_id, local_path, field=)` — `local_path` 는 **당신의
   셸에서 보이는 경로**다. 서버는 그 파일을 열지 않고 명령에 넣기만 한다.
3. 돌아온 `curl` 을 셸에서 **그대로 한 번** 실행한다(5분 안). 응답은 붙은 첨부(`id` · `is_image`)다.
   `{"error": ...}` 면 그 말을 사용자에게 전한다(이미지만 받는 칸 · 권한 · 표 만료).
4. 여러 장이면 장마다 1 ~ 3. 표는 한 장에 하나다.

- 셸이 없는 클라이언트(예: Claude Desktop)는 **올리지 못한다** — 사람에게 화면의 그 칸에서
  올려 달라고 한다. 다른 길(base64 · 파일 내용을 글로)을 찾지 않는다.
- Windows PowerShell 에서는 `curl` 이 다른 명령이다 — `curl.exe` 로 부른다.
- curl 이 인증서 오류(`SSL certificate problem`)를 내면 **`-k` 로 넘기지 않는다** — 셸이 회사
  인증서를 모르는 것이다. 그 말을 사람에게 전한다(화면에서 업로드하거나 인증서를 설치한다).
- 붙이고 뗀 일은 객체의 이력에 남는다(`object.attachment.add` · `.remove`). 잘못 붙였으면
  사람이 확인한 뒤 `attachment_remove(attachment_id)`.

### 여러 객체의 한 칸 — `bulk_edit(type_slug, ids, field, value, apply)`

「등급 A 인 것 전부 B 로」 는 `objects_list` 로 id 를 모아 여기로. `field` 는 `status` ·
`description` · `workspace` · `properties.<칸>`. 기본은 계획이다 — 몇 건이 바뀌고 몇 건은
**왜 안 되나**(남의 부서 것)가 행마다 온다. 적용하면 `batch_id` 가 오고, **그것을 사용자에게
알려 준다** — `bulk_edit_undo(type_slug, batch_id, apply)` 가 그 묶음을 통째로 되돌린다.
그 뒤에 따로 고쳐진 객체는 되돌리지 않고 이유를 적는다.

### 상태 흐름 — 선택 칸이 바뀌는 길(ADR 0121)

`ontology_schema` 의 타입에 `flows` 가 있으면 그 선택 칸(`property`)은 정해진 걸음으로만
바뀐다 — 「개발 → 시험 → 양산」. `steps` 는 걸음(`from` → `to`), `initial` 은 만들 때 · 빈 값에서
처음 정할 때 쓸 수 있는 값(비면 아무 값), `mode` 는 `warn`(경고만) · `block`(막기)이다. 걸음에
`action` 이 붙어 있으면 그 걸음은 그 행동(아래)으로만 간다 — 칸을 직접 고치면 흐름 밖이다.

- **고치기 전에** 지금 값에서 갈 수 있는 값을 본다. 사람이 그 밖의 값을 말하면 먼저 그렇다고
  말한다(「양산에서는 시험으로만 갑니다」).
- `warn` — 흐름 밖도 저장된다. 답의 `flow_warnings` 에 그 변경이 오고 기록에 남는다 — 사람에게
  전한다.
- `block` — 흐름 밖은 `[FLOWS-0001]` 로 거절되고 아무것도 바뀌지 않는다. **토큰으로는 넘지
  못한다** — 정말 흐름 밖이어야 하면 그 객체의 관리자가 화면에서 사유를 적고 저장한다고 전한다.
- **사이 값을 거쳐 가며 맞추지 않는다** — 「개발 → 양산」 이 막혔다고 시험을 한 번 거쳐 저장하면
  있지도 않던 「시험」 이 기록에 남는다. 그 걸음들이 실제로 있었다고 사람이 말할 때만 한 걸음씩.
- `bulk_edit` 계획에서 막기의 흐름 밖 줄은 오류(그 줄만 안 바뀐다), 경고만은 줄에 「상태 흐름
  밖」 이 붙는다. 파일 가져오기 · 묶음 · 데이터 소스 · 되돌리기는 막지 않고 기록만 한다 — 이것을
  막기를 피하는 길로 쓰지 않는다.
- 흐름 밖 변경과 값마다 머문 날은 화면의 데이터 품질 › 상태 흐름에서 본다. 흐름을 정하고
  바꾸는 것은 시스템 관리자가 화면(정의 › 타입 › 속성)에서 한다.

### 행동 — 정해진 변경 묶음: `object_actions` → `object_action_run`(ADR 0121)

타입에 행동이 있으면(`ontology_schema` 의 `types[].actions`) 그 일은 칸을 하나씩 고치지 말고
행동으로 한다 — 「BT-2041 단종 처리해 줘」 는 단계 = 단종 · 단종일 = 오늘 · 대체 부품 추가 ·
부서에 알림이 한 번에, 한 트랜잭션으로 된다. 칸을 따로 고치면 둘째 · 셋째를 빠뜨리고, 「행동으로만」
걸음은 거절된다.

1. `object_actions(object_id)` — 이 객체에서 이 토큰 주인이 할 수 있는 행동. `can_run` 이 거짓이면
   `why` 를 그대로 전한다(권한 · 실행할 수 있을 때가 아님 · 정의가 바뀌어 멈춤). 실행할 때 채울
   `inputs`(필수 · 종류 · 선택할 값 · 가리키는 타입)를 본다 — 객체를 가리키는 입력은
   `object_resolve` 로 id 를 먼저 찾는다.
2. `object_action_run(object_id, action, inputs)` — **표시 없이** 부르면 실행하지 않고 해 보고 되돌린
   미리 보기를 준다: 바뀌는 칸(전 → 후) · 추가 · 해제될 관계 · 알림 받을 사람 수 · 상태 흐름 밖 ·
   데이터 규칙 경고. **이것을 사람에게 그대로 보이고 실행할지 묻는다.**
3. 사람이 「좋다 · 실행해」 라고 하면 **같은 `inputs`** 에 `confirm=` 을 넣어 다시 부른다. 그
   미리 보기 하나에 대한 「좋다」 다 — 짐작으로, 다른 객체 · 다른 행동에 받은 「좋다」 로 넣지
   않는다. 입력이 다르거나 그 사이 객체 · 해제될 관계 · 행동의 정의가 바뀌었으면
   거절되니(ACTIONS-0010) 다시 미리 보고 다시 묻는다.

- ACTIONS-0007 이면 실행 뒤 확인(데이터 규칙)에 걸려 **아무것도 바뀌지 않았다** — 그 규칙의 이름 ·
  근거를 전하고 무엇을 먼저 채울지 묻는다.
- 실행 기록은 `object_actions(object_id, runs=true)`. 행동을 만들고 바꾸는 것은 시스템 관리자가
  화면(정의 › 타입 › 속성의 「행동」)에서 한다.

<!--@ bulk -->
### 문서 — 백서 · 위키 페이지(ADR 0053)

문서 속성(`ontology_schema` 의 `data_type: document`)은 **마크다운 본문**이 속성 칸이 아니라 따로
담긴다 — `object_update(properties=)` 로는 못 쓴다(`[ONTOLOGY-0016]`).

- **고치기 전에 `document_read`.** 돌아온 `revision` 을 `document_write(base_revision=)` 로 보낸다.
  처음이면 0. 그사이 사람이 고쳤으면 `[OBJECTS-0149]` — **덮어쓰지 말고** 다시 읽어 사람이 고친
  문장을 살린 본문으로 쓴다.
- **본문을 통째로** 보낸다(한 절만 고쳐도 전체). 100만 자까지. `note` 에 까닭 한 줄
  (「백서 v2 반영」 · 「3장 표 수치 수정」) — 판 목록(`document_revisions`)에 남는다.
- 판마다 누가 · 어느 토큰으로 고쳤는지 남는다 — 네가 쓴 판은 사람이 검토한다. 사실과 원문의
  문장을 바꿔 쓰지 말고, 요약 · 정리는 원문에 있는 것만.
- **객체를 가리킬 때는 링크로** — `[N12 카메라](/o/part/<객체 id>)`. id 는 `object_resolve` ·
  `objects_list` 로 찾는다(짐작하지 않는다). 저장하면 그 객체의 상세에 「이 객체를 언급한 문서」 로
  모인다. 이름만 적으면 시스템 관리자가 켠 타입일 때 **「문서 속 이름」**(ADR 0122)으로 찾혀 1분
  안에 「확인 전」 이 되고, 사람이 「연결」 해야 모인다 — 아는 객체는 처음부터 링크로 쓴다.
- **「이 객체가 나온 문서」** 는 `object_mentions(object_id)` — `mentions`(링크 · 연결한 이름, 그
  자리의 문장)와 `unconfirmed`(이름이 적혔는데 아직 확인 전). 확인 전은 언급이 아니다 — 답할 때
  「이름이 적힌 문서(확인 전)」 로 나눠 말한다.
- **본문 없이 판 · sha256 만** — `document_read(body=False)`(답의 `body` 는 빈 글자, `sha256` 은 본문의
  UTF-8 · 줄바꿈 `\n` 의 것). `document_write` 의 답에도 `sha256` 이 온다 — 쓴 것을 대조하려고 본문을
  다시 받지 않는다.
- **로컬 파일을 넣을 때(백필 · Word 여러 건)는 이 도구로 옮겨 적지 않는다**(ADR 0099) — 본문이 도구
  인자라 수백 건이면 토큰이 들고 옮기다 틀린다. 사용자 PC 의 **정제 키트**가 있으면
  `docx_extract` → `document_push`(초안 · 그림을 파일 그대로 zip 으로 올려 계획만) → 계획을 사용자에게 보이고
  「좋다」 하면 `document_apply`(적용하고 sha256 으로 대조까지). 키트가 없을 때만 아래처럼 한 편씩.
- **Word · 마크다운 원본을 한 편 넣을 때** — Word 는 마크다운으로 바꿔 넣는다: 제목 → `#` · `##`,
  목록 → `-`, 표 → `|` 표, 굵게 → `**`. 머리글 · 바닥글 · 쪽 번호는 뺀다. 넣은 뒤
  `document_read(body=False)` 의 글자 수 · sha256 으로 잘린 데가 없는지 본다.
- **그림은 원래 자리에 넣는다**(ADR 0056). 차례:
  1. Word 를 풀어 글 초안과 그림 파일을 꺼낸다 — 로컬 정제 도구가 있으면 그 도구(`docx_extract`)가
     그림 자리를 잃지 않고 꺼낸다(EMF · WMF 는 PNG 로 바꿔서). 없으면 `.docx` 를 zip 으로 풀어
     `word/document.xml` 의 차례대로 `word/media/` 의 그림을 맞춘다.
  2. `attachment_upload_prepare(type_slug, object_id, local_path=[그림 경로들], field=<문서 키>)` —
     장마다 표가 오고 `script` 를 셸에서 **바로** 한 번 돌린다(표는 5분). 줄마다 첨부 id 가 온다.
  3. 본문의 그림 자리에 **제 줄 하나로** `![캡션](photo:<첨부 id>?w=<폭>)` — 폭은 본문 너비의 %
     (10 ~ 100, Word 에서 차지하던 폭). 캡션은 Word 의 「그림 1. …」 캡션 문단이나 그림 설명.
  4. `document_write`. 그 문서의 그림 자리(`field`)는 **이미지만** 받는다(PNG · JPEG · GIF · WebP)
     — 그 밖의 형식은 PNG 로 바꿔 올린다.
  - 셸이 없어 못 올리면 그 자리에 `> 그림: <캡션>` 을 남기고 사용자에게 화면에서 올려 달라고 한다.
  - 본문에서 그림 줄을 빼도 첨부는 남는다(옛 판이 그 그림을 가리킨다). 떼는 것은 사람이 화면에서.
- **지표 그림 — 문서에 지금 값으로 그려지는 추이**(ADR 0118). 보고서 · 회의록에 「증상별 월 인입」
  을 숫자를 베껴 넣지 않고 **물음을 적는다** — 본문에 제 줄 하나로:

  ```
  ![증상별 월 인입](metric:<지표 slug>?split=<기준>&d.<기준>=<값>&period_from=2026-01-01&periods=12)
  ```

  - 인자는 `metric_query` 와 같다 — `split`(나눌 기준) · `d.<기준>=<값>`(거르기, 값이 비면 「값 없음」) ·
    `period_from` · `period_to`(YYYY-MM-DD) · `composition=true`(비중) · `periods`(그릴 기간 수, 기본 12 ·
    최대 120). 모르는 인자는 그림 아래 「그림에 쓰지 않은 인자」 로 적힐 뿐 오류가 아니다.
  - **열 때마다 보는 사람의 부서 범위로 지금 값을 다시 센다** — 문서에 숫자가 굳지 않는다. 그래서 같은
    문서도 사람마다 · 날마다 다를 수 있고, 지난 판을 열어도 그 판을 쓴 때의 값이 아니라 지금 값이다
    (화면이 그렇게 밝힌다). **그때의 숫자를 남겨야 하는 결론 문장은 숫자를 글로 함께 적는다.**
  - 표시 줄은 사람이 지표 상세 「추이」 탭의 「문서용 그림 표시 복사」 로도 만든다 — 같은 꼴.
  - 그림 아래에 계산 시각과 「지표 열기」(그 추이 화면)가 붙는다. 지표가 없거나 볼 수 없으면 문서는
    그대로 서고 그 자리에 「지표 「…」 를 읽을 수 없습니다 — <까닭>」.
  - 정제 키트의 `document_push` 는 `metric:` 줄을 올릴 파일로 보지 않고 그대로 둔다.
- **뷰 · 저장한 분석도 같은 꼴로**(ADR 0119) — 제 줄 하나로:

  ```
  ![이번 주 미결](view:<타입 slug>/<저장된 뷰 id>)
  ![대책 효과](analysis:<지표 slug>/<저장한 분석 id>)
  ```

  - 뷰는 부서 홈의 위젯 모양(그림 · 수 · 몇 줄)으로, 저장한 분석은 그 인자로 — 지표 그림과 같이 **열
    때마다 보는 사람의 범위로 지금** 센다. 지난 판에서도 지금 값이라고 밝힌다.
  - **내 것(개인 뷰 · 개인 저장한 분석)은 다른 사람에게 안 보인다** — 그 자리에 「읽을 수 없습니다」 가
    선다. 함께 읽을 문서에는 부서와 함께 쓰는 것을 넣는다.
  - 사람은 목록의 「뷰」 메뉴 · 분석 탭의 저장한 분석 메뉴에서 「문서용 표시 복사」 로 같은 줄을 만든다.
    뷰 id 는 목록 화면 주소의 `view=`, 저장한 분석 id 는 `metric_list` 의 `saved_analyses[].id`.
  - 그때의 답을 문서에 남기려면 숫자를 글로 적는다(남긴 결과는 문서에 싣지 않는다).

## 여러 행 한 번에 — 작업이 된다

`objects_import(type_slug, rows, workspace_slug=)`:

```json
[{"key": "T-001", "label": "ANSYS Fluent", "vendor": "Ansys", "license": "상용"},
 {"key": "T-002", "label": "OpenFOAM", "vendor": null}]
```

**돌아오는 것은 계획이 아니라 작업이다.** 워커가 뒤에서 계획을 세우고, 작은 것은 그 호출 안에
끝난다:

```json
{"job_id": "…", "status": "done",
 "result": {"applied": false, "rows": [...], "counts": {"create": 2, ...}},
 "next": "계획이다 — 아직 아무것도 안 들어갔다. 사용자에게 보여 주고 판단을 받은 뒤 job_apply(job_id) 로 적용한다."}
```

- `status` 가 `queued`/`running` 이면 아직 도는 중 — `job_status(job_id)` 로 다시 묻는다.
  **끝났다고 지어내지 않는다.**
- `result.rows` 는 행마다 `create` / `update` / `unchanged` / `error`. **한 행이라도 `error`
  면 적용 작업 자체가 안 만들어진다.** 오류를 고쳐 다시 보낸다.
- 적용은 **사용자의 판단을 받은 뒤** `job_apply(job_id)`. 같은 파일 · 같은 지문으로 넣는다 —
  미리 본 뒤 누가 그 사이에 바꿨으면 서버가 거절한다(「미리 본 것과 달라졌습니다」). 그때는
  `objects_import` 부터 다시.
- 같은 `key` 가 이미 있으면 **고친다**(upsert). 없는 키는 안 건드린다. `null` 이 비움이다.
- 참조 속성은 상대의 **식별자(key)**, **별칭**, 없으면 **이름(label)** 순으로 풀린다.
  겹치면 거절된다 — 그때는 id 로 적는다.
- `aliases` 열에 `;` 로 여럿, 또는 `{"value": "…", "source": "…", "note": "…"}` 로도 적는다 —
  어디서 온 표기인지가 남아야 나중에 사람이 검수할 수 있다.
- `aliases_mode` 가 별칭을 **더할지 파일대로 맞출지**다. 기본 `add` — 파일에 없는 별칭은
  그대로 둔다. `replace` 는 **파일에 없는 별칭을 지운다**: 원천이 그 객체의 별칭 전부를
  가지고 있을 때만 쓴다. 한 열에서 뽑아 온 조각을 `replace` 로 보내면 사람이 손으로 붙인
  표기가 사라진다.
- 키를 바꿨으면 `renamed_from`(직전 키) · `previous_keys`(이력) 를 함께 적는다 — 받아 가는
  쪽이 「없어진 것」 과 「이름이 바뀐 것」 을 구별하는 자리다.
- **사람이 화면에서 고친 칸은 적재가 비켜 간다**(`human_edits` 기본 `keep`). 계획의 그 줄에
  「사람이 고친 칸은 그대로 둡니다 — 이름 · 공급사」 로 온다 — 그것을 **사용자에게 그대로
  보여 준다.** 칸 단위라 사람이 안 건드린 칸은 그대로 들어간다.
  **`overwrite` 를 스스로 고르지 않는다**: 사람의 수정을 되돌리는 일이고, 되돌린 사실은 그
  사람에게 안 보인다. 사용자가 「원천이 정본이다」 라고 말했을 때만 쓴다.
- 한 번에 10만 행까지.

### 기계가 붙인 별칭은 검수를 기다린다

도구로 넣은 별칭은 **검수 대기**로 남는다. 사람이 승인한 표기와 기계가 짐작한 표기가 같은
무게로 섞이면, 틀린 짐작 하나가 그 뒤의 모든 이름풀이를 조용히 끌고 간다.

- `aliases_pending(type_slug, limit=)` — 아직 검수 안 된 것들. 품질 화면의
  `alias_pending` 과 같은 목록이다.
- `aliases_review(type_slug, alias_ids, action=)` — `approve`(맞다) 또는 `remove`(아니다).
- **스스로 승인하지 않는다.** 내가 붙인 것을 내가 승인하면 검수가 아니라 서식이다. 목록을
  사람에게 보여 주고, 사람이 고른 것만 이 도구로 보낸다.

### 묶음 — `bundle_import(bundle)`

원천 데이터를 정제해 넣을 때는 **`pipeline/` 의 절차**를 따른다(실행 폴더 · 검증 · 미리 보기 ·
적용). 이 도구는 그 묶음을 **한 번에 미리 보는** 자리다 — 정의를 먼저 적용하지 않아도 그 정의로
객체 · 관계를 맞춰 본다. 돌아오는 것은 위와 같은 작업이고 `result` 가 묶음의 계획(정의 · 타입마다의
객체 · 관계)이다. **사람이 확인한 뒤** `job_apply(job_id)` — 전부 아니면 무.

- **`source`** — 원천 잠금(`schema` 주제의 「원천 잠금」). 원천이 넣는 정의 · 객체면 그 원천의 이름을
  단다. 잠긴 타입에 넣으려면 그 타입의 `managed_by` 와 **같은 이름**이어야 한다.
- **`origin`** — 어디서 왔나: `{"system": "datarelay", "pipeline": "<이름>", "run": "<실행 번호>",
  "url": "<실행 화면>", "trace": "<…?type={type}&key={key}>"}`. 묶음 판(`bundle_runs` 의 `origin`)과
  그 판이 넣은 객체의 이력(`object_history` 의 `run`)에 남고, 이력은 `trace` 의 `{type}` · `{key}` 를
  그 객체로 채워 원천의 추적으로 링크한다. 잠금과 달리 기록일 뿐 권한을 바꾸지 않는다. 원천 파이프라인
  이 넣는 묶음이면 꼭 싣는다 — 안 실으면 이력에는 「누가 · 일괄 가져오기」 만 남는다.
- **`documents`** — 문서 칸의 마크다운 본문(`{type_slug, workspace_slug?, key, property, body}`).
  문서만 실은 묶음도 된다. 식별자 범위가 부서인 타입은 `workspace_slug` 를 적는다. 원천이 잠근 타입의
  문서는 그 원천의 `source` 로만 쓴다. 묶음을 되돌리면 그 묶음이 만든 객체는 지우지만 문서의 판은
  되돌리지 않는다(문서의 옛 판으로).

**한꺼번에 많이(백필)** — 길이 둘이다. 크기로 고른다.

| 얼마나 | 길 |
| --- | --- |
| 수백 ~ 천 줄 | `bundle_import` 에 백필 칸 넷 — `preview: "plan"` · `events: "summary"` · `audit: "summary"` · `missing_refs: "blank"`. **행이 호출에 실리므로** 모델이 한 번에 쓸 수 있는 만큼이 한계다 |
| 수만 줄 | 사용자 PC 의 **정제 도구 MCP**(`sp-pipeline` 키트) — `run_init(backfill=True)` → `run_validate` → `run_preview`. 파일이 모델을 거치지 않고 서버로 곧장 간다 |

칸 넷은 **사용자가 백필이라고 정했을 때만** 쓴다 — 넷 다 「전부 아니면 무 · 줄마다 기록」 을
느슨하게 한다. 정제 도구 MCP 가 안 붙어 있으면 **「백필 기능이 없다」 고 답하지 않는다** — 그리로
안내한다:

1. 이 플랫폼 화면의 **「내 정보」** 에서 「정제 도구 키트」 를 받는다 — 서버가 **같은 판**을 들고
   있다(사내망에서는 다른 데서 받을 길이 없다).
2. PC 에 풀고, 같은 자리의 **「이 PC 에 등록 정보 복사」** 를 누른 뒤 키트 폴더의 **`install.cmd`
   를 더블클릭**한다 — 이 플랫폼용 토큰 · 주소가 등록된다(명령을 칠 일이 없다). 플랫폼이
   여럿이면 각 플랫폼 화면에서 한 번씩.
3. Claude Desktop 을 완전히 종료했다가 다시 켠다. 그 뒤 「○○ 자료 작업을 시작하자」 고 말하면
   정제 도구가 차례를 안내한다. 미리 보기 뒤에는 그 요약을 보고 대화에서 **「좋다 · 적용해」** 라고
   하면 정제 도구가 그 계획 그대로 넣는다(`run_apply` — 화면 「작업」 의 「적용」 도 된다, ADR 0100).

### 넣은 판을 되돌린다 — `bundle_runs` → `bundle_undo(run_id)`

백필은 한 번에 수만 줄을 넣는다. 원천의 열을 잘못 맞춘 것을 그 뒤에 알면, 객체를 하나씩
고치는 길밖에 없었다 — 수만 줄에는 그 길이 없다.

- `bundle_runs(limit=)` — 넣은 판들(적용한 것만). `undoable` 이 거짓인 까닭은 셋이다 — 이미
  되돌렸다(`undone_at` 이 있다), 보관 기간(기본 30일)이 지나 되돌릴 기록을 지웠다, 삭제
  표식(`tombstones`)의 병합만 한 판이다(코어 구독 · 허브 묶음 — 병합은 되돌리지 않아 되돌릴
  줄이 없다). 셋째를 「이미 되돌린 판」 · 「기록이 지워진 판」 으로 옮기지 않는다.
- `bundle_undo(run_id)` — **기본은 계획이다.** 무엇이 지워지고(`delete`) 무엇이 넣기 전 값으로
  돌아가고(`update`) 무엇이 다시 이어지는지(`create`) 줄마다 온다.
- **스스로 되돌리지 않는다.** 계획을 사람에게 보여 주고 판단을 받은 뒤 `apply=True`.
  되돌리기는 남의 하루를 지우는 일일 수 있다.
- 건너뛴 줄(`unchanged`)의 **이유도 함께 보여 준다** — 그 사이 남이 고친 줄, 밖에서 가리키는
  것이 생긴 객체, 합치기(참조를 옮긴 것이라 손으로 되돌린다). 「되돌렸습니다」 만 말하면
  남은 것을 아무도 모른다.

### 작업 넷 — `job_status` · `job_apply` · `jobs_list` · `job_cancel`

| | |
|---|---|
| `job_status(job_id, wait_seconds=20, rows=20)` | 어디까지 됐나. 끝나기를 잠깐 기다렸다가 준다. **`next` 가 다음 할 일**을 말한다 — 종류마다 다르다(`job_apply` 로 적용하는 계획 · `datasource_sync(apply=true)` 로 적용하는 계획 · 파일을 내는 작업 · 그냥 끝나는 작업). 계획 줄(`result.rows`)은 **목록마다 `rows` 줄까지**(기본 20, 오류 줄 먼저 · 최대 500) — 더 있으면 `rows_omitted` 가 그 수다. `rows=0` 이면 요약만. 묶음 계획을 다 받으면 백만 자를 넘어 도구 결과의 한도에 걸린다. 건수(`counts`) · 오류(`errors`)는 전체의 것이니 그것으로 요약하고, 줄을 하나하나 옮겨 적지 않는다 |
| `job_apply(job_id)` | 계획을 **사람이 확인한 뒤** 적용. 사용자의 판단 없이 부르지 않는다. 부서 자료 통째 옮기기(`workspace_reassign`)는 토큰으로는 적용되지 않는다(JOBS-31 — 사람이 화면에서) |
| `jobs_list(status=, kind=, mine=)` | 작업 최근 것부터 + 워커가 살아 있나. 결과는 요약뿐이다(계획 줄은 비우고 `rows_omitted` 에 수만) — 줄은 `job_status` 로. `workers[].alive` 가 전부 거짓이면 작업은 영영 대기다 — 운영자에게 알린다. 타이머가 넣은 작업에 파묻히면 `kind` · `mine` 으로 거른다 |
| `job_cancel(job_id)` | 멈춘다 — 기다리는 것은 바로, 도는 것은 단계 사이에서. 시킨 사람만(시스템 관리자는 모두) |

<!--@ relations -->
## 객체 잇기

- `relation_add(type_slug, object_id, relation, dst_object_id, evidence_note)` —
  `relation` 은 `ontology_schema` 의 `relation_types[].slug`. 출발 타입·도착 타입이
  정의와 맞아야 한다.
- 잘못 이었으면 `relation_update`(근거 · 속성만) 또는 `relation_remove`(끊기). `relation_id` 는
  `object_get` 의 `related[].relation_id`. **끊기는 되돌리기가 없다** — 확실하지 않으면 끊지
  말고 사람에게 `object_get` 결과를 보여 준다.
- **양 끝은 id 다.** 이름밖에 없으면 `object_resolve` 로 먼저 푼다 — `candidates` 가
  오면 잇지 말고 사람에게 묻는다. 틀리게 이은 선은 지워도 「왜 그렇게 이었는지」 를
  본 사람의 기억에 남고, 그 기억이 다음 판단을 흔든다.
- **근거를 적는다.** 어느 문서·어느 자료에서 이 연결이 나왔는지. 근거 없는 연결은
  시간이 지나면 아무도 못 믿고, 확인하려면 처음부터 다시 조사해야 한다.
- 여러 줄이면 `relations_import(type_slug, rows, mode=)` — 작업이 된다(`bulk` 주제). 행은
  `{"src": "<key 또는 label>", "relation": "<slug>", "dst": "...", "evidence_note": "..."}`.
  이미 이어진 것은 `unchanged` 라 두 번 올려도 두 겹이 안 된다. 관계에 속성이 있으면
  같은 행에 `"properties": {...}`.
- **유효 기간**(관계 종류가 `effectivity` 일 때, `schema` 주제) — `relation_add(..., valid_from=,
  valid_to=)`(`YYYY-MM-DD`, 끝은 **제외**). 기간만 고치려면 `relation_update(..., valid_to="2026-06-01")`,
  비우려면 빈 글자 `""`(그쪽 끝이 열린다). 겹치는 기간 · 같은 때에 둘이 되는 개수 제약은 서버가
  거절한다 — 우회하지 말고 있는 선의 기간을 먼저 줄인다. 일괄 줄에도 `"valid_from"` · `"valid_to"`.
- **수량** — 관계 종류에 수량 칸(`quantity_key`, `schema` 주제)이 있으면 `relation_add(...,
  properties={"<수량 칸>": 4})` 로 「부모 하나에 자식 4개」 를 적는다. 비우면 전개가 1개로 센다.
- **기본은 오늘이다.** `object_get` · `object_tree` · `object_rollup` · `object_explode` · `graph_neighbors` ·
  `graph_reach` · `graph_path` · `objects_list` · `objects_summary` 는 기준일(`as_of`, 비우면 오늘)에 **유효한 선만**
  본다 — 유효 기간이 지난 선 · 아직 안 된 선은 빠진다. 「예전 구성」 「다음 달 구성」 은 `as_of` 를
  그 날짜로, 기간을 가리지 않고 다 보려면 `object_get(all_periods=True)`(줄의 `period_state` 가
  `past` · `current` · `future`). 사람에게 답할 때 **「○월 ○일 기준」** 을 붙인다 — 날짜 없이 「구성품은
  셋」 이라고 하면 다음 달에 틀린 말이 된다.
- 지표는 **계산하는 날(오늘)** 의 선으로 센다(정의에 기준일이 없다) — 과거 기간의 막대도 지금 구성으로
  묶인다. 「그때의 구성으로」 가 필요하면 `objects_summary(as_of=그 기간의 끝날)`.
- `mode` 가 **없어진 선을 어떻게 할지**다. 기본 `add` — 파일에 없는 선은 그대로 둔다.
  `replace` 는 파일에 나온 **출발 객체 · 관계마다** 그 밖의 선을 끊고, `replace_type` 은
  **타입 전체 · 관계마다** 끊는다. 원천이 그 범위를 통째로 가지고 있을 때만 쓴다 — 조각을
  `replace_type` 으로 보내면 나머지가 전부 지워진다. 끊을 선은 계획에 `unlink` 로 오니,
  **적용 전에 그 수를 사람에게 보여 준다.**

### 제안 — 확실하지 않은 선은 관계가 아니라 제안으로(ADR 0042)

**사용자가 사실로 말한 선은 `relation_add`, 네가 추론 · 추출한 선은 `relation_propose`.** 문서 ·
표 · 대화에서 「이 고장 모드는 이 부품에서 난다」 「이 시험이 이 요구사항을 확인한다」 를 뽑았으면
그것은 네 판단이다 — 바로 이으면 확정 안 된 선이 트리 · 롤업 · 지표 · 코어 API 에 섞이고, 틀린 것을
나중에 아무도 못 가려낸다. 제안은 따로 둔 표에 남아 **확정 전에는 어디에도 안 섞인다.**

- `relation_propose(rows, origin_ref=)` — 줄마다 `{"src_object_id", "relation", "dst_object_id",
  "confidence", "evidence_note"}`(속성 · 기간도 `relation_add` 와 같이). 한 번에 500줄까지. 양 끝은
  id — 이름이면 `objects_resolve_many` 로 먼저 풀고, `candidates` 면 제안하지 말고 묻는다.
- **확신도는 정직하게.** 근거가 그대로 말하면 0.9 이상, 미루어 짐작이면 낮게, 모르면 빼라. 검토함은
  0.5 이상만 「확정」 을 추천하고 「추천대로 모두」 는 문턱(기본 0.9) 이상만 고른다 — 부풀린 확신도는
  사람이 안 보고 확정하게 만든다.
- **근거는 검토자가 읽는 전부다** — 어느 문서의 어느 줄 · 왜 그렇게 봤나(500자). 확정하면 그 관계의
  근거가 된다. `origin_ref` 에 문서 · 작업 이름을 주면 검토함이 그 출처의 제안을 한 줄로 묶는다.
- 응답 `rows[].status`: `created` · `open`(같은 열린 제안 — 더 높은 확신도면 갱신) · `connected`(**이미
  이어져 있다**) · `rejected_before`(**사람이 거절한 적 있다** — `message` 의 까닭을 그대로 전하고,
  사람이 다시 보라고 할 때만 `again=True`) · `error`. `counts` 로 「30건 중 22건 제안, 5건은 이미
  이어져 있음, 3건 거절된 적 있음」 처럼 말한다.
- 권한: 양 끝을 **볼 수만 있으면** 제안된다 — 출발 객체를 못 고치는 토큰이라 `relation_add` 가
  거절됐으면 그것을 제안으로 남겨도 된다(사람에게 그렇게 했다고 말한다). 부서 · 계정(원 표)으로 가는
  선은 제안을 안 받는다.
- 보기: `relation_proposals(type_slug=, object_id=)`(그 객체의 열린 제안) · `relation_proposals(status=,
  relation=, mine=, decidable=)`(전체). **열린 제안은 아직 관계가 아니다** — 「제안돼 있다(확신도 0.8,
  근거 …)」 로 말한다. `object_get` 의 `related` 에는 없다.
- 확정 · 거절은 **사람이 정한 것만** `relation_proposal_decide(id, "accept" | "reject", note=)` — 네가
  제안한 것을 네가 확정하지 않는다. 확정은 「관계 추가」 와 같은 검사(개수 제약 · 순환 · 기간 겹침)를
  타고, 걸리면 OBJECTS-0143(`details.cause`)로 거절되며 제안은 남는다. 잘못 제안한 것은 `withdraw`
  (제안한 사람만). 여러 건 판단은 검토함(`review_list(kind="proposed_relation")`, `find` 주제).

### 계보 — 무엇에서 만들어졌나, 낡았나(ADR 0041)

계보 관계(`relation_types[].lineage_source`, `schema` 주제)는 **맺는 순간 원천의 지금 개정 · 수정
시각이 선에 박힌다**(고정) — `relation_add` · `relations_import` · 묶음 · 화면 어느 길이든. 「이 결과는
도면 Rev.C 기준」 이 선에 남는다.

- `object_lineage(type_slug, id)` — 위(원천 사슬) · 아래(파생물 사슬), 이 객체의 `state`(`fresh` ·
  `direct` **바로 낡음** — 원천이 고정 뒤에 바뀜 · `upstream` **위에서 낡음** — 원천이 낡음)와
  `reasons`(「도면 브래킷 의 개정 B → C」 — 그대로 옮긴다). 원천이면 `impact`(이것으로 만든 것 n개 ·
  낡음 m개) — 「도면을 바꾸면 무엇이 영향받나」 는 그 도면의 `impact` 와 `down`.
- 한 타입에서 낡은 것만: `objects_list(type, conditions=[{"field": "lineage", "op": "eq", "value":
  "stale"}])`(`direct` 는 바로 낡은 것만, `fresh` 는 낡지 않은 것, `ne` 도). 통계 · 내보내기도 같은
  조건이다. 목록 응답의 `lineage` 가 그 쪽의 낡은 줄만 `{id: "direct" | "upstream"}` 로 표시한다.
- **낡음은 오늘의 판정이다** — `as_of` 와 상관없이 오늘 유효한 선 · 지금 값으로 본다. 20단계까지,
  지운 원천은 치지 않는다. 줄의 `revision_key` 가 비었으면 원천에 개정 칸이 없어 수정 시각으로 본
  것이다(이름만 고쳐도 낡음) — 그렇게 말한다.
- **다시 고정** — `lineage_repin(type_slug, id, relation_ids=, basis=, note=)`, **사람이 정한 뒤에만**:
  `basis="checked"`(영향 없음 확인) · `"rebuilt"`(다시 만들었음). 낡음 표시를 없애려고 네가 고르지
  않는다 — 옮긴 고정은 이 도구로 되돌릴 길이 없다. `note` 에 사람이 말한 근거를 적는다(감사 · 이력에
  앞뒤 개정과 함께 남는다). `relation_ids` 를 안 주면 이 객체의 원천 선 전부다.
- **위에서 낡음은 그 객체를 다시 고정해도 안 풀린다** — 원천이 그대로 낡았기 때문이다. 위에서부터
  차례로: 바로 낡은 원천을 다시 고정하면, 그 아래는 다른 까닭이 없으면 함께 풀린다. 원천을 고쳐
  다시 만들었으면(수정) 그 아래가 바로 낡음이 되는 것이 정상이다 — 한 단 내려가 같은 판단을 받는다.
- 검토함(`review_list(kind="stale_lineage")`)에도 바로 낡은 파생물마다 한 줄로 선다 — 처리는 같은
  다시 고정이다(`find` 주제의 검토함).

### 밤에 센 그래프 지표 — `graph_metrics`

그래프 **전체**를 봐야 답이 나오는 넷을 밤마다 세어 둔다(ADR 0067). 하나씩 펼쳐 세면 수천 번이다 — 이것을 먼저 본다.

| 물음 | 부르기 | 읽는 법 |
| --- | --- | --- |
| 무엇을 셌나 · 언제 | `graph_metrics()`(`status`) | `run.stats.relations` 의 키가 **센 이어지는 관계**(BOM 처럼 `transitive` 인 것) — `top` 의 `relation` 에 그대로 |
| 가장 많은 모델이 기대는 부품 | `graph_metrics("top", metric="depends_top", relation=<관계>, type_slug=<부품 타입>)` | `value` = 끝까지 따라 올라가 닿는 **맨 위**(그 관계로 아무것에도 안 든 것 — BOM 이면 모델)의 **정확한 수** |
| 이 객체의 값 · 무리 · 비슷한 것 | `graph_metrics("object", object_id=)` | `scores[].rank` / `of`(몇 개 중) · `cluster` · `similar`(같은 타입의 맨 위끼리 끝까지 펼친 구성의 자카드 위 10) |
| 함께 엮이는 무리 | `graph_metrics("clusters")` → `graph_metrics("cluster", cluster=, type_slug=)` | Louvain — 기준정보 그래프 전체(관계 + 참조 칸)로 짓는다. 이름은 대표(이음이 가장 많은 것) |
| 빠지면 끊기는 다리 | `graph_metrics("top", metric="bridge")` | 가장 큰 다리 = 1 대비. 표본 2,000 출발점의 어림이라 **순위로** 말한다 |

- **언제 센 값인지 말한다**(`run.computed_at`) — 그 뒤에 이은 · 끊은 선은 안 들었다. 「지금」 이 중요하면
  `object_explode(mode="where_used")` · `graph_reach` 로 그 자리에서 센다.
- 무리는 **엔진 · 판마다 조금 다를 수 있다**(무리 번호는 앞 판과 반 넘게 겹치면 이어받는다). 「무리 7 에 든다」 는
  사실로 말하고, 무리의 뜻(제품군 등)은 `cluster` 의 객체 · `types` 를 보고 말한다 — 짐작하지 않는다.
- 조회를 부서로 좁힌 설치에서는 모든 부서를 보는 사람에게만 보인다(403 이면 그 까닭이다).

### 그래프 사본에 Cypher 로 묻기 — `graph_query`

SP 를 밤마다 통째로 실은 **읽기용 사본**(설치마다 Neo4j 무료판)에 Cypher 한 문장으로 묻는다. 관계를 셋
넘게 엮거나 · 집합 위에서 몇 단계든 따라가는 물음이 SP 도구로는 여러 번 · 수만 줄이 될 때 쓴다.

**먼저 SP 도구로 되나 본다** — 개수(`count_gte`) · 위 전부(`above`) · 부분 목록(`from`) · 통계
문턱(`min_value`)으로 한두 번에 되면 그것이 **지금** 값이고 화면 주소(`url`)도 있다. 사본은 어젯밤 것이다.

1. `graph_query(action="status")` — 있나 · 닿나 · `copy.copied_at` · 상한(시간 · 줄).
2. `graph_query(action="schema")` — 라벨 · 관계 종류 · 속성 · `rules`. **이름을 추측하지 않는다.**
3. `graph_query(action="query", query=…, params={…})`.

| 규칙 | 뜻 |
| --- | --- |
| 라벨 | 모든 노드에 `Obj` + 타입 slug(`:gb_part`). 속성 `id`(SP id) · `key` · `label` · `status` · `ws` + 칸 |
| 관계 | 관계 slug, 방향은 SP 의 출발 → 도착. **오늘 유효한 선만**(그 날의 구성은 SP 의 `as_of`) |
| 참조 칸 | `ref_<칸>` — 가리키는 쪽 → 가리켜지는 쪽: `(t:gb_test)-[:ref_model]->(m:gb_model)` |
| 날짜 | ISO 글자 — `e.date >= '2026-05-05'` |
| 몇 단계든 | `-[:gb_bom*1..20]->` — **걸음 상한을 꼭** |
| 값 | `$이름` 매개변수로(`params`). 한 번에 한 문장. 읽기만 |

```cypher
// 불합격 8건 이상 모델의 BOM 중 최근 설계 변경 부품 → 공급사 상위 10
MATCH (t:gb_test {result: '불합격'})-[:ref_model]->(m:gb_model)
WITH m, count(t) AS fails WHERE fails >= 8
MATCH (m)-[:gb_bom*1..20]->(p:gb_part)
WITH DISTINCT p
WHERE EXISTS { MATCH (e:gb_eco)-[:gb_eco_affects]->(p) WHERE e.date >= $cut }
MATCH (s:gb_supplier)-[:gb_supplies]->(p)
RETURN s.key AS supplier, count(DISTINCT p) AS parts ORDER BY parts DESC LIMIT 10
```

- 노드는 `{_node, id, type, key, label, props}` 로 온다 — `id` 는 SP 의 id 그대로라 자세히는
  `object_get(type, id)`, 사람에게는 SP 화면 주소로 옮긴다. 선은 `{_rel, start, end, props}`.
- `truncated` 면 줄 상한에서 잘린 것이다 — 「전부」 로 말하지 말고 `count()` 로 다시 묻는다.
- 시간 상한을 넘으면 끊긴다 — 출발점을 좁히고(`{key: $k}`) 걸음 상한을 줄인다. 같은 것을 다시
  보내지 않는다.
- 쓰기 · `LOAD CSV` · `dbms.` · `apoc.cypher` · `apoc.load` · `USE` 는 거절된다 — 주석 · 백틱 · `\uXXXX` 로
  나눠 써도 같은 말로 본다. 고치기는 SP 에서. 속성 이름이 `use` 면 `n['use']` 로 쓴다(`n.use AS x` 는 `USE` 절
  모양이라 거절된다).
- 사본은 늘 **Cypher 5** 로 읽는다 — 앞에 `CYPHER 25` 를 붙이거나 Cypher 25 의 보간 문자열(`s'…{식}…'`)을 쓰면
  거절된다. 글은 `+` 로 잇는다(`'부품 ' + p.key`). 글 안의 작은따옴표는 `\'` 로 쓴다(`'Lowe\'s'`) — 찾을
  값은 `$이름` 매개변수로 주면 따옴표를 신경 쓰지 않아도 된다.
- 「사본이 없다」(이 설치에 안 깔림) · 「닿지 않는다」(새벽에 다시 싣는 중)면 SP 도구로 묻는다.
- 답에는 **「어젯밤(○일 ○시) 사본 기준」** 을 붙인다. 지금 값이 꼭 필요하면 SP 도구로 확인한다.

<!--@ sparql -->
## 질의어로 묻기 (SPARQL)

**순서** — ① SP 도구(목록 · 통계 · 개수 · 위 전부 · 부분 목록 · 영향 범위 · BOM 전개 — **지금** 값, 화면
주소) → ② 관계를 셋 넘게 엮는 물음은 `graph_query`(Cypher — 빠르고 쓰기 쉽다) → ③ **SPARQL 은 이럴 때**:

- 사람 · 바깥 시스템이 **SPARQL 로** 달라고 할 때(같은 질의를 그쪽에 건넨다 — 아래 「바깥 창구」)
- **온톨로지를 따라** 묻기 — 인터페이스(상위 클래스)로 묶어 보기 「설비인 것 전부」, 공통 속성
  (`rdfs:subPropertyOf`)으로 구현 타입 전부의 값, 정의 자체(`owl:Class` · `rdfs:range`)
- **추론**이 필요할 때(`infer=True` — 상속 · 역관계 · 이행)
- 표준 RDF 어휘(PROV 의 계보 · SKOS 별칭 · Dublin Core 식별자)로 묻기

**어디서 답했나 — 답의 `source`**: `copy` 면 밤에 디스크에 세운 **SPARQL 사본**(ADR 0070) — 기록 타입까지
전부, 객체 상한 없음, `types` 는 안 쓴다. 답에 **`copied_at`(언제 실은 사본인지)** 을 함께 말한다. `memory`
면 질의마다 메모리에 세운 그래프다(사본이 없는 설치 · `infer=True` · 부서로 좁힌 설치) — 그때는 아래의
`types` · 5만 객체 상한 · 기록 타입 빠짐이 그대로다.

**사본은 쓰는 차례에 민감하다 — 출발점에서 걷는 길을 부분 질의로 먼저.**

```sparql
# 0.007초 — 부품에서 위로 걷는 것을 먼저, 그다음 타입
SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE {
  { SELECT DISTINCT ?m WHERE { <…/o/part/PT-1> ^sp:rel.bom+ ?m } }
  ?m a sp:model }
# 23초 — 같은 물음을 한 덩어리로(모델 5,000개마다 길을 다시 걷는다)
SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE { <…/o/part/PT-1> ^sp:rel.bom+ ?m . ?m a sp:model }
```

시간 상한(`RDF-0010`)에 걸리면 이 꼴로 다시 쓴다 — 같은 질의를 다시 보내지 않는다. 값의 꼴: 글자 칸은
`"…"@ko`, 고를 값 · 식별자는 형 없는 글자(`"불합격"`), 날짜는 `"2026-01-01"^^xsd:date` — 꼴이 틀리면
0건이다(`rdf_schema` 의 `rdfs:range` 를 본다).

**바깥 창구** — 바깥 시스템(Jena · SPARQLWrapper · 사내 도구)은 표준 SPARQL 1.1 Protocol 로
`GET /api/rdf/sparql?query=…`(또는 `POST` — `application/sparql-query` 몸통)에 묻는다. 답은
`application/sparql-results+json`, 머리 `Authorization: Bearer <토큰>`(`read` 범위면 된다 — `POST` 도 읽기다,
v0.4.107 전에는 토큰의 `POST` 가 막혔다). 사본에만 묻고(없으면 503), 질의는 2만 자까지(넘으면 413 —
`VALUES` 에 값을 많이 담았으면 나눠 묻는다), 머리 `X-SP-Copied-At` · `X-SP-Truncated` 가 판 · 잘림이다.
사람이 「다른 시스템에서 SPARQL 로 보고 싶다」 고 하면 이 주소와 질의를 건넨다.

**질의어를 쓰기 전에 `graph_neighbors` 로 되는지 본다.** 「이것과 이어진 것들」 은 그쪽이 빠르고,
질의문을 틀리게 쓸 일이 없다. 적어 두지 않은 방향을 **끝까지**(`^관계+`) 따라가는 물음은
`graph_reach` 가 먼저다.

**보이는 것만 답한다** — 목록과 같은 규칙이다(기본은 부서와 상관없이 전부, 조회를 부서로 좁힌 설치는
전역 + 내 부서 — 그 설치에서는 사본이 아니라 메모리 그래프로 답한다). 좁힌 설치에서는 남의 부서 객체가
그래프에 없으므로 0건이 「없다」 는 뜻이 아닐 수 있다 — `objects_list` 의 `diagnosis` 로 확인한다.

**(메모리일 때) 그래프는 메모리에 선다** — 올릴 객체가 5만 건을 넘으면 세우기 전에 `[RDF-0005]` 로
거절한다. 그때는 `types` 로 좁히고, 한 타입 안의 세기 · 거르기는 `objects_summary` · `objects_list` 로
묻는다. **`types` 를 안 주면 기록 타입은 빠진다**(빠진 것은 답의 `left_out`). 질의가 그 기록 타입을
부르면 `[RDF-0006]` 으로 거절한다 — 기록까지 물어야 하면 `types` 에 그 기록 타입과 질의가 지나는 축
타입을 적는다(5만 객체 상한).

절차는 둘뿐이다:

1. `rdf_schema` — 클래스 · 속성 · 관계 이름을 **확인한다**(추측하지 않는다).
   `sp:<타입slug>` · `sp:<타입>.<속성키>` · `sp:rel.<관계slug>`. 역관계 이름 `.inverse` 는
   **`infer=True` 에서만** 값이 있다 — 추론 없이는 `^sp:rel.x` 로 방향을 뒤집는다(추론 없이
   `.inverse` 를 부르면 `[RDF-0009]`. 추론으로 부를 때 사본에는 `<…/ns#rel.x.inverse>` 로 IRI 를 다
   적는다 — 점이 둘인 접두어 이름을 사본이 못 읽는다).
   **관계의 칸**(관계 속성 — 수량 · 옵션)은 선의 구체화한 진술에 `sp:rel.<관계>-<칸 키>` 로 있다:
   `?st a rdf:Statement ; rdf:subject ?s ; rdf:predicate sp:rel.bom ; rdf:object ?o ; sp:rel.bom-qty ?q`.
   인터페이스도 클래스다(`sp:<인터페이스slug>`) — 구현 타입의 객체는 `a sp:<인터페이스>` 로
   **추론 없이** 잡힌다. 공통 속성의 값은 타입마다의 속성(`sp:<타입>.<키>`)에 있고, 그것들은
   `sp:<인터페이스>.<키>` 의 `rdfs:subPropertyOf` 다 — 구현 타입 전부의 값을 한 번에 물으려면
   `?x ?p ?v . ?p rdfs:subPropertyOf sp:equip.maker`(추론 없이 된다).
2. `rdf_query(query, types=[…], infer=False, limit=200)`.

지켜야 하는 것:

- **범위를 좁힌다**(`types`). 안 주면 기록을 뺀 설치 전체를 올린다 — 큰 설치에서는 느리다.
- `infer=True` 는 상속 · 역관계 · 이행이 **필요할 때만**. 느리고, 큰 범위는 서버가 거절한다.
  역관계만 필요하면 추론 없이 방향을 뒤집어 쓰는 편이 빠르다(`?t ^sp:plm_model.task ?m`).
- 답의 `truncated` 가 참이면 **잘린 것이다.** 「전부 이것뿐」 으로 말하지 않는다 — `limit` 을 올리거나
  `COUNT` 로 센다.
- **객체를 셀 때는 `COUNT(DISTINCT ?x)`** — 여러 값 칸 · 여러 선을 지나면 같은 객체가 여러 줄이 된다.
- **이름 · 글 칸은 `"…"@ko` 다** — 꼬리표 없는 글자로 견주면(`VALUES ?l { "볼트" }`) 0건이다.
  `"볼트"@ko` 로 적거나 `FILTER(STR(?l) = "볼트")`. 거꾸로 고를 값 · 식별자는 꼬리표 없는 글자(`"A"`)다.
  **0건이면 답의 `notes`** 가 그런 까닭(꼬리표 · 그래프에 없는 술어 · 타입)을 짐작해 적는다 — 고쳐 다시
  묻고, 「없다」 로 말하지 않는다. `VALUES` 의 자리는 상관없다. 꼬리표가 맞지 않는 삼중 패턴(OPTIONAL
  안의 `rdfs:label "볼트"`)은 **답이 있어도** `notes` 가 적는다.
- **이름을 틀리면 0건이 아니라 거절이다**(ADR 0115) — 질의의 술어 자리 · `a` 의 타입 자리 · 개체의 주어
  자리를 정의와 견준다(FILTER · VALUES 안은 안 본다):
  - `[RDF-0007]` 정의에 없는 이름 · `types` 의 모르는 slug — `details.unknown[].near` 의 가까운 이름으로.
  - `[RDF-0008]` `types` 로 좁혔는데 범위 밖 타입(그 타입 · 칸 · 거기서 나가는 관계)을 부름 —
    `details.add_types` 를 `types` 에 더해 다시.
  - `[RDF-0009]` 추론에서만 값이 생기는 술어를 추론 없이 부름 — `….inverse`(`^` 로 뒤집는다) · 공통
    속성 `sp:<인터페이스>.<키>`(구현 타입의 칸으로, 또는 위의 `rdfs:subPropertyOf` 꼴) ·
    `prov:wasDerivedFrom`(계보 관계 `sp:rel.<계보>` 로). `details.infer_only[].instead` 대로 고친다.
- 0건 · 오류로 끝난 질의는 **값을 가린 모양**으로 「끊긴 질문」(서버 › 느린 요청 · 큰 응답)에 남는다 — 관리자가 AI 가
  어디서 헛도는지 본다. 이름 · 식별자 · 수치는 남지 않는다.
- 쓰기(INSERT · DELETE)와 바깥 호출(SERVICE)은 막혀 있다. 고치는 것은 `object_update` 등으로.
- 사람에게 옮길 때는 IRI 가 아니라 **이름**으로 말한다 — `rdfs:label` 을 함께 SELECT 한다.

```sparql
PREFIX sp: <…/ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?project ?task (COUNT(DISTINCT ?m) AS ?models) WHERE {
  ?m a sp:plm_model ; sp:plm_model.task ?t .
  ?t rdfs:label ?task ; sp:plm_task.project ?p .
  ?p rdfs:label ?project .
} GROUP BY ?project ?task ORDER BY DESC(?models)
```

<!--@ extensions -->
## 이 설치에만 있는 기능 — 확장

확장은 **한 설치에만 붙는 기능 묶음**이다(예: 디지털 트윈 역량 — 시험 항목과 시뮬레이션의
연계 · 축 다섯의 평가 · 인력 · 인프라). 코어(타입 · 객체 · 관계)와 달리 설치마다 있고 없다.

**도구는 둘이다.** 확장마다 도구를 만들면 확장 셋에 도구가 마흔이 되고, 목록이 길어질수록
엉뚱한 것이 골라진다 — 코어에서 타입마다 도구를 두지 않는 것과 같은 이유다.

1. `extensions_schema()` — 켠 확장과 그 자리들. **부르기 전에 여기서 경로를 본다.**
   `endpoints[]` 는 `{method, path, summary, query, body}` 이고, `path` 는 확장 뿌리부터다
   (`dt/pairs`). 이름 뒤의 `*` 는 **필수**다.
2. `extension_call(extension, path, method=, query=, body=)` — 그 자리를 부른다.

지켜야 하는 것:

- **경로를 짐작하지 않는다.** 목록에 없는 경로는 404 다. 꺼진 확장도 목록에 없다 — 「기능이
  없는 설치」 이고, 그렇게 답한다.
- **쓰기는 범위가 따로 있다.** 기계 자격(PAT)으로 고치려면 그 확장의 범위가 토큰에 있어야
  한다(디지털 트윈은 `caegroup:write`). 없으면 오류가 그 이름을 말해 준다 — 사람에게 그
  범위로 토큰을 새로 만들라고 전한다. 읽기는 `read` 로 된다. 그 범위는 확장이 켜져 있을
  때만 발급 목록에 있다 — 꺼진 확장의 범위로는 토큰을 못 만든다.
- **되돌릴 수 없는 것은 사람에게 먼저 묻는다.** 「일괄」 이 붙은 자리(`.../bulk`)는 한 번에
  여러 줄을 바꾸고, 목록을 받는 자리는 **표대로 맞춘다**(보내지 않은 줄이 사라진다).
- **근거를 요구하는 자리가 있다.** 디지털 트윈의 평가는 근거가 비면 저장되지 않는다 — 무엇을
  보고 매겼는지를 모른 채 채우지 말고, 사람이 말한 것을 그대로 적는다.
- 파일을 주는 자리(`.../export` · 첨부 내용)는 도구로 받지 않는다 — 화면에서 내려받는다.
- 기준 정보는 **코어 도구로** 다룬다. 확장의 기준 정보도 온톨로지 객체다(시험 항목 ·
  시뮬레이션 해석) — `objects_list` · `object_create` · `object_update` · `objects_import`
  가 그대로 쓰이고, 불량 유형처럼 목록인 칸도 그 객체의 속성이다.
- **자주검증 회의 표(`jajuverify`)는 온톨로지가 아니다**(ADR 0044 — 먼저 독립된 표). `objects_*` 로 안
  보인다 — 읽고 쓰는 길 전부가 `get_guide(topic="jajuverify")` 에 있다.

<!--@ jajuverify -->
## 자주검증 회의 표 — 읽고 나서 쓴다(ADR 0044)

심사회 · 포스트모텀 · 설명회의 회의 한 장 = 머리(제목 · 일자) + 표. 열은 **항목 · 문제점 · 개선대책 · 일정 ·
비고**이고, 줄은 묶음(머리줄 「설계 부문」)으로 나뉜다. 온톨로지가 아니라 확장의 표다 — 전부
`extension_call("jajuverify", <경로>, method=…, query=…, body=…)` 로 부른다(경로는 `extensions_schema`
가 말한 그대로). 여럿이 동시에 쓰는 표라 **읽은 값을 함께 보내야** 쓴다.

### 1. 찾고 읽는다

- 목록: `GET meetings` — `query={"kind": "review" | "postmortem" | "briefing", "q": …}`(제목 · 묶음 이름 ·
  칸 글 검색). 줄 수 · 작성 완료 수 · 확정(`confirmed_at`)이 함께 온다.
- **한 장: `GET meetings/{id}`** — 고치기 전에 **반드시** 읽는다. `cells`(열 — `kind` 가 `text` 면 글 + 사진,
  `schedule` 이면 일정), `groups`(묶음, 차례대로), `rows`(묶음 없는 것부터 표의 차례대로 — 줄마다 `group_id` ·
  글 칸 넷 · `schedule` · `due_on` · `photos` · `done`), `can_write`(줄 · 묶음 · 사진 · 작성 완료) ·
  `can_manage`(제목 · 일자 · 삭제 · 확정). 못 쓰면 `write_refusal` 의 까닭을 사람에게 그대로 전한다.

### 2. 칸을 고친다 — `PATCH rows/{row_id}`, 고친 칸마다 `expected`

```json
{"problem": "열림 소음 — 저온에서 심함", "expected": {"problem": "열림 소음"}}
```

- `expected` 는 **방금 읽은 그 칸의 값**이다. 빠진 칸이 있으면 422(「고치기 전 값을 expected 에 함께
  보냅니다 — 먼저 한 장을 읽으세요」, `details.missing`) — 한 장을 읽고 다시 보낸다.
- **409(`JAJUVERIFY-0010`)는 그사이 다른 사람이 같은 칸을 고친 것이다.** `details.current`(지금 값) ·
  `updated_by` · `updated_at` 을 사람에게 보이고 **덮어쓸지 묻는다** — 묻지 않고 `expected` 를 지금 값으로
  바꿔 다시 보내지 않는다(그것이 남의 글을 지우는 일이다). 다른 칸끼리는 부딪치지 않는다.
- 보낸 칸만 바뀐다. 글 칸은 빈 글로 비운다. 옛 칸 `due_on` · 오타는 422 다(말없이 버리지 않는다).
- 회의 제목 · 일자(`PATCH meetings/{id}`) · 묶음 이름(`PATCH groups/{id}`)도 같은 규칙이다(`expected`).

### 3. 사진 — 올리고, 글 사이에 놓고, 크기를 고른다

사진은 **그 칸의 첨부가 정본**이고, 칸 글 안의 **한 줄 표시**가 자리와 폭을 말한다:

```
문제점 글 첫 문단
![캡처](photo:<첨부 id>?w=50)
둘째 문단
```

- 표시는 **제 줄 하나**(앞뒤에 다른 글이 있으면 글이다), 폭 `w` 는 칸 너비의 % — 10 ~ 100(빠른 폭 25 · 50 ·
  75 · 100). `[...]` 안의 이름은 비워도 된다.
- **올리기**: `attachment_upload_prepare("", <줄 id>, <로컬 경로>, field="problem", owner_table="jv_rows")` →
  돌아온 `curl` 을 셸에서 한 번 → 응답의 `id`. 칸은 글 칸(`topic` · `problem` · `action` · `remark`)만,
  이미지만 붙는다. 토큰은 `objects:write` 가 함께 있어야 한다(첨부는 공통 자리라 그 범위다 —
  `jajuverify:write` 만으로는 표가 안 나온다).
- **놓기 · 옮기기 · 크기**: 한 장을 읽고, 그 칸 글에 표시 줄을 넣거나(원하는 문단 사이) 옮기거나 `w` 를 고쳐
  `PATCH rows/{id}` 로 보낸다(`expected` 와 함께). 표시를 안 넣은 사진은 칸 끝에 기본 폭(50%)으로 선다.
- 그 칸의 첨부가 아닌 id 를 가리키는 표시는 그려지지 않는다(남의 칸 사진을 옮기려면 그 칸에 다시 올린다).
- **떼기**: `attachment_remove(<첨부 id>)` — **사람이 떼라고 한 것만.** 칸 글의 그 표시 줄은 서버가 뺀다.

### 4. 일정 — 값의 열

`"schedule": [{"date": "2026-11-15", "label": "설계 변경"}, {"date": "2026-11-30", "label": "재시험"}]` — 날짜
차례로 저장되고, `due_on`(완료 예정일)은 그 가장 늦은 날로 따라온다(직접 못 쓴다). 비우려면 `[]`. 덮어쓰기
보호는 목록 통째로다(`"expected": {"schedule": <읽은 목록>}`).

### 5. 줄 · 묶음 — 더하기 · 옮기기(차례 충돌 없음)

- 줄 추가: `POST meetings/{id}/rows` — `{"after_id": 줄}`(그 줄 아래, 그 줄의 묶음) 또는 `{"group_id": 묶음}`
  (그 묶음의 맨 아래) + 처음 값(글 칸 · `schedule`, `expected` 없음).
- 묶음 추가: `POST meetings/{id}/groups` — `{"title": "설계 부문", "row_ids": [옮길 줄…]}` → 새 묶음은
  `group_id`.
- **옮기기: `POST meetings/{id}/move`** — 상대 동작이라 그사이 남이 줄을 더하거나 지워도 409 가 아니다:
  - `{"rows": [줄], "step": "up" | "down"}` — 그 묶음 안의 이웃과(경계는 안 넘는다)
  - `{"group": 묶음, "step": "up" | "down"}`
  - `{"rows": [줄…], "to": {"group": 묶음 | null, "before": 줄, "after": 줄, "at": "start" | "end"}}` — null 은 묶음
    없음(표 맨 위). 기준 줄이 살아 있으면 그 줄의 묶음이 이긴다.
  - 응답의 `skipped`(그사이 사라진 줄 · 묶음), `anchor_missing`(기준 줄이 사라져 끝에 놓음), `changed` 를
    사람에게 전한다.
- **지우기는 사람에게 먼저 묻는다** — `DELETE rows/{id}`, `DELETE groups/{id}?with_rows=false|true`(묶음만 해제 ·
  줄까지), `DELETE meetings/{id}`.

### 6. 작성 완료 · 확정

- 작성 완료: `PUT rows/{id}/done` — `{"done": true}`(그 회의 부서의 구성원 누구나). 수정을 막지는 않는다.
- **확정: `POST meetings/{id}/confirm` 은 사람에게 먼저 묻는다** — 확정되면 확정 해제(`DELETE …/confirm`)까지
  아무도 고치지 못한다(모든 쓰기가 409 `JAJUVERIFY-0009`). 확정 · 해제 · 제목 · 일자 · 회의 삭제는 만든 사람 ·
  그 부서 관리자 · 시스템 관리자만.
- `pulse` · `presence` 는 화면이 쓰는 자리다 — AI 는 부르지 않아도 된다.

<!--@ reports -->
## 보고서 기록 — RA 에서 쌓인 보고서에 묻기

이 쌍둥이에 ReportArchive(RA)의 보고서가 기록으로 쌓여 있다면(데이터 소스 종류 `ra_reports`),
보고서는 **한 기록 타입의 객체**다 — 대개 slug `ra_report`, 이름 「보고서」. 타입은
`ontology_schema` 에서 확인하고(소스 화면의 「보고서 기록 타입 만들기」 가 지은 것), 칸 키는
정해져 있다:

| 칸 | 뜻 |
|---|---|
| `label` | 제목 — **같은 제목이 여럿일 수 있다**(다른 보고서다) |
| `key` · `ra_id` | `RA-<번호>` · RA 의 보고서 번호 |
| `url` | RA 의 원문 주소 — **답에 붙인다** |
| `report_date` | 보고일 |
| `ra_workspace` · `author` · `boards` | 작성 부서 · 작성자 · 게시된 게시판 |
| `phase` · `revision` · `report_type` | 단계(「발행」 · 「검토 중」 …) · 개정 · 보고서 유형 |
| `tags` | RA 의 자유 태그 |
| `ref_<타입>` | **축 태그** — 이 쌍둥이의 개발모델 · 과제 같은 객체를 가리키는 참조 칸 |
| `ra_tags` | 이 쌍둥이에 없는 축 태그 — 「종류: 값」 글 |
| `body` | 본문 — RA 의 **검색용 평문**이라 제목 · 본문 글과 **첨부 파일 이름**이 섞여 있다. 1MB 를 넘으면 앞부분만 있고 끝에 잘렸다고 적혀 있다 |
| `origin_state` · `removed_on` | 원본 상태(「게시 중」 · 「원본에서 내려감」) · 내려간 날 |

### 묻는 길

- **주제로** — `objects_list("ra_report", q="강성 해석")` 이 제목 · 본문 · 태그를 함께 찾는다.
  목록의 본문은 **앞 300자뿐**이다(줄의 `clipped` 가 전체 길이를 말한다) — 내용으로 답하기 전에
  고른 보고서를 `object_get` 으로 읽는다.
- **본문 끝까지** — `object_get` 은 긴 칸을 6,000자씩 준다. `clipped.body.to < length` 면
  `object_get(..., text_from=<to>)` 로 이어 읽는다. **다 읽기 전에 「그런 내용은 없다」 고 말하지
  않는다.**
- **축으로** — 「모델 X 의 보고서」 는 `object_resolve("plm_model", "X")` 로 id 를 정한 뒤
  `conditions=[{"field": "ref_plm_model", "op": "eq", "value": "<id>"}]`. 축에서 거꾸로 — 개발모델
  목록의 `in.ra_report:ref_plm_model` 이 `notempty` 면 「보고서가 있는 모델」, 통계
  `group_by="in.ra_report:ref_plm_model.report_type"` 은 「보고서 유형별 모델 수」(`find` 의 「나를
  가리키는 것」).
- **태그가 빠진 보고서** — 이 쌍둥이에서 태깅하지 않는다(태깅은 RA 에서 한다). 축 참조 칸의 `empty`
  (「모델이 안 달린 보고서」)와 `ra_tags` 의 `notempty`(이 쌍둥이에 못 이은 태그)로 찾아, **어느 보고서에
  어느 축이 빠졌는지** 모아 사람에게 보이고 RA 에서 태깅하도록 권한다. 본문에서 짐작한 축은 「후보」 로만
  말한다.
- **이 쌍둥이에 없는 축** — 그 태그는 `ra_tags` 에 글로 있다:
  `{"field": "ra_tags", "op": "contains", "value": "부품: P-1234"}`.
- **기간 · 부서로 세기** — `objects_summary("ra_report", group_by="properties.report_date",
  grain="month")`, `group_by="properties.ra_workspace"`. 목록을 받아 세지 않는다.

### 전할 때

- **출처를 붙인다** — 제목 · 보고일 · 작성 부서와 `url`. 요약은 요약이라고 말한다.
- **본문에 섞인 첨부 파일 이름을 내용으로 옮기지 않는다** — 「결과.xlsx」 가 보인다고 그 결과를
  읽은 것이 아니다. 첨부의 내용은 원문(`url`)에서 본다.
- **「원본에서 내려감」 이면 그렇게 말한다.** RA 에서 삭제 · 게시 취소 · 발행 취소 · 범위 밖 이동 ·
  권한 변경 중 무엇인지는 이 쌍둥이가 모른다 — 「원본에서 볼 수 없게 된 보고서(그날 확인)」 로
  옮기고, 사유를 짓지 않는다. 지금 유효한 결론인지는 사람에게 확인을 권한다.
- **여기 있는 것은 고른 조직과 그 하위의 조직 게시판 보고서뿐이다** — 게시된 것 전부(기본)이거나
  발행본만이다. 줄의 `phase` 가 「검토 중」 이면 게시됐지만 발행 전이라 내용이 더 바뀔 수 있다고 함께
  말한다. 「그런 보고서는 없다」 고 하기 전에 그 범위를 함께 말한다 — 다른 조직 · 개인 공간 · 작성
  중인 것은 들어오지 않는다.
- 보고서는 RA 가 정본이다 — **RA 가 채우는 칸(위 표 전부와 `ref_<타입>`)에 쓰지 않는다.** 액세스
  토큰으로 고친 칸은 「사람이 고친 칸」 보호를 받지 않아 **다음 동기화(늦어도 하루 한 번 전량 대조)가
  RA 값으로 덮는다** — 태그를 보태도 사라진다. 틀린 곳은 RA 에서 고치도록 사람에게 알린다.

<!--@ platforms -->
## 같은 도구를 가진 플랫폼이 여럿일 때 — 어디에 물을까

Standard Platform 으로 띄운 플랫폼(허브 · 쌍둥이 · 그룹마다의 데이터 허브)은 **도구 이름과
설명이 전부 같다.** 클라이언트는 서버 이름(slug)으로 갈라 부르지만, 어느 서버에 물을지는 네가
고른다.

- **소개를 먼저 읽는다** — 접속 때 안내문 첫머리, `whoami` 의 `platform`, `get_guide()` 의
  `platform`. 두 겹이다: **사람이 쓴 소개**(`summary` 무엇을 하러 오는 곳인가 · `notes` 정본은
  어디인가 — 쓴 날에 멈춘다)와 **지금 담긴 것**(`facts` — 기록 · 축과 건수, 들어오는 곳, 정본이
  바깥인 타입, 지표, 켠 확장과 그 하는 일. 접속 · 조회 때 센다). 사람이 쓴 뒤 달라진 것은
  `stale`(안내문의 ⚠ — 타입 · 데이터 소스 · 정본 · 확장이 생기거나 없어짐) —
  엇갈리면 지금 담긴 것을 믿는다.
- **대상이 있는지 먼저 본다** — 그 타입이 이 플랫폼에 있는지 `ontology_schema`(타입을 모르면
  `search`)로. 없으면 다른 플랫폼의 소개를 본다.
- **0건은 「이 플랫폼에는 없다」** 다 — 다른 플랫폼에 있을 수 있다. 어느 플랫폼에서 찾았는지
  (못 찾았는지) 답에 함께 말한다.
- **같은 코어 타입이 여럿에 있으면 정본에** — 허브에서 받은 타입(`managed_by`)은 받는 쪽에서
  고치지 못하고 받는 시점만큼 늦다. 최신 · 정본이 필요하면 소개가 말하는 정본에 묻는다. 기록
  (보고서 · 서비스 건)은 그 기록을 가진 플랫폼에.
- **쓰기는 어느 플랫폼인지 사람에게 말한다** — 미리 보기에 플랫폼 이름을 함께 보인다.
- 답에 출처를 붙인다 — 「CAE 그룹 Datahub 의 보고서 기록에서」.

### 플랫폼을 넘는 물음 — 「PLM 의 이 부품이 MES 에서는 어떤가」

한 질의가 두 플랫폼을 함께 보지는 않는다 — **플랫폼마다 따로 묻고 네가 잇는다.** 잇는 열쇠는
**코어 key**(객체의 `key`)다. 허브에서 받은 타입(`managed_by`)은 받는 쪽에도 같은 key 로 온다.

1. **한쪽에서 대상을 정한다** — 그 플랫폼의 `object_resolve` · `objects_list` 로. 그 id 는 **그
   플랫폼 안에서만** 쓴다(다른 DB 다 — 다른 플랫폼의 도구에 넘기지 않는다).
2. **다른 쪽에서는 key 로 다시 찾는다** — 앞에서 얻은 key 들을 `objects_resolve_many(type_slug,
   names=[key …])` 로 한 번에(식별자를 먼저 맞춘다). **이름으로 짝짓지 않는다** — 시스템마다 표기가
   다르다(「말의 자리」 — 다른 이름은 SP 의 별칭이 잇는다, `object_get` 의 `aliases` · `external_ids`).
3. **한쪽에만 있는 key 는 「한쪽에만 있다」 고 말한다** — 0 으로 채워 합치거나 빼지 않는다. 받은
   타입이 아직 안 받아졌을 수도 있다(아래 4).
4. **각 쪽 자료가 언제까지인지 함께 말한다** — 목록 · 통계의 `freshness`(그 타입에 넣는 원천마다
   마지막 성공), 지표의 `data_through`. 받은 쪽은 받는 시점만큼 늦다 — 두 쪽 수가 다르면 그것부터
   의심한다. **객체 하나의 값을 견줄 때는 그 객체의 `external_seen_at`**(`object_get` · `objects_list`
   — {원천: 그 원천이 이 객체를 마지막으로 보낸 때}, `external_ids` 와 같은 키)을 붙인다: 「MES 의
   등급 B(허브에서 12/6 09:00 에 받은 값) · 허브의 등급 A」. 원천의 마지막 성공보다 오래된 객체는
   그 원천이 더는 안 보내는 것일 수 있다. `null` 은 모른다(0.4.118 전에 받고 그 뒤로 안 받음). 묶음
   (`hub_pull` · datarelay)으로 받은 객체는 `external_ids` 가 없다 — 받은 때는 `object_history` 의
   `run.at` 이다.
5. **견줄 때는 같은 기준인지 본다** — 기간 · 범위(부서) · 정의(같은 이름의 타입 · 지표라도 플랫폼마다
   다를 수 있다 — `ontology_schema` · `metric_list`). 답에는 출처를 둘 다 붙인다 — 「PLM 허브의 부품
   기준(11/8 까지), 품질 Datahub 의 시장 서비스 기록에서(9/30 까지)」.

### HWAX 게이트웨이를 거칠 때 — 도구 이름 앞의 `<id>_`

사람이 HWAX 포털의 게이트웨이(`/mcp-gw/mcp`)로 붙었으면 이 플랫폼의 도구는 이름 앞에 **플랫폼 id**가
붙어 보인다 — `jajuverify_objects_list` · `failuretrace_objects_list`(같은 틀의 플랫폼이 둘 이상이면 전부,
하나뿐이어도 다른 앱과 겹치는 `search` 같은 것은). 이 안내서는 도구 이름을 접두어 없이 적는다.

- **접두어가 곧 어느 플랫폼인가다** — 한 일은 같은 접두어의 도구끼리 잇는다. `jajuverify_object_resolve`
  로 찾은 id 를 `failuretrace_object_get` 에 주지 않는다(다른 DB 다).
- 게이트웨이는 **그 사람 명의**로 부른다 — 권한 · 부서 · 이력이 그 사람이다(이력의 토큰 이름은
  「HWAX 게이트웨이(gateway)」).
- `… → HTTP 401` 로 실패하면 게이트웨이가 토큰을 새로 받아 한 번 다시 부른다. 그래도 거절되면 문구가
  까닭을 말한다(이 플랫폼에 승인된 계정이 없다 · 승인 대기 · 정지) — 그대로 사람에게 전한다. 처음 보는
  사람은 포털에서 이 플랫폼의 타일을 한 번 열면 가입 신청이 된다.
- 지우기 · 되돌리기 · 덮어쓰기 도구(`objects_delete` · `bundle_undo` · `job_apply` …)는 게이트웨이의 범용
  실행기(`invoke_tool`)로는 막혀 있다 — 사람에게 미리 보기를 보이고, 그 도구를 이름으로 부른다.

### 자기소개 고치기 — 시스템 관리자, **바뀔 때마다**

한 번 쓰고 끝나는 글이 아니다. 타입 · 데이터 소스 · 확장이 생기거나 없어지면 `stale` 이 차고, 시스템
관리자의 홈 「남은 일」 과 서버 화면에 뜬다 — 그때 다시 본다.

1. `platform_profile()` — 사람이 쓴 소개 · 지금 담긴 것(`facts`) · 달라진 것(`stale`).
2. `summary`(300자 — 무엇을 하러 오는 곳인가)와 `notes`(2,000자 — 정본은 어디인가, 무엇은 여기
   없나)를 고친다. **건수처럼 지금 담긴 것에 이미 있는 것은 옮겨 적지 않는다** — 사람의 글은 뜻을
   쓴다.
3. `platform_profile_update(summary=, notes=)` 미리 보기(다른 에이전트가 볼 안내문 첫머리까지)를
   사람에게 보이고, 확인을 받아 `apply=true`. 글을 안 바꾸고 저장만 해도 「지금 것을 보고 썼다」 가
   남아 `stale` 이 비워진다. 화면에서는 서버 › AI 활용 › 플랫폼 자기소개에서 고친다.
   미리 보기의 `warnings` 는 **지시처럼 읽히는 자리**다 — 쓰는 도구 이름 · `apply=true` · 주소.
   자기소개는 모든 에이전트의 안내문 첫머리에 실리므로, 그런 말은 빼고 뜻만 남긴다.

- **로그인 없이 읽힌다**(사람이 쓴 소개만 — 지금 담긴 것은 로그인한 사람에게만) — 토큰 · 내부
  주소 · 사람 이름을 적지 않는다.
- 사실에 없는 것을 지어 쓰지 않는다. 저장하면 새 접속부터 실린다(1분 안).

<!--@ modeling -->
## 모델링 규약 v0 — 무엇을 무엇으로 만드나

원천(엑셀 · PPT · PDF · Word)을 정제해 넣기 전에 읽는다. 절차(실행 폴더 · 검증 · 미리 보기 ·
적용)는 `pipeline/AGENTS.md`, 이 절은 **판단의 기준**이다. **판단이 서지 않으면 만들지 말고
`unresolved.json` 에 적는다** — 틀린 정의는 그 아래 쌓인 데이터를 전부 흔든다.

### 0. 질문에서 시작한다

그룹이 실제로 받는 질문(`pipeline/templates/파일럿-그룹-정리.md` 2장)에 답하는 데 필요한 것만
만든다. 질문에 안 쓰이는 칸은 만들지 않는다 — 안 쓰는 칸은 비어 가고, 빈 칸은 품질 화면을 채운다.
타입 · 속성 · 관계를 하나 더할 때마다 **「이것이 몇 번 질문에 답하나」** 를 `bundle.json` 의
`notes` 에 적는다.

### 1. 코어를 먼저 쓰고, 그룹은 확장만 한다

코어는 **모든 플랫폼이 함께 쓰는 정의**다. 복사본끼리 잇고 합치는 자리가 여기다. 둘로 나뉜다.

**PLM 기준정보** — `pipeline/core/plm-core.json`. **허브가 PLM 에서 받아 쌍둥이에 내려준다.**
쌍둥이에서는 **받기만 한다** — 이 타입에 객체를 만들거나 값을 고치거나 속성을 더하지 않는다.
허브의 사내 확장 정의가 고를 값(과제상태 · 지역 등)을 채운다. 받는 플랫폼에서 이 타입은
**허브 관리**(`managed_by: hub`)라 만들기 · 고치기 · 파일로 넣기 · 정의 고치기가 막힌다(409 —
「허브가 관리하는」). 틀린 것은 허브에서 고친 뒤 받는다. 이 설치의 관계로 **가리키는 것**은 된다.

| 타입 | 무엇 | 식별자 |
| --- | --- | --- |
| `plm_project` 프로젝트 | PLM 프로젝트 — 과제를 여럿 가진다 | 프로젝트명(코드가 있으면 코드) |
| `plm_task` 과제 | PLM 과제 — 개발모델을 여럿 가진다 | 과제코드 |
| `plm_model` 개발모델 | PLM 개발모델 — 이름을 해석한 칸(기본 모델코드 · 지역 · 모델 리비전 · 사업자) | 개발모델명 원문 |
| `plm_test_site` 시험 주체 | 지역에 고정된 시험 실행 주체 | 코드 |

관계: `plm_derived_from` 원 모델(파생 → 기본 모델, PLM 원천이 채운다).

**업무 공통** — `pipeline/core/work-core.json`. 그룹의 일이 PLM 과제에 붙는 자리.

| 타입 | 무엇 | 식별자 |
| --- | --- | --- |
| `work` 업무 | 기간 없이 반복되는 일 — 그룹이 「하는 일」 | 정규화한 이름 |
| `document` 문서 | 보고서 · 회의록 · 발표자료 · 기준서 한 건 | 문서번호, 없으면 `doc-<sha256 앞 12자>` |
| `person` 사람 | 업무 · 문서에 나오는 사람(계정이 없어도) | 사번, 없으면 정규화한 이름 |
| `organization` 기관 | 바깥 회사 · 기관(고객 · 협력사 · 공급사) | 정규화한 이름 |
| `equipment` 설비 · 장비 | 물리적 설비 · 계측기 | 자산번호, 없으면 정규화한 이름 |
| `software` 소프트웨어 | 업무에 쓰는 소프트웨어 · 시스템 | 정규화한 이름 |
| `topic` 기술 분야 | 과제 · 문서 · 설비를 가로지르는 분류(나무) | 정규화한 이름 |
| `dept` 부서 | 조직도(원 표를 비춘다) | — |

부서 밖의 일곱은 **식별자 필수**(`key_policy: required`)다 — 다시 돌려도 같은 식별자로 같은 객체를 찾는다.

관계: `part_of` 상위(같은 타입끼리 나무) · `dept_in_charge` 담당 부서 · `responsible` 담당자 ·
`participates` 참여 과제 · `produces` 산출 문서 · `evidence` **근거 문서**(어느 타입에서나) · `uses`
사용 · `involves_org` 관계 기관 · `affiliated` 소속 · `about` 기술 분야. 과제 쪽 끝은 `plm_task` 다.

- **기간과 목표가 있는 일은 먼저 PLM 과제인지 본다.** 그렇다면 새 「과제」 타입을 만들지 않는다 —
  그룹의 일(해석 의뢰 · 시험 한 건)은 그룹 타입으로 만들고 **참조 칸으로 `plm_task` · `plm_model` 을
  가리킨다.** 「해석 보고서」 는 문서 + 문서 종류(보고서) + `produces`.
- PLM 식별자(과제코드 · 개발모델명)는 **원문 그대로** 적는다. 줄여 쓴 것은 허브의 것과 대조해 맞춘
  뒤에만 잇는다 — 조사(`source_profile` 의 코어 대조)가 비율을 보여 주고, 표를 옮길 때는 그 참조 칸에
  `match` 를 붙인다(그대로 · 대소문자만 다름 · 앞부분이 하나뿐인 것만 잇고, 못 맞춘 것은 비워 넣고
  보고서에 남긴다 — `pipeline_guide("table")`).
- 그룹 전용 타입 slug 는 **`<그룹코드>_`** 로 시작한다(`cae_load_case`). 코어의 slug · 속성 키 ·
  고를 값의 뜻은 바꾸지 않는다.
- **업무 공통** 타입에 그룹이 속성을 **더하는** 것은 된다. 그 속성 키도 `<그룹코드>_` 로 시작한다.
  **PLM 기준정보 타입에는 더하지 않는다** — 그룹이 적을 것은 그룹 타입에.

### 2. 무엇을 무엇으로 — 판단 표

| 원천에서 보이는 것 | 만드는 것 |
| --- | --- |
| 그것에 대해 적을 것이 있다(담당자 · 위치 · 버전), 여러 곳에서 가리킨다 | **타입** |
| 몇 가지로 정해진 말이고 그것에 대해 적을 것이 없다(단계 · 종류 · 등급) | **고를 값**(`enum`) — 새 값이 오면 정의를 고친다. 그게 맞는 비용이다 |
| 정해지지 않은 말 | 글자(`text`) · 긴 글(`text_long`) |
| 여러 그룹 · 타입이 **같은 개념**을 따로 갖는다(설비 · 부품 …) — 같은 칸을 따로 적으면 키 · 종류가 갈린다 | **인터페이스** — 공통 속성을 한 번 적고 타입이 구현한다(같은 키 · 같은 모양). 「A 는 B 의 일종」 도 이것이다 |
| 다른 타입의 것을 가리킨다 — **관계**다. 상대가 늘 **하나**이고 연결에 근거 · 수치가 안 붙으면 | **칸에 저장한다** — 참조 칸(`object_ref`), 역방향 이름(`inverse_label`)을 적는다. 개발모델의 과제, 소프트웨어의 개발사 |
| 다른 타입의 것을 가리키는데 여럿과 잇거나, 연결에 뜻 · 근거 · 수치가 붙는다 | **줄로 저장한다** — 관계 종류(`relation_types`). 참여 · 근거 문서 · BOM(수량) |
| 표의 두 열이 **함께** 유일하고 서로 N:M 이며, 두 열이 각각 다른 원천 · 타입의 키를 가리킨다(BOM · 참여 표 — 정제 키트 `source_links` 의 「잇는 표 → 관계 후보」) | **타입을 만들지 않는다** — 관계 종류 하나와 나머지 열을 선의 칸으로(수량이면 `quantity_key`). 행마다 객체로 넣으면 「이 부품이 든 모델」 이 행 객체를 한 번 더 거치고, 그래프가 행 객체로 찬다. 한 끝이 어느 키에도 안 맞으면(「확인 필요」) 그 끝이 가리키는 원천부터 찾는다 |
| 같은 종류의 값을 여럿 갖고 값마다 적을 것이 없다 | **여러 값**(`multi: true`) — 기관 종류 |
| 숫자 · 날짜 | `number`(단위 `unit`) · `date` — 글자로 넣으면 범위 조건 · 통계가 안 된다 |
| 계산으로 나오는 값(합계 · 경과일 · 건수) | **만들지 않는다** — 원천이 바뀌면 틀린다. 통계 · 롤업이 센다 |

**참조 칸과 관계 종류는 둘 다 관계다 — 저장 자리만 다르다.** 그래프 · 관련 객체 · 트리 · 스키마
(`reference_edges`)는 둘을 한 목록으로 보이고, 조건 · 통계에서는 `ref.<칸>` · `out.<관계>` 로 같은
「이어진 칸」 이다. **같은 사실을 두 곳에 두지 않는다** — 칸에도 줄에도 두면 어긋나고, 조건
고르개에 같은 이름(「개발사 › 국가」)이 두 번 선다.

### 3. 식별자(`key`) — 다시 돌려도 같은 값

식별자가 흔들리면 다시 넣을 때 **같은 것이 둘이 된다.** 순서대로:

1. **원천이 쓰는 번호** — 과제번호 · 문서번호 · 자산번호 · 사번. 앞뒤 공백을 떼고 대문자로 통일.
2. 없으면 **정규화한 이름** — 소문자, 공백 · 특수문자는 `-`, 회사 접미사(주식회사 · (주) · Inc. ·
   Ltd. · Co.)는 뗀다. `ANSYS, Inc.` → `ansys`.
3. 이름이 겹칠 수 있으면 구분자를 붙인다 — `<이름>-<부서|연도|위치>`.
4. 문서는 번호가 없으면 `doc-<원본 파일 내용 sha256 앞 12자>`. **파일 이름은 쓰지 않는다**(바뀐다).
   고친 판은 새 문서다 — 이전 판의 key 를 `_note` 에 적는다.

**쓰지 않는 것:** 행 번호 · 가져온 날짜 · 난수(uuid) · 시트 이름.

### 4. 이름 · slug

- `label` 은 사람이 부르는 이름 그대로(한글 가능). 약칭 · 다른 표기는 `aliases`(`;` 로).
- 타입 slug · 속성 key 는 **영어 소문자 snake_case, 단수**(`project`, `start_on`). 날짜는 `_on`,
  일시는 `_at`, 원문 그대로 옮긴 글자는 `_text`.
- 고를 값은 사람이 읽는 말(`진행`, `완료`) — 원천이 코드값(`P`, `C`)이면 대응을 속성 `help` 에.

**말의 자리(ADR 0063) — 시스템마다 다른 코드 · 이름은 SP 의 별칭이 정본이다.**

| 가리키는 것 | 둘 자리 |
| --- | --- |
| 객체 하나(다른 이름 · 약칭 · 원천 코드 — PLM 의 `SM-S931`, MES 의 `S25 기본`) | 그 객체의 `aliases`(원천 코드는 그 원천의 별칭) — 넣을 때 함께 싣는다 |
| 정의 하나(타입 · 칸 · 지표를 부르는 다른 말 · 약어 — 「CS 건」 · 「필드 클레임」) | 그 정의의 설명(칸은 `help`) **첫 줄을 `다른 이름: A · B`** 로 — 통합 검색 `search` 의 `definitions` 가 그 줄로 찾는다(ADR 0114). 뜻 설명은 둘째 줄부터 |
| 고를 값의 원천 코드(`P` → `진행`) | 속성 `help` + 대응 파일의 `map` |
| 답하는 방식의 약속 | `notes` |

**약어 · 약칭은 문서가 밝힌 것만(ADR 0115).** 「시장 불량률(FFR)」 · 「FFR(Field Failure Rate)」 ·
「○○ 개선 과제(이하 ‘본 과제’)」 · 「약칭: 품회」 처럼 **문서가 스스로 적은 꼴**만 다른 이름으로
받는다. 객체의 별칭이면 `{"value": "FFR", "source": "<문서 이름>", "note": "<원문 인용>"}` —
`note` 는 200자 안의 원문 한 줄이라 검수하는 사람이 원문을 열지 않아도 된다. 정의를 가리키면
위 표대로 설명 첫 줄 `다른 이름:` 에. **짐작한 약어**(「FR 은 아마 불량률」 · 문서에 풀이가
없는 약어)는 넣지 않고 `unresolved.json` 으로 — 「무엇을 가리키는지 사람이 정해 달라」 로.
키트의 `docx` 는 이런 꼴을 `terms`(말 · 풀이 · 줄 · 인용) 후보로 꺼낸다 — 후보일 뿐, 가리키는
것이 객체인지 · 정의인지 · 없거나 여럿인지는 AI 가 문서를 보고 그룹 정리의 「3-1 우리끼리 쓰는
말 · 약어」 와 판단표에 적는다.
| 여럿을 가리키거나 아무것도 안 가리키는 말 | 정하지 않는다 — 사람에게 묻는다 |

대응 파일의 `dictionaries` · `map` · 중계(datarelay)의 사전은 변환의 입력이지 정본이 아니다 — 객체를 가리키는 짝은
별칭으로 올린다. 기계가 정한 짝(규칙 · AI 판정)은 확인 전 별칭(검수 대기)으로만 올린다.

### 5. 원천별 절차

#### 엑셀 · CSV — 구조가 있다

- 시트마다 **「한 행이 무엇인가」** 부터 정한다. 한 행에 여러 타입이 섞여 있으면(과제 + 담당자
  이름 + 고객사) 나눈다 — 과제 행, 사람 행, 기관 행, 그리고 담당자 · 관계 기관 관계.
- **열 → 속성 대응을 표로** `bundle.json` 의 `notes` 에 남긴다. 병합 셀 · 소계 행 · 빈 행은 버리고
  그 사실을 `notes` 에.
- 값 정리(날짜 형식 · 단위 · 공백 · 코드값)는 **규칙으로** — 스크립트로 두고 매번 같은 결과를 낸다.
  AI 가 행마다 판단하지 않는다. 판단이 필요한 행만 `unresolved.json` 으로.
- `_source`: `{"file", "sheet", "row"}`. 규칙으로 옮긴 값의 `_confidence` 는 1.

#### PPT · PDF · Word — 구조가 없다

- **문서 자체를 `document` 객체로 넣는다.** 뽑아낸 사실(과제 · 사람 · 설비 · 기관)은 그 문서와
  **`evidence`(근거 문서)** 로 잇는다 — 사실이 어디서 왔는지가 플랫폼 안에 남는다.
- 먼저 텍스트로 바꾼다. PDF 는 AI 가 바로 읽는다. PPT · Word 는 마크다운으로 바꾸되
  **슬라이드 · 쪽 번호를 보존**한다(`markitdown` 등).
- **표지 · 머리글 · 결재란을 먼저 본다** — 과제번호 · 날짜 · 작성자가 가장 믿을 만한 자리다.
- `_source`: `{"file", "page" | "slide", "quote"}` — **`quote` 는 원문 그대로 한두 문장.** 검토하는
  사람이 원문을 열지 않아도 된다.
- `_confidence`: 원문에 그대로 적힌 것 0.9 이상 · 표 · 그림에서 읽은 것 0.7~0.9 · 문맥으로 추론한 것
  0.7 미만 — **0.7 미만은 넣지 않고 `unresolved.json` 으로.**
- 한 문서만의 결론 · 수치는 속성으로 옮기지 않는다(문서마다 다르다). 옮기는 것은 **여러 문서에
  걸쳐 묻는 것**(과제번호 · 설비 · 기술 분야 · 기관)뿐 — 나머지는 문서의 `description` 에 한 문단.

### 6. 넣기 전에 이미 있는지 찾는다

- `objects_list(q=...)`(별칭까지 찾는다)로 먼저 본다. 있으면 **그 key 를 쓴다** — 새로 만들지 않는다.
- 같은 것의 다른 표기는 `aliases` 에 모으고, 그룹의 **동의어 사전**에도 적어 다음 실행이 쓴다 —
  동의어 사전은 따로 두지 않고 그룹 정리(`파일럿-그룹-정리.md`)의 **「3-1 우리끼리 쓰는 말 · 약어」**
  표다(말 · 뜻 한 줄 · 나오는 질문 번호 · 출처 문서). 한 곳에 모아야 다음 사람이 같은 말을 다시
  묻지 않는다.
- 비슷한데 같은지 모르겠으면 `unresolved.json`.

### 7. 부서 · 시간 · 상태

- `workspace_slug` 는 **그 데이터를 책임지는 부서**. 모르면 `unresolved.json` — 전역으로 넣지 않는다.
- 기간이 있는 것은 `start_on` · `end_on`. 「그 해의 것」 으로 묻는 타입이면 `temporal_kind` 를
  온톨로지 담당이 정한다.
- 원천에서 사라진 것은 지우지 않는다 — `status: deprecated`.
- **상태는 둘이다**(`active` · `deprecated`). 「아직 정본이 아니다」 를 말해야 할 때(표준어 제안,
  빈 분류의 승격 후보) 세 번째 상태를 만들지 말고 **그 타입의 속성**으로 둔다 —
  `enum` 칸 하나(`검토 상태`: 제안 · 확정 · 보류)면 목록 · 조건 · 통계가 전부 그것으로 걸린다.
  상태 값을 늘리면 코어 API 의 약속(`status: active · deprecated`)이 바뀌어, 그것을 읽는
  바깥 시스템이 모르는 값을 만난다 — **한 설치의 편의로 남의 코드를 깨는 일**이다.
  제안한 이름 자체는 별칭으로 두고 **검수 대기**로 남긴다(사람이 확인하면 정본이 된다).

### 8. 하지 않는 것

- 세 걸음 연결을 전제로 설계하지 않는다 — 조건 · 통계의 고르개는 두 걸음까지다. 세 걸음 물음이 자주
  나오면 칸이 하나 빠진 것이다.
- 원문 전체 · 첨부 내용을 속성에 넣지 않는다.
- 개인정보 · 계약 금액 · 고객 기밀은 템플릿 6장(민감한 것)을 먼저 본다.
- 정의를 지우거나 slug 를 바꾸지 않는다 — 가져오기는 더하고 고치기만 한다.

<!--@ metrics -->
## 지표 — 기록을 미리 세어 둔 값

서비스 기록은 한 타입에 수백만 건이고, 사람이 묻는 것은 「판매월 코호트의 누적 인입률」 「생산월 x
공장별 증상 건수」 「부품 교체 집중도」 처럼 **분모가 있고 시간이 있는** 물음이다. 지표는 그것을
밤마다(그리고 적재 뒤에) 세어 둔 것이다 — **계산은 플랫폼이 하고, 너는 읽고 해석한다.**
`objects_list` 로 원시 행을 받아 직접 세지 않는다 — 쪽 상한에서 틀리고 토큰이 터진다.

**순서.**

1. `metric_list()` — 세어 둔 지표가 있나. `dims[]` 가 묶을 수 있는 기준, `grain` 이 기간 단위,
   `denominator` 가 있으면 비율이 나온다. `broken` 이 있으면 그 지표는 지금 안 센다 — 사용자에게
   알린다. `checked` 는 사람이 그 정의(분모 · 거르기)를 확인했나 — 같은 이름의 지표가 여럿이면
   `checked` 인 것을 먼저 쓰고, `changed`(확인한 뒤 정의가 바뀜)면 답에 그렇게 적는다.
   `metric_query` 의 답(맨 위 `checked`)에도 같은 것이 온다.
2. `metric_query(slug, shape=, dims=, by=, filters=, …)` —
   - `table`: 기준별 셀. `by=["period"]` 면 기간별, `by=["cohort"]` 면 코호트별.
   - `series`: 기간순 추이 — 빈 기간은 0, `prev` 전기, `yoy` 전년 동기. `split` 으로 선 나누기.
   - `cohort`: 코호트 x 경과 행렬. `cumulative=true` 면 경과순 누적(분자만 누적 ÷ 분모).
   `filters` 는 `{기준 이름: 값}` — 값은 응답의 `dims` 값(참조는 id). 사람이 이름으로 말하면
   `object_resolve` 로 id 를 먼저 푼다.
   - `dim_values`: 기준 하나(`dims=[이름]`)의 값 · 이름 · 건수 — `filters` 에 넣을 값을 찾을 때
     (`search` 로 이름 거르기).
3. 지표가 없으면 `objects_summary`(기준 하나 · 세부 기준 하나 · 그때그때 센다)로 되는 물음인지
   보고, 그래도 안 되면 `metric_define(apply=false)` 로 **정의를 제안**한다 — 계획(오류 · 경고 ·
   어림한 셀 수)을 사람에게 보여 주고, 저장은 사람이 판단한 뒤 `apply=true`. **시스템 관리자만.**
   `interval_hours` 는 타이머 주기 — `0` 손으로만 · 1 ~ 23 그 시간마다 · `24` 매일 밤 · `48` …
   N일마다 밤. 고칠 때 비우면 그대로 둔다.

**언제 셌나 · 어떻게 셌나.** 타이머 · 적재 뒤의 계산은 **되면 바뀐 기간만** 다시 센다 — 정의를
바꾼 뒤 첫 계산 · 일주일마다 · 다른 객체 너머(참조 · 관계)가 바뀌었을 때 · 감사 없이 바뀐
기록이 있을 때는 전부. `metric_runs(slug)` 가 실행마다 방식(`mode`) · 다시 센 기간(`periods`) ·
전부였으면 그 까닭(`note`) · 실패 이유를 준다. 값이 의심스러우면 `metric_recompute(slug)`(시스템
관리자 — 늘 전부 센다). 부서 홈에 추이 그림으로 올리는 것은 `metric_home`(그 부서 관리자).

**조건 비율(`measure="share"`)** — 같은 기록 중 조건에 맞는 몫. 셀의 `value` 가 조건 건수, `count` 가
전체, `ratio` 가 %(분모 지표 없이). 「몫이 다른가」 는 `groups`(어느 기준으로든 — 집단마다 분모를 스스로
든다), 튄 달은 `control`(p-관리도), 바뀐 때는 `changes`. 근거는 `drill`(셀의 전부)과 `value_drill`(조건에
맞는 것) 둘이다.

**규칙 기준 — 성격으로 분류한 뒤 그 구성비 추이(열 가지 물음 ⑧, ADR 0015).** 「성격(제품결함 · NTF ·
고객과실 · SW)으로 나눠 그 몫이 어떻게 바뀌나」 는 통계가 아니라 **분류**다 — 진단 · 조치 코드 · 교체 부품
같은 칸을 보고 사람이 정한 규칙으로 붙인다. **네가 기록을 받아 가르지 않는다**(같은 물음에 매번 다른 답,
200만 건을 토큰으로). 지표의 기준을 주소 대신 규칙으로 둔다:

```json
{"name": "nature", "label": "성격", "else": "기타",
 "rules": [
   {"label": "SW", "when": [{"field": "action", "op": "starts", "value": "SW"}]},
   {"label": "고객과실", "when": [{"field": "diag", "op": "in", "value": "C01|C02|C07"}]},
   {"label": "NTF", "when": [{"field": "parts", "op": "empty", "value": ""},
                             {"field": "action", "op": "eq", "value": "N00"}]},
   {"label": "제품결함", "when": [{"field": "parts", "op": "notempty", "value": ""}]}]}
```

- 기록마다 **위에서부터 처음 맞는 규칙**의 이름이 값이고, 아무것도 안 맞으면 `else`(「기타」). 차례가
  뜻이다 — 「SW 이면서 부품 교체」 는 SW. 조건은 `objects_list` 의 조건과 같은 모양 · 같은 연산(너머
  칸 `ref.model.series` 도). 규칙 스물 · 규칙마다 조건 열까지, 성격 이름은 규칙마다 다르다.
- **규칙은 사람이 정한다.** 칸 이름은 `ontology_schema` 로 확인하고, 코드표(어느 코드가 고객과실인가)는
  사람에게서 받는다 — 지어내지 않는다. `metric_define(apply=false)` 의 계획이 `rules[]` 로 규칙마다
  붙인 수(`won`) · 맞는 수(`matched`) · **막힌 규칙**(`blocked` — 앞 규칙이 다 가져가 한 건도 안 남음,
  `taken_by` 가 누가) · 기타의 수(`other_count`, 몫이 크면 경고)를 낸다. 그것을 사람에게 그대로
  보이고 차례 · 조건을 같이 고친다. 표본이면(`sampled`) 「표본에서」 를 붙인다.
- 읽기: 구성비 추이는 `metric_query(slug, shape="series", split="nature", composition=true)` — 점마다
  `composition`(그 기간의 몫, %, 기간마다 합 100). 표는 `shape="table", dims=["nature"],
  by=["period"], composition="nature"`. 「구성비가 바뀌었나」 는 `metric_analyze(recipe="pareto",
  options={"dim": "nature", "compare_from": …, "compare_to": …})`(수정 잔차), 「어느 성격이 늘고 있나」
  는 `recipe="changes", options={"by": "nature"}`. 구성비는 건수 · 합계의 몫이다 — 비율(분모로 나눈
  값)의 몫이 아니다.
- **규칙이 바뀌면 지난 기간도 새 규칙으로 다시 센다.** 「지난달과 왜 다르냐」 에는 `metric_runs` 의
  `rules`(그 계산이 쓴 **규칙 판** — 지문 · 저장한 때 · 사람)를 먼저 본다: 판이 바뀌었으면 규칙이
  바뀐 것이다.
- 건 보기는 정확하다 — 규칙 k 의 셀은 「규칙 k 의 조건 + 앞 규칙마다 제외 묶음(`nf<번호>.`)」, 기타는
  「모든 규칙의 제외 묶음」 이다(목록의 `total` 이 셀의 `count` 와 같다).

**옮길 때 빼먹지 않는 것.**

- `computed_at`(계산 시각) — 세어 둔 값이다. `stale` 이 true 면 세 주기가 지나도록 안 셌다.
- `source_through`(원천 최종 반영 기간) · `data_through`(그 지표의 최종 반영 기간) — 계산 시각이
  아니라 **자료**가 어디까지 왔나. `data_gap` 이 true 면 원천 최종 반영 기간 뒤로 한 기간보다 길게 기록이
  없다(닫힌 기간 하나 이상이 통째로 빔 — 일 단위는 5일 여유) — **미반영 구간**이다. 수집이 멈췄거나 아직
  안 넣은 것일 수 있어, 그 구간의 0건 · 감소를 결론으로 말하지 않는다(분모는 `denominator.source_through`
  · `data_gap`). `freshness`(수집 현황)가 어느 원천인지 말한다. 분석은 같은 내용이 `caveats` 의
  `data_gap` · `source_issue` 로도 온다.
- `url` — 같은 조건의 화면. 수와 `computed_at` 옆에 붙여 사람이 눌러 확인하게 한다. `link_missing`
  이 있으면 화면이 그 인자를 못 받아 그것 없이 열린다고 말한다.
- `closed` 가 false 인 기간은 아직 더 들어올 수 있다(`settle_days`). 「3월 인입률 0.8%」 라고
  말할 때 그 달이 닫혔는지 함께 말한다.
- `overlap` — 한 기록이 여러 셀에 든다(여러 값 기준 · 여럿과 이어진 걸음). 셀의 합이 기록
  수보다 크다.
- `unbucketed` — 시간 칸이 비었거나 못 읽어 기간이 없는 기록 수. `truncated` — 상한에서 잘렸다. 좁혀서 다시.
  코호트 행렬은 칸(코호트 x 경과)이 상한을 넘으면 **최근 코호트 · 앞쪽 경과만** 싣고 `trimmed` 를 준다 —
  `cohorts_total` x `ages_total` 이 자르기 전의 칸, `dropped_count` 가 싣지 않은 칸의 기록 수다. 「전부」 로
  말하지 않고, 앞선 코호트는 `cohort_to`(실은 첫 코호트) · `cohort_from` 으로 좁혀 다시 묻는다. 빈 칸을
  채우지 않고 셀만 보려면(아주 긴 경과의 셀 하나) `shape="table", by=["cohort", "age"]`.
  `dropped_count` 가 몇 건뿐이면 판매일 같은 코호트 날짜를 잘못 넣은 기록(1900-01-01)일 수 있다고 함께 말한다.
- `later_count` — 2100년부터의 기간(추이) · 코호트(행렬)에 든 기록 수로, 그리지 않았다. 「종료 없음」 을
  9999-12-31 로 적은 값이나 날짜 오타일 수 있다고 함께 말한다. 「끝 없이」 는 `period_to` 를 비운다(2100년
  뒤의 끝 — `period_to=9999-12-31` — 은 끝이 열린 것과 같다).
- 추이의 `trimmed` — 기간이 상한(1만 기간 — 일 단위 약 27년, 주 단위 약 192년)을 넘어 **최근 쪽만**
  그렸다(`truncated` 도 true). 자를 때는 마지막 기록 뒤의 빈 기간부터 자르므로 요청한 끝이 멀다고 기록이
  빠지지는 않는다. `shown_from` 이 그린 첫 기간, `dropped_count` 가 그 앞의 기록 수, `earliest` 가 그
  가운데 가장 이른 기간이다. 「○○부터만 그렸다 — 그 앞 기록 N건」 으로 옮기고, `earliest` 가 1970-01-01 ·
  1900-01-01 · 0001-01-01 같은 날이고 몇 건뿐이면 날짜를 모를 때 적은 값일 수 있다고 함께 말한다. 앞 기간은
  `period_to`(=`shown_from`) · `period_from` 으로 좁혀 다시 묻는다. 분석은 같은 내용이 `caveats` 의
  `earlier_excluded` 로 온다.
- `denominator.missing` — 분모가 없거나 0 이라 비율이 빈 셀 수. 분모의 기간이 아직 안 들어온
  것일 수 있다.
- 「그 수가 뭔데」 — 셀의 `drill.params` 를 `objects_list(type_slug=drill.type_slug, conditions=)`
  로. `f.<칸>.<연산>=<값>` 을 `{"field": "<칸>", "op": "<연산>", "value": "<값>"}` 로,
  `nf<번호>.<칸>.<연산>=<값>`(제외 묶음 — 규칙 기준의 「앞 규칙에 안 맞음」)은 거기에
  `"exclude": <번호>` 를, `fe<번호>.`(같은 관계 묶음 — 같은 선 하나, `nf<n>.fe<m>.` 이면 둘 다)는
  `"edge": <번호>` 를 붙여 풀고, `status=` · `year=` 는 그 인자로. `drill.partial` 이 비어
  있을 때 목록의 `total` 이 셀의 `count` 와 같다.

**분석 — 세어 둔 셀 위의 통계(ADR 0014).** 「B10 이 몇 달이냐」 「새 모델이 전작보다
나빠졌나」 같은 물음은 셀을 받아 직접 맞추지 않는다 — `metric_analyze(slug, recipe, options=)`.
같은 물음에 같은 방법 · 같은 답 · 같은 주의가 나와야 한다. `metric_list` 의 `analyses[]` 가 그
지표에 되는 레시피와 **안 되는 이유**를 말한다(안 되면 그 이유를 그대로 전한다).

| 물음 | recipe | 지표 모양 | options |
| --- | --- | --- | --- |
| 수명 · B10 | `life` | 판매월 코호트 + 분모 `time=cohort` | `model`(`auto`) · `max_age` |
| 새 모델이 전작보다 나빠졌나 | `sprt` | 위 + 분모 `on` 에 모델 기준 | `target`(값, 참조면 id) · `reference` 또는 `reference_via` |
| **어떤 증상이** 전작보다 빨리 늘고 있나 | `sprt` + `by` | 위 + 그 기준(증상) | 위 + `by`(증상 기준) · `top` |
| 새 모델이 전작의 **몇 배**인가 — 점추정과 95% 구간 · 시장마다 전부 | `ratio` | `sprt` 와 같다 | `sprt` 와 같다 — `target` · `reference` 또는 `reference_via` · `by`(값 **전부**, 상한 없음) |
| 관리도 — 튀는 달 · 공장 | `control` | 기간 또는 코호트(출고 K 기간 안) | `axis` · `window` · `split`(분모 짝에 있는 기준) · `baseline_to` |
| 계절을 빼고 언제 바뀌었나 | `changes` | 기간 또는 코호트 | `axis` · `window` |
| 계절을 빼면 **어떤 증상이** 늘고 있나 | `changes` + `by` | 위 + 그 기준(증상) | 위 + `by` · `top` |
| 몇 값에 몰렸나 · 구성비가 바뀌었나 | `pareto` | 기준이 있는 건수 · 합계 | `dim` · `top` · `by_period` · `compare_from` · `compare_to`(두 기간 비교) |
| 어떤 증상과 부품(원인)이 함께 나오나 · 증상 묶음 · 원인분산도 | `assoc` | 기준 둘(여러 값이어도) | `rows` · `cols` · `min_count` |
| SKU · 공장 · 기본 모델마다 비율이 다른가 | `groups` | 분모 `on` 에 그 기준(조건 비율이면 어느 기준이든) | `dim` · `axis` · `window` |
| 다뤄야 할 축 조합 중 무엇을 다뤘고 무엇이 비었나(제품 · 부품 · 메커니즘 · 해석법) | `coverage` | 축인 기준(참조 · 관계)이 둘 이상 | `levels` · `via`, 첫 기준은 `filters` |
| 이 값(메커니즘 「피로」 · 부품 「힌지」)은 어떤 모습인가 — 몇 건 · 추이 · 무엇과 함께 | `profile` | 그 값을 가진 기준이 있는 건수 지표 | `dim` · `value`(참조면 id) |
| 전작에서 나온 문제(부품 x 메커니즘)가 다음 모델에서 다시 나왔나 | `recurrence` | 축인 세대 기준(모델 — 전작으로 가는 칸 · 관계가 있는) + 서명 기준 | `generation` · `signature` · `via` |
| 이미 판 물량에서 앞으로 몇 건 · 얼마 | `forecast` | 수명과 같다(판매월 코호트 + 분모 `time=cohort`) | `horizon` · `warranty` · `cost` · `backtest` |
| 대책 적용 뒤에 만든 것부터 줄었나 | `cutin` | 기간 또는 코호트(건수 · 조건 비율) | `at`(적용일) · `axis` · `window` · `skip_first` · `effect`, 모델은 `filters` |
| 어떤 조건에서 다시 들어오나(90일 재인입) | `logit` | 방문 기준 `visit.repeat` + 요인 기준 | `factors`(값이 적은 기준 넷까지) · `min_count` |

옮길 때 규칙:

- **`caveats[]` 의 `message` 를 그대로.** `warn` 은 숫자보다 먼저 말한다.
- `method`(방법과 판) · `computed_at`(계산 시각) · `url`(같은 인자의 분석 화면)을 결론과 함께 —
  `link_missing` 이 있으면 화면은 그 인자 없이 열린다(그 결론과 다를 수 있다)고 말한다.
- 수명: `status="unreachable"` 인 B수명은 **값이 없다** — 「판매의 p 만 결국 고장 나 그 비율에
  이르지 않는다」 로 말한다. 필요하면 `conditional_age` 를 「결국 고장 나는 것들 중의 B10」 이라는
  이름으로. `extrapolated` 는 「관측 밖으로 늘려 읽은 값」, `observed` 는 관측 안. 고른 모형
  (`chosen` — 표준 · 결함)과 형상(β — 1 보다 크면 마모)을 함께.
- 순차 검정: `continue` 는 「아직 결론 없음」(문제없음이 아니다), `not_worse` 는 「ρ 배 나쁘지는
  않다」(같다가 아니다), `worse` 는 「ρ 배 쪽」. `decided_at` 과 표준화 비(`smr` — 관측 / 기대)의
  구간을 함께. 「아직」 이면
  `periods_to_*` 가 결론까지의 어림이다. `dispersion` 이 1 보다 크면 전작의 코호트끼리 포아송보다
  크게 흔들려 증거(LLR)를 그만큼 나눴다(`overdispersion` 주의 — 결론이 늦게 서고 구간이 넓다).
- **전작 대비 배율**(`ratio`, ADR 0082): 「몇 배」 는 **구간과 함께**(「1.8배, 95% 구간 1.3 ~ 2.5」).
  `ratio` 는 경과를 맞춘 배율(새 모델 건수 / 전작의 경과별 비율로 낸 기대 건수)이고 `crude` 는 경과를
  안 맞춘 대수당 건수의 비다 — 결론은 `ratio`, 둘이 크게 다르면 판매 시기(경과 구성) 차이 때문이라고
  말한다. `verdict` 는 `higher`(구간이 1 위) · `lower`(1 아래) · `unclear`(1 을 품는다 — **「같다」 가
  아니다**). `by` 의 값마다 따로 본 구간이라 165개를 늘어놓으면 몇 개는 우연히 1 을 벗어난다
  (`per_value_intervals`) — 표는 표로 옮기고, 하나를 결론으로 삼을 때는 그 주의를 함께. `new` 는 전작에
  없던 값(배율 없음). 시장이 분모 짝이면 대수는 그 시장의 판매 대수, 아니면(증상) 모델의 판매 대수다
  (`shared_exposure`).
- 관리도: 신호(넬슨 규칙 번호)는 「조사할 곳」 이지 원인이 아니다. 건수(`kind="c"`)로 그린
  관리도는 판매가 늘어도 신호처럼 보인다.
- 변화점: `provisional` 은 잠정 — 몇 기간 더 보고 판단한다. 비는 `ratio_ci` 와 함께.
- **값마다 훑기**(`by`) — 「어떤 증상이」 를 물으면 증상을 하나씩 거르며 여러 번 부르지 말고 `by` 로
  한 번에. 여럿을 함께 보느라 순차 검정은 값마다 유의수준을 α/K(`alpha_each`)로, 변화점은 벌점을
  2·ln K(`extra_penalty`)만큼 올렸다 — 작은 차이는 놓칠 수 있으니, 의심 가는 값은 `filters` 로 그 값만
  단건으로 다시 본다. 순차 검정의 `new` 는 「전작에 없던 증상」(기대 0 — 비가 없다). `shared_exposure`
  주의는 대수를 증상과 상관없이 같은 대수로 나눴다는 뜻이다. 줄은 「나쁨」 · 오른 것부터 서 있다.
- 위험 요인: 오즈비는 기준 수준(`reference`) 대비이고 「함께 나옴」 이지 원인이 아니다. `unstable`
  인 값은 오즈비를 말하지 않고, 「그 밖」 은 모은 값이다. `open_excluded` — 창이 안 닫힌 기록은 뺐다.
  `aliased` 면 요인끼리 겹쳐(어떤 값이 다른 요인의 몇 값에서만 나온다) 오즈비를 못 가른다 — 하나씩 본다.
- 연관: `pairs` 는 향상도 > 1 이고 BH q < 0.05 인 짝만이다(검정한 수는 `tested`). 향상도는 「a 의 기록에서
  b 가 나오는 몫이 전체의 몇 배」. 묶음(`clusters`)은 `silhouette` 이 작으면(`weak_clusters`) 참고로만.
  **원인분산도**(`dispersion`)는 증상마다 원인이 몇 개에 고르게 퍼진 것과 같은가(유효 원인 수
  `effective` = 1/Σ몫², 1 이면 하나에 몰림)와 가장 많은 원인(`top` · `top_share`) — 많이 갈린 증상부터.
  「원인이 여럿에 걸친 증상」 은 이것으로 말하고, 전체의 값(`overall_effective`)과 견준다.
- 두 기간 비교: `comparison.items` 의 `notable`(|수정 잔차| > 3)인 값만 「몫이 달라졌다」 고 말한다.
- 집단 비교: **줄인 비율(`shrunk`)로 순위를 말한다** — 그대로 비율(`rate`)은 대수가 작은 집단에서 우연으로
  크게 흔들린다(`shrinkage` 가 크면 그 집단은 거의 전체로 줄었다 — 「자료가 적어 말하기 이르다」).
  「다르다」 는 `flag`(q < 0.05)인 것만, 구간(`shrunk_low` ~ `shrunk_high`)과 함께. 먼저 이질성
  (`heterogeneity_p`)으로 「집단 사이에 우연보다 큰 차이가 있나」 를 말한다. SKU 로 묻는데 `dim` 이 분모 짝에
  없다고 거절되면 「SKU 별 판매 대수가 분모에 없다」 고 전한다 — 지어서 나누지 않는다. 집단은 모두
  계산에 든다(기록이 없는 집단도 대수가 있으면 0 건으로). `rows` 는 「다름」 을 전체와 먼 것부터,
  남으면 줄인 비율 높은 순이고, `other_groups` 는 계산에는 넣었으나 싣지 않은 수다(`groups` 가 전체 수,
  `flagged` 가 「다름」 전체 수 — 실은 줄보다 많을 수 있다).
- 커버리지: 기준 사이의 길은 온톨로지의 관계 · 참조 칸이다 — `via` 를 비우면 하나뿐인 길을 쓰고, 여럿이면
  거절하며 후보를 말한다(사람에게 어느 쪽인지 묻는다). `gaps` 는 위 조합은 다뤘는데 그 조합은 기록이 없는
  곳이다(`leaves` — 그 아래 끝 조합 수). **빈 칸은 「이 플랫폼에 기록이 없다」 이지 「검토하지 않았다」 가
  아니다**(다른 플랫폼 · 문서에 있을 수 있다). `extras`(기대 밖)는 온톨로지 관계가 빠졌거나 태그가 잘못
  붙은 곳이다. 근거는 `extras[].drill`.
- 한 장 요약: 「피로 — 보고 N건(전체의 몫), 요즘 추이, 함께 많이 나온 부품 · 해석법(향상도 — 전체에서보다
  몇 배 자주)」 으로 말한다. 향상도는 함께 나옴이지 원인이 아니고, `few` 주의가 있으면 흔들린다고 말한다.
  건수는 겹침을 포함할 수 있다(`overlap_counts`).
- 재발: 쌍마다 「전작 M1 의 서명 N 개 중 K 개가 M2 에서 다시 나왔다(재발률)」 와 다시 나온 서명(`items` —
  근거는 `drill`)을 말한다. 날짜 순서는 보지 않는다 — 「다시 나왔다」 는 두 세대 모두에 기록이 있다는 뜻이다.
  전작으로 가는 길(`way`)을 함께 말한다.
- 클레임 예측: 기간마다 `expected` 와 구간(`low` ~ `high` 95%, `low80` ~ `high80`)을 함께 말한다 —
  평균만 말하지 않는다. `backtest` 가 있으면 「6개월 전에 예측했다면 실제 N건, 예측 M건(구간 안 · 밖)」 을
  먼저 — `within` 이 false 면 예측을 조심하라고 말한다. 이미 판 물량만이다(앞으로 팔 것 · 리콜 · 캠페인은
  없다). 보증 기간(`warranty`)을 주면 `remaining` 이 보증 끝까지의 총량이다. 모델로 거르면 그 모델만.
- 전후 비교: **모델로 거른다**(`filters`) — 앞쪽은 그 모델의 첫 출고부터다. `decision` 의 `reduced` 는
  「적용일 뒤에 줄었다」 이지 「대책 때문에」 가 아니다(`association` 주의). `too_early` 는 효과 없음이
  아니다 — `more_subgroups`(결론까지 더 닫혀야 할 부분군)로 언제쯤인지 말한다. `pre_trend` 주의가 있으면
  「적용 전부터 이미 내려가고 있었다」 를 먼저 말하고, 출시 초기 때문이면 `skip_first` 로 다시 본다.
  비(`ratio`)는 구간(`ratio_low` ~ `ratio_high`)과 함께.
- 수명은 방문 기준(`visit.number`)이 있으면 `basis="first_visits"` 로 시리얼마다 첫 방문만 센다 —
  기록 수가 곧 고장 난 대수가 된다(`records_not_units` 주의가 사라진다).
- 근거는 지표 읽기와 같다 — `drill.params` → `objects_list` 의 `conditions`.
- 거절(422)은 「틀린 수를 낼 자리」 다: 셀이 상한에서 잘렸다(좁혀서 다시), 여러 값 기준을
  묶지도 거르지도 않았다(`filters` 로 하나를 고른다). 우회하지 않는다.

**경보 — 저장한 분석을 계산마다 다시(ADR 0016).** 사람이 화면의 분석 탭에서 「경보 저장」 을 누르면
그 분석(순차 검정 · 관리도 · 변화점)을 지표를 다시 셀 때마다 **그 사람의 눈으로** 돌려, 처음 보는
결론만 그 사람에게 알린다 — 순차 검정은 새로 선 「나쁨」, 관리도는 끝 부분군의 신호, 변화점은 끝
몇 기간 안의 것. `metric_alerts` 는 내 경보와 최근 발생을 읽고, 걸기 · 이름 · 끄기는 `metric_alert_save`(미리 보기 먼저 — 그 인자로 지금 분석을 돌려 보인다), 지우기는 `config_delete(kind="metric_alert")`. 발생의
`link` 인자를 `metric_analyze` 의 `options` · `filters` 로 옮기면 지금 셀로 다시 본다 — 발생은 그때의
결론이고 원인이 아니다. 사람에게는 발생의 `url`(그 분석 화면)을 `created_at` 과 함께 준다.

**저장한 분석 — 이름 붙인 인자(ADR 0118).** 대책 효과(전후 비교의 적용일 · 모델 거르기)나 클레임
예측의 보증 기간을 매번 다시 고르면, 같은 물음에 회의마다 다른 인자로 답하게 된다. 사람이 분석
탭에서 「분석 저장」 을 누르거나 `metric_analysis_save` 로 저장한 것이 `metric_list` 의
`saved_analyses[]`(`{id, name, recipe, options, filters, owner, workspace, problem}`)에 실린다 — 내
것과 내 부서와 함께 쓰는 것만. 사람이 그 이름으로 물으면 `metric_analyze(slug, saved=id)` 로 **그
인자 그대로** 돌린다(준 `options` · `filters` 는 위에 덮는다 — 「같은 분석을 이번 달로」). 결과는
저장된 것이 아니라 지금 셀에서 그 사람의 눈으로 다시 센 것이다. `problem` 이 있으면 지표 정의가
바뀌어 기준이 사라졌거나 그 분석이 이제 안 된다 — 돌리지 말고 그 까닭과 함께 사람에게 알린다
(주인에게는 정의가 바뀐 그때 알림이 한 번 갔다).

**저장한 분석의 다음 걸음(ADR 0119).**

- **남긴 결과 — 그때의 답.** 사람이 분석 탭에서 「결과 남기기」 를 누르면 서버가 그 인자로 **그때**
  세어 통째로 남긴다(메모와 함께). 「11월 대책 회의에서 본 효과는 얼마였나」 는
  `metric_analyze(slug, saved=id, kept="list")` → `kept=<결과 id>` 로 답하고, **지금 값이 아니라
  그때(`created_at`) 센 것**이라고 말한다. 지금과 견주려면 `kept` 없이 한 번 더 돌린다. 남긴 사람이
  보던 부서를 네가 다 보지 못하거나 열람 제한이 남긴 사람보다 더 걸리면 열리지 않는다(`hidden` 은
  그런 것의 수). **결과를 남기는 것은 사람이 화면에서** — 너는 읽기만 한다.
- **부서 홈.** 부서와 함께 쓰는 저장한 분석은 그 부서 관리자가 부서 홈에 올린다 — 뷰 · 지표와 한 줄에
  선다. `saved_analyses[].on_home` 이 그것이다.
- **경보로 잇기.** 순차 검정 · 관리도 · 변화점의 저장한 분석은 `metric_alert_save(saved=id, params=
  {경보만의 것})` 로 그 인자 그대로 경보를 건다 — 다른 인자를 바꾸면 거절된다. 저장한 분석을
  지워도 경보는 돈다.

**방문(재방문).** 같은 제품의 기록을 시리얼로 이어 보려면 정의에 `visits` 를 둔다 —
`{"key": "properties.<시리얼 칸>", "within_days": 90}`. 그러면 기준 주소 `visit.number`(차례 1 · 2 ·
3 · 4+)와 `visit.repeat`(그 뒤 90일 안에 다시 왔나 — 예 · 아니오 · 아직 열림)를 쓴다. 차례는 시간
칸의 날짜순, 거르기를 통과한 기록만으로 센다. 이 기준은 목록 조건으로 못 적어 건 보기에 「≈」 가
붙는다(`drill.partial`) — 그 셀의 「N건」 은 목록과 다를 수 있다고 말한다.

**머무는 기간(보증 중 대수).** 기록을 그 기간부터 N기간 동안 계속 세려면 정의에 `stay` 를 둔다 —
`{"periods": 24, "periods_from": "ref.country.warranty_months"}`. 그러면 기간마다의 값이 **최근 N기간의
합**이다. 판매 집계에 두면 「보증 중 대수」(국가마다 보증 기간이 다르면 `periods_from` 으로 그 칸을 —
비었으면 `periods`, 넘으면 `periods` 로 자른다), 36개월이면 「쓰이는 대수」. 계산 시점 뒤의 미래 기간은
안 만든다. 코호트 · 방문과는 함께 못 둔다. 읽기 머리의 `stay` 가 이것을 말한다 — 그 지표의 값을 「그
달에 생긴 수」 로 전하지 않는다. **접수월(기간 축) 물음 — 추이 · 계절 · 변화점 · 기간 비교 — 에 건수만
쓰면 판매가 쌓이는 만큼 늘어 변화점이 신모델 출시 때 선다**(실측). 이 지표를 분모로 둔
비율(`denominator.time="period"`)로 묻는다.

**정의할 때.** 시간 칸 · 코호트 칸은 **자기 타입의 날짜 칸**이어야 하고, 기준은 여덟까지, 분모의
`on` 은 양쪽에 같은 이름 · 같은 값 종류(같은 타입을 가리키는 참조, 같은 종류의 칸)여야 한다.
자유 글자 칸을 기준으로 두면 셀이 행 수만큼 나온다 — 계획의 경고를 그대로 전한다. 이름 붙인
기준의 주소는 `objects_summary` 의 `group_by` 와 같다(`ref.model.ref.base.series` 처럼 걸음 넷까지 — 끝은
칸 이름이다: SKU 의 기본 모델 참조 칸 자체는 `ref.model.base_model`, `ref.model.ref.base_model` 이 아니다).

**자주 세우는 셋 — 분모가 있는 비율.** 분모가 되는 집계 지표를 **먼저** 세우고(분모의 분모는
없다), 기록 지표가 `denominator` 로 그것을 부른다. 짝은 **기준 이름**으로 맞춘다 — 주소는 달라도
된다(기록은 SKU 를 거쳐 `ref.model.out.<SKU→기본 모델 관계>` 또는 `ref.model.<기본 모델 참조 칸>`, 판매
집계는 바로 `properties.base_model`). 사람의 말을 정의로 옮길 때 이 표를 따른다:

| 물음 | 분모 지표(먼저) | 기록 지표 | 읽기 |
| --- | --- | --- | --- |
| 판매월 코호트 누적 인입률 | 판매 집계 — `sum` 대수 · time 판매월(month) · 기준 `base_model` | `count` · time 접수일(month) · cohort 판매일(month) · 기준 `base_model`(+ 증상) · denominator `{"on": ["base_model"], "time": "cohort", "per": 100}` | `shape="cohort", cumulative=true` — 행의 `denominator` 가 그 달 판매 대수, 셀의 `ratio` 가 누적 인입률(%) |
| 생산월 x 공장 — 천 대당 | 생산 집계 — `sum` 대수 · time 생산월 · 기준 `base_model` · `factory` | `count` · time 접수일 · cohort 생산일 · 기준 `base_model` · `factory` · denominator `{"on": ["base_model", "factory"], "time": "cohort", "per": 1000}` | `shape="table", dims=["factory"], by=["cohort"]` |
| 보증 중 1,000대당 접수(접수월 추이 · 계절 · 변화점) | 판매 집계 — `sum` 대수 · time 판매월 · 기준 `base_model` · `country` · **`stay` `{"periods": 24, "periods_from": "ref.country.warranty_months"}`** | `count` · time 접수일(month) · 기준 `base_model` · `country`(+ 대분류 · 불량 코드) · 거르기 보증 내 · denominator `{"on": ["base_model", "country"], "time": "period", "per": 1000}` | `metric_analyze(recipe="changes", options={"axis": "period"})` · `shape="series"` |
| 부품 교체 집중도 | 판매 집계(위) | `count` · time 접수일(**quarter**) · 기준 `part`(교체 부품 — 여러 값 참조) · denominator `{"on": [], "time": null, "per": 1000}` | `shape="table", dims=["part"]` — **겹침**: 한 건이 부품 여럿이라 합이 건수보다 크다. 기본 모델 x 부품 x 월처럼 잘게 나누면 셀이 많다 — 계획의 어림(`estimated_cells`)이 상한(1,000만)에 가까우면 기간을 빼거나 거른다 |

- 분모 표(판매 · 생산)의 월은 날짜 칸이다 — 「2026-09」 처럼 연월만 적힌 값은 그 달 1일로 들어간다.
- 비율이 비면 `denominator.missing` — 분모 표에 그 달 · 그 기본 모델 줄이 없는 것이다. 지어내지
  않고 그렇게 말한다.
- 기준 하나에 값이 수천 가지면(기본 모델 2,000개 x 코호트 50개) 표 한 번이 상한(2만 셀)에서
  잘린다 — 기본 모델로 거르고(`filters`) 다시 묻는다. 분석(`metric_analyze`)은 계산하려고 20만
  셀까지 받는다 — 표로 셀을 받아 직접 계산하지 말고 분석으로 묻는다.

<!--@ slides -->
## 장표 — 여러 기록을 정형 배치 한 장에

**장표**는 틀(조직의 정형 배치 — 시스템 관리자가 만든다) 하나 + 주제 객체(예: 모델 A) 하나다.
영역마다 기록이 모이고, **값은 열 때마다 지금의 기록에서 읽는다**(살아 있는 값 — `rendered_at`).

| 하려는 일 | 도구 |
|---|---|
| 어떤 틀이 있나 | `slide_templates` — 영역의 `fill`: `condition`(조건에 맞는 것 전부) · `pick`(장표마다 선택) · `follow`(다른 영역에 이어진 것) |
| 「모델 A 의 장표」 · 장표 찾기 | `slides_list(subject_id=)` · `slides_list(q=)` |
| 장표 읽기 | `slide_get(slide_id)` — 기록마다 `values`(칸 이름 → 값) · `line`(연결 항목 줄). 지표 그림 영역(`kind=metric`)은 물음만 — 값은 `read_with` 그대로 `metric_query` 로 |
| 장표 만들기 | 주제를 `object_resolve` 로 찾고 → `slide_create(template_id, subject_id)` |
| 선택 영역 채우기 | `slide_candidates(slide_id, area_key)` → **사람이 고른 것**을 `slide_update(picks=)` |
| 글 영역에 초안 쓰기(종합 의견 등) | `slide_get` 으로 실린 기록을 읽고 → 사람에게 무엇을 쓸지 보이고 → `slide_update(texts=)` |
| 「이 변경점이 어느 장표에 실렸나」 | `slides_list(object_id=)` — 주제인 장표와 실린 장표(마지막으로 열었을 때 기준) |
| 틀 만들기 · 고치기(시스템 관리자) | `slide_template_save(template, subject_id=)` 로 세워 본 모양을 보이고 → `apply=true`. 고칠 때는 `slide_templates` 의 그 틀을 통째로 고쳐 넘긴다 |
| 장표 · 틀 지우기 | `config_delete(kind="slide" · "slide_template", id=)` — MCP 로는 시스템 관리자. 만든 사람은 화면에서 |

지켜야 하는 것:

- **값 · 기록은 플랫폼에서만 온다.** 장표의 숫자 · 기록을 바꿔 말하거나 지어내지 않는다. 글 영역에는 장표에 실린
  기록에 근거한 것만 쓰고, 근거(어느 기록)를 말한다.
- **네가 쓴 글은 「AI 초안」 으로 표시된다** — 사람이 화면에서 고치면 풀린다. 사람이 쓴 글(`ai_draft` 거짓)을 덮어쓰지
  않는다 — 덮어써야 하면 먼저 묻는다.
- **선택 영역은 사람이 고른다.** `slide_candidates` 의 후보를 보이고 고르게 한다 — 비슷한 이름을 네가 골라 넣지 않는다.
- **기록의 값 · 연결은 장표 도구로 바꾸지 않는다** — `object_update` · `relation_add` · `relation_remove`(기록의 권한을
  따른다 — 기록은 만든 사람과 부서 관리자가 수정한다). 바꾸면 그 기록이 실린 모든 장표가 바뀐다.
- **틀의 배치는 사람이 정한다.** 사람이 원한 모양(어느 기록을 어디에, 몇 줄 몇 열)을 받아 만든다 — 네가
  배치를 지어 저장하지 않는다. 저장 전에 세워 본 모양과 `problem` 을 보이고, 고칠 때 `dropped_keys`(그 영역의 글 ·
  고른 기록이 안 보이게 됨)를 말한다. 시스템 관리자가 아니면 「관리 › 장표 틀」 에서 만들자고 전한다.
- **pptx 는 사람이 받는다** — 장표 화면의 「pptx 다운로드」(파일은 MCP 로 넘기지 않는다). 화면 주소는 `/slides/<id>`.
- **지표 그림 영역**(ADR 0119)은 그 지표의 추이를 **여는 사람의 범위로 지금** 그린다 — 주제로 거르면 그 기준의
  값이 주제 객체다. 그 수를 전할 때 `metric_query` 의 `computed_at` 과 「네 범위로 센 값」 을 함께 말한다. pptx 에는
  내보낸 사람의 범위로 그때 센 PowerPoint 차트가 들어간다.

<!--@ admin -->
## 운영 · 설정 — 화면의 관리 기능

고치는 도구는 **전부 미리 보기가 기본**이다(`apply=false` — 무엇이 되는지만). 사용자에게 보여 주고
판단을 받은 뒤 같은 인자에 `apply=true`. 권한은 서버가 본다 — 대부분 **시스템 관리자**만.
지우기(`config_delete`) · 되돌리기(`review_undo`) · 정리(`jobs_purge`)는 위험 도구라 MCP 로는 늘
시스템 관리자만이다.

| 하려는 것 | 도구 | 지킬 것 |
| --- | --- | --- |
| 외부 공개(코어) 현황 — 무엇이 나가나 · **무엇이 안 나가나** · 누가 받아 가나 | `core_status()` | 「관계까지 다 나가나」 는 `withheld_relations`(사유 · 공개하면 나가는 타입 · 빠지는 관계 수)로 답한다. 공개 지정은 `ontology_import` 의 타입 `core` — 외부 약속이라 사람의 판단을 받는다 |
| 부서 목록 · 부서가 가진 것 · 가리키는 것 | `workspaces()` · `workspaces(slug)` | **읽기만.** 부서 만들기 · 옮기기 · 통폐합 · 지우기 · 구성원 · 역할은 사람이 화면에서(부서 관리는 토큰에 안 열린다) |
| 저장된 뷰 — 읽기 · 저장 · 고치기 | `views(type_slug)` · `view_save(apply=false)` | 부서와 함께 쓰는 뷰는 그 부서 관리자만. 뷰의 거르기는 `objects_list` 와 같은 모양 |
| 「이거 바뀌면 알려 줘」 | `object_watch(type_slug, object_id, on=True)` · 내가 지켜보는 것은 `object_watch()` | 사용자가 말한 것만 건다. 알림 읽음은 사람이 화면에서 |
| 해마다 쓰는 축의 연도 배정 | `object_years(type_slug, object_id)` · `years=[…]` 로 통째로 | 빠진 해는 풀린다 — 미리 보기에서 지금 값과 견준다 |
| 웹훅 — 목록 · 보낸 기록 | `webhooks()` · `webhooks(id)` | **읽기만.** 다시 보내기 · 등록 · 수정 · 삭제는 화면에서(바깥 주소 · 서명 비밀) |
| 공지 읽기 | `notices()` | **읽기만.** 올리기는 화면에서 — 문안이 필요하면 써서 보여 주고 사람이 올린다 |
| 검토함의 지난 결정 · 추천 정확도 · 묶음 되돌리기 | `review_history()` · `review_undo(batch_id, apply=false)` | 되돌리기는 사용자의 판단 뒤. 이미 그 뒤에 바뀐 것은 안 되돌린다 |
| 서버 상태 · 확장 · 느린 곳 | `server_status()` · `server_status(performance="requests" · "cases" · "jobs")` | **읽기만.** 확장 켜고 끄기는 화면에서 |
| **끊긴 질문** — 답을 못 받고 끊긴 물음 · 지표로 세어 둘 후보 | `server_status(performance="cut", period="7d", suggest=True)` → 줄의 `suggestion` 을 `metric_define(apply=false)` 로 | 같은 모양끼리 몇 번 · 몇 명. 자주 끊기는 목록 · 통계는 `metric_define(apply=false)` 로 **제안**만 — 지표는 사람이 정한다. SPARQL 이 「그래프가 큼」 으로 자주 끊기면 그것도 사람에게 알린다(트리플 스토어를 판단할 근거) |
| 작업 여럿 한 번에 적용 · 멈추기 · 오래된 작업 정리 | `job_apply(job_ids=)` · `job_cancel(job_ids=)` · `jobs_purge(apply=false)` | 적용은 사람이 계획을 본 것만 |
| 파일로 내보내기(객체 · 관계) | `export_start(type_slug, kind, format, 거르기)` | 작업만 시작한다 — **파일은 사람이 화면의 「작업」 에서 받는다**. 내용으로 답하려면 내보내지 말고 `objects_list` · `objects_summary` |
| 설정 지우기 — 지표 · 경보 · 저장한 분석 · 데이터 소스 · 뷰 · 장표 · 장표 틀 · 데이터 규칙 | `config_delete(kind, slug=, id=, apply=false)` | 되살리는 길이 없다 — **사용자가 지우라고 한 것만**. 저장한 분석을 지우면 거기 남긴 결과(미리 보기의 `kept` 개 — 그때 센 답이라 다시 셀 수 없다)도 함께 사라진다는 것을 함께 보인다 |
| 눈여겨볼 것 처리 — 그만 보기 · 되돌리기 · 지금 훑기 · 지표마다 끄기 | `insight_manage(action, insight_id=, metric=)` | 미리 보기 없이 바로 된다 — 모두 되돌릴 수 있어서다(`restore` · `unmute`). 사람이 확인했다고 한 것만 내리고, 끄는 것은 사람이 정한 지표만 |
| 게시판 읽기 | `board()` · `board(post_id=)` | **읽기만.** 글 · 댓글 올리기는 화면에서 — 문안이 필요하면 써서 보여 준다 |

**`auto_` 로 시작하는 도구 여섯**(`auto_profiles` · `auto_changes` · `auto_check` · `auto_submit` ·
`auto_status` · `auto_result`)은 **HWAX 포털 자동 파이프라인 엔진 전용**이다(ADR 0124) — 대화에서
부르지 않는다. 엔진이 서비스 계정의 토큰으로 바뀐 과제를 받고 앞 단계의 해석 결과를 「해석 결과」
객체(상태 「확인 전」)로 적는다. 사람의 토큰으로는 결과를 적지 못한다(`permission`). 사용자가 해석
결과를 물으면 그 결과 타입을 `objects_list` · `object_get` 으로 읽고, 「확인 전」 은 아직 사람이 보지
않은 값이라고 함께 말한다. 확정 · 반려는 사람이 화면에서 한다.

**MCP 로 하지 않는 것** — 로그인 · 토큰 · 계정 관리, 부서 관리(만들기 · 옮기기 · 통폐합 · 지우기 ·
구성원 · 역할), 공지 올리기 · 지우기, 게시판 글 · 댓글 쓰기, 웹훅 등록 · 수정 · 삭제 · 다시 보내기, 확장 켜고 끄기, 온톨로지
초기화, 접근 기록, 데이터 소스의 인증 비밀, 알림 읽음 처리, 파일 내려받기 · 사진 묶음 올리기.
관리 쓰기는 토큰에 안 열린다(「계정 · 부서 · 서버 관리는 어느 범위로도 안 열린다」). 사용자가 원하면
**화면의 자리를 알려 준다**(우회하지 않는다).
