# 정제 파이프라인 (`pipeline/`)

원천 데이터를 **AI 로 정제해 결과물 묶음으로 만들고, 사람이 검토한 뒤 플랫폼에 넣는** 로컬 도구.
만드는 일은 사용자 PC 의 Claude Code · Gemini CLI 가, 검토 · 적재는 플랫폼이 한다.

- 계획과 순서: [docs/데이터-온톨로지화-계획.md](../docs/데이터-온톨로지화-계획.md)
- AI 가 따르는 절차와 실행 폴더의 모양: [AGENTS.md](AGENTS.md) (**정본**)
- 무엇을 무엇으로 만드나: 모델링 규약 — MCP `get_guide(topic="modeling")` (본문 `mcp_server/guide/GUIDE.md`)
- 공통 코어: [core/plm-core.json](core/plm-core.json)(PLM 기준정보 — 허브가 내려준다) ·
  [core/work-core.json](core/work-core.json)(업무 공통 — 그룹의 일이 PLM 과제에 붙는 자리)
- 그룹 전용 정의: [groups/](groups/) — 한 그룹의 일을 담는 타입(`<그룹코드>_`). 코어와 다른
  자리다(코어는 어느 설치에나, 이쪽은 그 그룹을 켠 설치만). 넣는 법과 원천 표를 옮기는 길은
  [groups/README.md](groups/README.md)
- 그룹이 시작 전에 채우는 것: [templates/파일럿-그룹-정리.md](templates/파일럿-그룹-정리.md)
- 사내 AI 에게 단계마다 붙여 넣는 지시문: [templates/사내-AI-지시문.md](templates/사내-AI-지시문.md)

## 준비

파이썬 3.12 이상. **표준 라이브러리만 쓴다** — 더 깔 것이 없다.

```bash
export SP_SERVER=http://<플랫폼 주소>:<포트>
export SP_TOKEN=<개인 토큰>     # 플랫폼 「내 정보 → 개인 토큰」, 범위 read · objects:write
                               # 정의(ontology.json)까지 넣으려면 ontology:write 도(시스템 관리자)
```

AI 가 플랫폼을 읽게 하려면 MCP 도 붙인다(플랫폼 README 의 MCP 절). AI 는 MCP 로 **읽고**, 넣는 것은
이 도구로 한다.

## 한 바퀴

```bash
python sp_pipeline.py init     runs/2026-09-13-sim-tools   # 빈 실행 폴더
# AI 가 AGENTS.md 대로 ontology.json · objects/ · relations/ 를 채운다
python sp_pipeline.py validate runs/2026-09-13-sim-tools   # 보내기 전 모양 검사
python sp_pipeline.py preview  runs/2026-09-13-sim-tools   # 아무것도 저장하지 않고 미리 보기
python sp_pipeline.py apply    runs/2026-09-13-sim-tools   # 사람이 확인한 뒤 — 전부 아니면 무
python sp_pipeline.py runs                                 # 넣은 판들 — 되돌릴 번호
python sp_pipeline.py undo <판번호>                          # 되돌리기 계획(--apply 로 되돌림)
```

