"""확장 `caegroup` — CAE 그룹의 기능 묶음.

첫 기능은 **디지털 트윈 역량**이다(`docs/디지털트윈-역량-이식-계획.md`). 기본 기능이
아니므로 이 확장을 안 켠 설치에는 메뉴도 경로도 없다 — 켜짐은 관리 › 서버 › 「확장 모듈」
에서 정한다.

**코어는 이 확장을 모른다.** 여기서 코어를 부르되 그 반대는 없다 — 구조 시험이 지킨다.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.extensions.caegroup import routes, services
from app.shared import extensions as extension_points
from app.shared import scopes

#: 이 확장이 하는 일 한 줄 — 플랫폼 자기소개(MCP 안내문)와 서버 화면이 이름 곁에 싣는다.
#: 에이전트는 「caegroup」 이라는 이름만으로는 무엇을 하는 곳인지 모른다.
DESCRIPTION = "디지털 트윈 역량 — 개발모델 · 해석의 연계 · 평가 · 인력 · 인프라"

AUDIT_ACTIONS = extension_points.AuditActions(
    "caegroup",
    "디지털 트윈 역량",
    {
        "caegroup.dt.setup": "기준 정보 설정",
        "caegroup.dt.catalog.save": "기준 정보 저장",
        "caegroup.dt.pair.create": "연계 등록",
        "caegroup.dt.pair.move": "연계의 부서 변경",
        "caegroup.dt.pair.delete": "연계 해제",
        "caegroup.dt.assessment.save": "연계 평가 저장",
        "caegroup.dt.staff.save": "인력 저장",
        "caegroup.dt.staff.delete": "인력 삭제",
        "caegroup.dt.capacity.save": "인프라 저장",
    },
)


def register(api: APIRouter) -> None:
    """코어가 부르는 유일한 자리 — 라우터 · 확장 지점 · PAT 범위를 여기서 연다."""
    api.include_router(routes.router)
    # **홈의 「남은 일」 에 올린다.** 대시보드를 열어야만 보이는 자료는 안 채워진다 —
    # 그리고 안 채운 자료는 「모름」 과 구별되지 않는다. 0 건인 항목은 레지스트리가 거른다.
    extension_points.register_maintenance(services.maintenance)
    # **이 확장이 글자로 쥔 타입** — 설정의 시험 항목 · 시뮬레이션 타입과 도구 · 부서 타입. 그
    # 타입의 키(`tools` · `defect_types` …)는 코드에 박혀 있어, 이름을 바꾸면 확장이 빈 칸을
    # 읽는다.
    extension_points.register_type_guard(services.held_types)
    # **부서를 지우려 하면 연계 · 인력 · 인프라가 걸린다** — 세 표 모두 FK 가 RESTRICT
    # 라, 등록하지 않으면 부서 삭제 확인은 「지워도 잃는 자료가 없습니다」 를 말하고 DB 가
    # 거절한다.
    extension_points.register_workspace_reference(services.workspace_reference)
    # 변경 이력이 `caegroup.dt.pair.move` 대신 사람이 읽는 말로 보이게(ADR 0125).
    extension_points.register_audit_actions(AUDIT_ACTIONS)
    # **기계 자격(PAT)으로 고치려면 이 범위가 있어야 한다.** 등록하지 않으면 어떤 토큰으로도
    # 못 고친다(모르는 것은 막는다) — 읽기는 `read` 로 된다. 토큰을 만들 때 고르는 값이라,
    # 평범한 읽기 토큰은 이 확장을 못 고친다. MCP 도 이 길로 붙는다.
    scopes.register_write_scope("/api/ext/caegroup", "caegroup:write")