| 명령 | 하는 일 | 종료 코드 |
| --- | --- | --- |
| `init` | `bundle.json` · `ontology.json` · `objects/` · `relations/` · `unresolved.json` | 0 |
| `validate` | JSON 모양, 식별자 겹침, 관계 행의 칸(플랫폼 묶음 입력과 같은 칸 — 기간 · 계보 고정은 플랫폼이 읽는 꼴인지, slug 꼴이 아닌 도착 타입은 플랫폼이 버리므로 경고), 미해결 목록. 출처(`_source`) · 근거가 없으면 경고. **`SP_SERVER` · `SP_TOKEN` 이 있으면 끝점도 플랫폼에 묻는다**(없는 것 · 이름이 여럿과 맞는 것 · 별칭으로 풀린 것) | 오류 있으면 1 |
| `preview` | 검증 → 플랫폼 `POST /api/bundles/import`(apply=false, 202 작업) → 끝나기를 기다려 `preview.json` 에 결과와 **지문** | 계획에 오류 있으면 1 |
| `apply` | **미리 본 것과 지문이 같을 때만** 적용 → `applied.json`(거절되면 `apply_failed.json` — 잠그지 않아 다시 미리 볼 수 있다) | 안 들어갔으면 1 |
| `init --backfill` | 대량 적재용 실행 폴더 — 미리 보기는 **계획만**(적용을 두 번 돌지 않는다) · 웹훅과 감사는 묶음 한 건 · 못 찾은 참조는 그 칸만 비움. `preview`/`apply` 에 `--backfill` 을 줘도 그때 켜진다 | 0 |
| `runs` | 넣은 판들(적용한 것만) — 최근 것부터. 되돌릴 번호를 여기서 찾는다. 「되돌릴 수 없음」 의 까닭은 셋이다 — 이미 되돌렸다, 기록 보관 기간(기본 30일)이 지나 되돌릴 기록을 지웠다, 삭제 표식(`tombstones`)의 병합만 한 판이다(코어 구독 · `pull` 로 받은 허브 묶음 — 병합은 되돌리지 않아 되돌릴 줄이 없다). 셋째를 「이미 되돌린 판」 · 「기록이 지워진 판」 으로 옮기지 않는다 | 0 |
| `undo <판번호>` | 그 판을 **통째로 되돌린다** — 기본은 계획이다. 사람이 읽은 뒤 `--apply`. 그 사이 남이 고친 줄 · 밖에서 가리키는 것이 생긴 객체 · 합치기는 되돌리지 않고 이유를 적는다 | 오류 있으면 1 |
| `docx <원천.docx> [출력 폴더]` | Word 를 **그림 자리가 든 마크다운 초안 + 그림 파일**로 꺼낸다(`sp_docx.py`) — 아래 「Word 를 문서 속성으로」. 플랫폼에는 아무것도 보내지 않는다 | 0 |
| `compare <정답 실행> <새 실행>` | 사람이 줄마다 확정한 **정답 실행**과 새로 뽑은 실행을 견준다(`sp_compare.py`, ADR 0114) — 타입마다 맞춘 · **빠진** · 더 생긴 행, 칸 일치율, 틀린 참조 · 연결, 미해결, 확신도 구간별 정답률, 결정기록에 남길 한 줄. 줄은 플랫폼 계획과 같은 규칙(id → 식별자 → 옛 식별자, 식별자 없는 행만 이름)으로, 식별자 · 관계 끝 · 참조는 플랫폼처럼 글자 그대로(앞뒤 빈칸만 뗀다) 맞추고 대소문자만 다른 것은 「대소문자만 다름」 으로 따로 센다. 플랫폼에 묻지 않는다. `--json` | 0 |
| `pull` | (쌍둥이) 허브가 내보낸 사이드바 묶음을 새 실행 폴더로 — `--group plm`(**여러 번 적어도 된다**), `SP_HUB_SERVER` · `SP_HUB_TOKEN`. 별칭·관계의 「맞춤」 · 선의 유효 기간 · 계보 고정과 **사라진 것**(`tombstones.json`)을 그대로 나른다. 그 뒤는 `validate` → `preview` → `apply`(받는 플랫폼에) | 0 |

도구가 막고 멈추면 종료 코드 2 와 함께 이유를 적는다(검증 실패 · 미리 본 뒤 바뀜 · 서버 거절).

## 표(CSV · 엑셀)는 규칙으로 — `sp_table.py`

한 행에 여러 타입이 섞인 표를 **대응 파일**대로 타입마다 나눠 실행 폴더를 만든다. 행마다 AI 가
판단하지 않는다.

```bash
python sp_table.py plm-models.table.json 프로젝트-모델.csv runs/2026-09-13-plm-models
python sp_pipeline.py validate runs/2026-09-13-plm-models    # 그 뒤는 위와 같다
```

| 하는 일 | |
| --- | --- |
| 같은 식별자는 한 객체로 | 칸 값이 행마다 다르면 **짐작하지 않고** `unresolved.json` 으로 |
| **선(관계)도 만든다** | `relations` 절 — 세 끝이 같으면 한 줄로 모으고, 붙는 값이 갈리면 미해결로. 줄마다 그 선을 낸 행을 출처로(관계 기록의 근거 · 원천 잠금) |
| 이름에 박힌 조각을 칸으로 | 해석기 — 자리 + 사전 · 정규식. 두 갈래로 읽히면 고르지 않는다. 못 읽은 행은 넣고 조각 칸만 비운다 |
| 엑셀(`.xlsx` · `.xlsm`) 그대로 | 표준 라이브러리로 시트 하나(`source.sheet`, 비면 첫 보이는 시트) — 날짜 셀은 `YYYY-MM-DD`, 시각만 보이는 셀은 `HH:MM`(경과 시간은 시간 수), 수식은 계산 값, 근거에 시트 이름 |
| 보고서 `table-report.txt` | 값을 **가린 패턴**(`A` · `9` · `가`)으로만 — 사내 밖에서 규칙을 의논할 수 있다. 정의가 **정의 초안**(조사)과 다른 칸(종류 · 단위)도 끝에 |
| 종료 코드 | 0 미해결 없음 · 1 미해결 있음 · 2 대응 파일 · 원천 오류 |

대응 파일의 모양은 [AGENTS.md](AGENTS.md) 의 「표를 규칙으로 옮기기」. **대응 파일 · 사전 · 정의는
원천과 같이 저장소 밖 작업 폴더에 둔다** — 열 이름과 코드 체계도 사내 정보다.

## Word 를 문서 속성으로 — `sp_docx.py`

플랫폼 객체의 문서 속성(마크다운 본문, ADR 0053)에 Word 를 넣을 때 **그림이 본문 어디에 있었는지를
잃지 않게** 먼저 꺼낸다. AI 가 글만 뽑아 읽으면 그림 자리가 사라진다.

```bash
python sp_pipeline.py docx 00-원천/설계서.docx      # → docs/설계서/ (작업 폴더 밖이면 원천 옆 설계서-초안/)
```

| 나오는 것 | |
| --- | --- |
| `draft.md` | 읽는 차례대로 제목 `#` · 목록 `-` `1.` · 표 `\|` · 굵게. 그림은 **제 줄 하나로** `![캡션](media/image3.png?w=60)` — 폭은 Word 에서 본문 폭의 %(10 단위). 머리글 · 바닥글 · 쪽 번호 · 목차는 뺀다 |
| `media/` | 쓰인 그림만, 읽는 차례대로 `image1.png` …(같은 그림은 한 파일). SVG 는 Word 가 넣어 둔 PNG 사본, **EMF · WMF(Visio · 붙여 넣은 엑셀 차트) · TIFF · BMP 는 PNG 로** — Windows 의 PowerShell(GDI+)로, WSL 에서도 |
| `manifest.json` | 그림마다 차례 · 파일 · 원래 이름 · 형식 · 바꿨는지 · 폭 · 캡션 · 바로 앞 문단, 못 옮긴 것(차트 · SmartArt · 도형 · 바꾸지 못한 EMF)과 그 이유 — 초안에는 `> 그림: …` 으로 자리가 남는다 |

그 뒤는 키트의 **`document_push`**(`sp_docpush.py`, ADR 0099)가 초안 · 그림을 **파일 그대로** zip 으로 묶어 플랫폼
작업(「문서 올리기」)으로 올리고 — 본문이 AI 의 도구 인자를 거치지 않는다 — 계획을 사람에게 보인다. 사람이
「좋다」 하면 **`document_apply`** 가 적용하고(그림이 붙고 그림 줄이 `photo:<첨부 id>` 로) 곧바로 본문 없이 판 ·
sha256 · 붙은 그림만 받아 로컬 초안과 견준다(`document_check` 와 같다). 화면에서 「적용」 해도 된다. 여러 건은
목록 파일 하나로, 크면 나눠 여러 작업으로.
절차는 [AGENTS.md](AGENTS.md) 「Word 문서를 문서 속성으로」. **서버가 Word 를 풀지 않는다는
ADR 0053 과 부딪치지 않는다** — 이 도구는 사용자 PC 에서 표준 라이브러리만으로 돌고, 글은 초안일 뿐 다듬기는
AI 몫이다. zip 은 풀기 전에 항목 수 · 풀린 크기를 보고, 디스크에 경로째 풀지 않으며, DTD 가 든 XML 은 읽지 않는다.

## Claude Desktop · Claude Code · Gemini CLI 에 붙이기 (로컬 MCP)

AI 가 **사용자 PC 에서** 조사 · 변환 · 검증 · 미리 보기를 직접 돌리게 한다. 도구는
`sp_mcp.py` 하나이고, 세 클라이언트가 같은 설정 모양으로 붙는다.

**1. 설치 — 더블클릭.** 받는 사람은 개발자가 아니다(Claude Desktop 만 쓰는 데이터 담당자).

1. 플랫폼 화면 **「내 정보」 → 정제 도구 키트**에서 zip 을 받아 PC 에 푼다(처음 한 번). 서버 번들이
   같은 판을 들고 있다 — 사내망에서는 GitHub 릴리스에 못 닿는다. **파이썬이 들어 있다**(`python/` —
   python.org 의 내장용 판에 부품을 깐 채로). PC 에 파이썬이 없어도, 어느 판이 있어도 된다. 전역
   설치가 아니다 — 레지스트리 · PATH 를 안 건드리고, 키트 폴더를 지우면 끝이다.
2. 같은 자리의 **「이 PC 에 등록 정보 복사」** — 이 플랫폼용 토큰을 하나 발급해 이름 · 주소와 함께
   클립보드에 넣는다(`SP-PIPELINE-PLATFORM {…}` 한 줄).
3. 푼 폴더의 **`install.cmd` 를 더블클릭** — 처음이면 설치까지(MCP 서버를 실제로 띄워 도구 목록을
   받아 보고, Claude Desktop 설정과 Claude Code 의 사용자 설정에 넣는다), 이미 설치했으면 그 플랫폼만 더한다. 클립보드의 등록
   정보를 읽고 **비운다**(토큰이 다음 붙여넣기에 딸려 나가지 않게). 작업 폴더는 처음에
   `~/온톨로지작업` 에 생긴다.
   - **Claude Desktop 이 켜져 있으면 먼저 끄라고 한다** — 켜진 앱은 설정 파일을 스스로 다시 쓴다(앱
     로그의 「Config file written」). 켜진 채로 넣으면 그 항목이 사라질 수 있다.
   - **Store(MSIX) 판은 설정 파일이 둘일 수 있다**(`%APPDATA%\Claude\` 와
     `%LOCALAPPDATA%\Packages\Claude_…\LocalCache\Roaming\Claude\`) — 있는 곳에 다 넣는다.
   - **Claude Code**(명령 창 · VS Code 확장)는 사용자 범위에 넣는다 — `~/.claude.json` 의 맨 위
     `mcpServers`(`claude mcp add -s user` 와 같은 자리)라 어느 작업 폴더에서 켜도 뜬다. 그 파일이
     없으면(그 PC 에서 Claude Code 를 켠 적이 없다) 건너뛴다 — 한 번 켠 뒤 다시 더블클릭.
4. **Claude Desktop 을 켠다**(Claude Code 는 새 대화의 `/mcp` 로 확인). 안 보이면 **`check.cmd` 를 더블클릭** — 앱이 읽는 설정 파일마다
   항목이 있는지 · 서버가 뜨는지 · 앱의 로그(`mcp-server-sp-pipeline.log`)를 한 화면에 보인다.

**적용은 사람이 확인한 뒤에만**(ADR 0100) — 미리 보기 뒤에 AI 가 요약을 보이고 묻는다. 사람이 대화에서
「좋다 · 적용해」 라고 하면 AI 가 `run_apply` 로 **미리 본 그 계획**을 넣는다(화면의 「적용」 과 같은 길 —
그 사이 누가 바꿨으면 플랫폼이 거절한다). 화면에서 보고 누르고 싶으면 그 계획이 펼쳐진 채로 열리는 링크
(`apply_on_screen`)도 함께 온다. 되돌리기도 같다(`run_undo` 로 계획 → 「되돌려」 → `run_undo_apply`).

**명령으로 할 때**(Gemini CLI · 다른 작업 폴더 · macOS · Linux) — 저장소에 없는 사내 파일(허브 정의 ·
대응 파일)까지 함께 들고 가려면 `KIT_PRIVATE_DIR=<폴더> ./deploy/build_pipeline_kit.sh` 로 만든
`…-private.zip` 을 쓴다(그 zip 은 올리지 않는다):

```bash
python\python.exe sp_setup.py --work-root "D:\온톨로지작업" --platform rootdesign \
                   --server http://<서버>:3030/rootdesign --token spt_... --write-claude --write-claude-code
```

- Windows 는 키트의 파이썬(`python\python.exe`)으로 — 깔 것이 없다. macOS · Linux 는 그 PC 의
  `python3`(3.11 ~ 3.13)로 돌리면 venv(`venv/`)를 만들고 `mcp` 를 동봉 휠로 깐다(인터넷이 되면
  `--online`). 키트를 만드는 쪽: 내장용 파이썬의 판과 해시는 `deploy/build_pipeline_kit.sh` 에 있다.
- `--write-claude`(Desktop) · `--write-claude-code` · `--write-gemini` 는 각 설정 파일에 `sp-pipeline` 항목만 넣는다. 원래 파일은
  `.bak` 로 남고, 다른 MCP 항목은 안 건드린다. 빼면 넣을 내용만 보여 준다.
- **플랫폼을 이 PC 의 설정에 이름으로 등록한다**(`--platform` — 그 설치의 slug. 비우면 주소
  끝에서 짓는다). 주소 · 토큰은 클라이언트 설정이 아니라 **이 PC 의 설정 파일 한 곳**에 있다:

  | OS | 설정 파일 |
  | --- | --- |
  | Windows | `%APPDATA%\sp-pipeline\settings.json` |
  | macOS | `~/Library/Application Support/sp-pipeline/settings.json` |
  | Linux | `~/.config/sp-pipeline/settings.json` |

  토큰이 평문으로 들어 있다 — 남에게 넘기지 않는다(Claude Desktop 설정에 두던 것과 같은 값이다).
- **Claude Desktop 은 완전히 종료했다가 다시 켠다.**

**한 PC 가 플랫폼 여럿에 넣는다**(허브 · 쌍둥이 여럿). 각 플랫폼 화면 「내 정보」 의 설치 명령을
같은 PC 에서 **한 번씩** 실행한다 — 앞에 등록한 것은 남고 새 이름이 더해진다. 키트는 한 벌,
Claude Desktop 의 항목도 하나다(도구가 플랫폼 수만큼 불어나지 않는다).

```bash
python sp_setup.py --platform qings --server http://<서버>:3040/qings --token spt_... --no-install
python sp_setup.py --forget qings                # 등록을 뺀다
python sp_setup.py --platform qings --server http://<새 주소>/qings --move   # 서버를 옮겼을 때
```

- **같은 이름 · 다른 주소는 덮지 않는다.** 같은 플랫폼의 개발판 · 운영판은 slug 가 같다 — 덮으면
  개발용 작업 폴더가 그 순간부터 운영으로 간다. 주소를 붙인 이름(`standardplatform-10-0-0-5-8040`)
  으로 **따로** 등록하고 그렇게 했다고 말한다. 서버를 정말 옮긴 것이면 `--move`.

- **작업 폴더가 넣을 곳을 기억한다.** 만들 때 정한다 — 등록한 플랫폼이 하나뿐이면 그것이 되고,
  여럿이면 AI 가 어디에 넣을지 **묻는다**(짐작하지 않는다). 바꾸려면 `work_platform`.
- 검증 · 미리 보기는 그 작업의 플랫폼으로, **적용은 미리 본 그 플랫폼으로만** 간다. AI 가 알려 준
  적용 명령을 **아무 명령 창에나 그대로** 붙이면 된다 — 명령도 같은 설정 파일을 읽는다.
- 명령으로 직접 할 때는 `--platform <이름>`(하나뿐이면 생략). 한 번만 다른 곳을 볼 때는
  `--server … --token …`(등록 없이), 또는 환경 변수 `SP_SERVER` · `SP_TOKEN`.

**2. 설정의 모양** (직접 넣을 때 — `mcpServers` 안에):

```json
"sp-pipeline": {
  "command": "C:\\...\\sp-pipeline\\venv\\Scripts\\python.exe",
  "args": ["C:\\...\\sp-pipeline\\sp_mcp.py"],
  "env": {}
}
```

| 클라이언트 | 설정 파일 |
| --- | --- |
| Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json` |
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Code(명령 창 · VS Code 확장) | `~/.claude.json` 의 맨 위 `mcpServers` — 항목에 `"type": "stdio"` 를 더한다(`claude mcp add-json -s user sp-pipeline '<위 항목>'` 과 같다) |
| Gemini CLI | `~/.gemini/settings.json` |

| 환경 변수(있으면 설정 파일보다 이긴다) | 뜻 |
| --- | --- |
| `SP_WORK_ROOT` | 작업 폴더들을 두는 곳 — **도구는 이 안만 읽고 쓴다** |
| `SP_SERVER` · `SP_TOKEN` | 등록 없이 한 곳만 볼 때(옛 설치의 모양). 플랫폼 이름을 정한 작업에는 안 쓰인다 |
| `SP_SETTINGS` | 설정 파일 자리를 바꿀 때 |

플랫폼 MCP(`standardplatform`)도 함께 붙여 두면 AI 가 지금 정의(`ontology_schema`)를 읽는다.

**3. 쓰기** — 대화에서 「`D:\온톨로지작업` 에 해석팀 의뢰 대장 작업을 시작하자」 처럼 말하면 AI 가
`pipeline_guide` → `work_init` → (원천을 `00-원천/` 에 넣어 달라고 한다) → `source_profile` …
순서로 간다. 절차와 **멈추는 자리**는 [AGENTS.md](AGENTS.md) 「작업 폴더로 일한다」.

| 도구 | 하는 일 |
| --- | --- |
| `pipeline_guide` | 절차 · 형식의 정본(이 폴더의 AGENTS.md, 모델링 규약) |
| `work_list` · `work_init` · `work_status` | 작업 폴더 — **어디까지 했고 다음이 무엇인지** |
| `source_profile` · `source_head` | 원천 표 조사(계산) · 앞부분 보기 — 표 모양(두 줄 머리글 · 합친 칸 · 숨긴 행 · 소계 행 · 수식 오류 값 · 엑셀 표시 형식의 단위 · % · 끝 쉼표), 섞인 단위도 센다. 정의 초안(`01-조사/<이름>.draft.json`: 식별자 · 숫자와 단위(단위 떼기 · 바꾸기 · 표시 형식의 배수 대응 `_number`) · 날짜 · 날짜와 시각 · 고를 값 · 잇는 표 후보, 칸마다 근거와 원천 열의 도움말, 제안 `pattern` · `unique`)도 낸다 |
| `source_links` | 원천 사이 키 후보(계산) — 열이 어느 원천의 키 · 플랫폼 축 타입을 가리키는지 몫으로 세고, 참조 후보는 대응 초안(`match`), 잇는 표(BOM)는 관계 종류 · 관계 대응 초안까지. 명령은 `python sp_links.py <원천…> --out 01-조사` |
| `docx_extract` | Word 원천 → `docs/<이름>/` 에 그림 자리가 든 초안 · 그림 파일(위 「Word 를 문서 속성으로」) |
| `document_push` · `document_apply` · `document_check` | 초안 · 그림을 파일 그대로 올려 계획 → 사람이 「좋다」 하면 적용 + 대조 · sha256 대조만(ADR 0099) |
| `work_read` · `work_write` | 정의 · 판단표 · 대응 · 실행 폴더 행 파일(쓸 수 있는 자리가 정해져 있다) |
| `decision_record` | 사람이 정한 것 — 정의 확정 · 미해결의 답 · 버린 열(`columns` 에 열 이름 그대로, `source` 에 원천 — 작업 상태가 그 이름과 정확히 견준다) |
| `table_convert` · `run_init` · `run_validate` · `run_preview` | 변환 · 빈 실행 · 검증 · 미리 보기 |
| `run_apply` | 미리 본 그 계획을 넣는다 — **사람이 대화에서 「좋다」 한 뒤에만** |
| `run_close` | 쓰지 않을 실행을 닫는다(할 일에서 뺌 · 다시 미리 보지 않음 · 지우지 않음) |
| `run_compare` | 사람이 확정한 **정답 실행**과 새 실행을 견준다 — 빠진 · 더 생긴 행, 칸 일치율, 틀린 연결, 대소문자만 다른 식별자, 확신도 구간별 정답률(플랫폼에 안 묻는다, ADR 0114) |
| `hub_pull` | (쌍둥이) 허브의 PLM 기준정보를 새 실행 폴더로 받는다 — env 에 `SP_HUB_SERVER` · `SP_HUB_TOKEN`(설치: `--hub-server` · `--hub-token`) |
| `runs_list` · `run_undo` · `run_undo_apply` | 넣은 판들 · **되돌리기 계획** · 그 계획대로 되돌린다(사람이 「되돌려」 한 뒤에만) |

**적용하는 도구는 셋 — `run_apply` · `run_undo_apply` · `document_apply`.** 셋 다 사람이 본 계획 작업만
넣고, AI 는 사람의 말 없이 부르지 않는다. 명령 창이 편하면 `run_preview` 의 `apply_command` · `run_undo` 의
`undo_command` 도 그대로 된다.

**결과를 밖으로 못 들고 나오는 자리** — `source_profile` 의 끝과 `table_convert` 의 `brief` 에 **「말로
전할 요약」**(수와 열 이름만, 값 없음)이 있다. 그것을 읽어 전하면 규칙을 고칠 수 있다.

도구는 27개다. MCP 없이 명령으로도 같은 일을 한다 — `sp_work.py init|status|record`, `sp_profile.py`,
`sp_links.py`, `sp_table.py`, `sp_pipeline.py`(Word 꺼내기는 `sp_pipeline.py docx`).

## 그룹을 시작할 때

1. 그룹 담당자가 `templates/파일럿-그룹-정리.md` 를 복사해 **작업 폴더(저장소 밖)** 에서 채운다 —
   특히 2장 「자주 묻는 질문」.
2. 플랫폼에 코어가 없으면 코어부터 넣는다. **허브**는 `core/plm-core.json`(+ 사내 확장 정의),
   **쌍둥이**는 허브에서 PLM 기준정보를 받은 뒤 `core/work-core.json` — `preview` → 확인 → `apply`.
3. AI 가 정리 문서와 규약을 읽고 그룹 전용 정의(`<그룹코드>_`)를 제안한다 → 온톨로지 담당이 확인.
4. 원천 종류마다 실행 폴더를 만들어 한 바퀴씩 돈다 — 엑셀은 규칙(스크립트)으로, 문서는 AI 추출로.

## 실행 폴더를 어디에 두나

**그룹의 데이터는 이 저장소 밖에 둔다** — 원천 · 실행 폴더 · 정답 세트 · 동의어 사전. 사내 데이터가
git 에 섞이지 않게. 실행 폴더 하나가 한 번의 정제이고, 지난 폴더를 지우지 않으면 무엇이 언제
어떻게 들어갔는지가 남는다.
