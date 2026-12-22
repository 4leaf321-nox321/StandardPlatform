"""변경 이력의 「한 일」 이름 — 코드를 사람이 읽는 말로(ADR 0125).

화면은 `core.pull` · `ontology.type.core` 같은 코드를 그대로 보여 주고, 거르는 자리도
없었다. 기록이 십만 줄을 넘으면 그 목록은 있으나 마나다 — 그중 하나를 찾으러 온 사람은 쪽을
넘기다 그만둔다.

**코어가 남기는 일은 여기 한 자리에 적는다.** 새 일을 남기기 시작하면 이름도 여기 적는다 —
안 적으면 구조 시험(`tests/architecture/test_audit_labels.py`)이 떨어진다. 확장의 것은 확장이
등록한다(`extensions.register_audit_actions`).

이름은 용어집(`docs/용어.md`)의 공식 동사로 — 「고침 · 지움」 이 아니라 「수정 · 삭제」.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.shared.extensions import AuditActions, audit_actions

#: 이름을 모르는 일의 묶음 — 옛 판이나 지금 번들에 없는 확장이 남긴 기록. 코드를 그대로 보인다.
OTHER_KEY = "other"
OTHER_LABEL = "그 밖"

CORE: tuple[AuditActions, ...] = (
    AuditActions(
        "object",
        "객체",
        {
            "object.create": "객체 생성",
            "object.update": "객체 수정",
            "object.delete": "객체 삭제",
            "object.undelete": "객체 되살리기",
            "object.merge": "객체 병합",
            "object.action": "행동 실행",
            "object.document": "문서 수정",
            "object.attachment.add": "첨부 추가",
            "object.attachment.remove": "첨부 삭제",
            "object.years.set": "연도 수정",
            "object.import": "일괄 입력",
            "object.promote": "객체를 전용 표로 승격",
            "object.view.create": "뷰 저장",
            "object.view.update": "뷰 수정",
            "object.view.delete": "뷰 삭제",
        },
    ),
    AuditActions(
        "relation",
        "관계",
        {
            "object.relation.add": "관계 추가",
            "object.relation.update": "관계 수정",
            "object.relation.remove": "관계 해제",
            "object.relation.import": "관계 일괄 입력",
            "relation.propose": "관계 제안",
            "relation.proposal.update": "관계 제안 수정",
            "relation.proposal.accept": "관계 제안 확정",
            "relation.proposal.reject": "관계 제안 거절",
            "relation.proposal.reopen": "관계 제안 다시 열기",
            "relation.proposal.withdraw": "관계 제안 철회",
            "lineage.repin": "계보 다시 고정",
        },
    ),
    AuditActions(
        "ontology",
        "온톨로지 정의",
        {
            "ontology.type.create": "타입 생성",
            "ontology.type.update": "타입 수정",
            "ontology.type.delete": "타입 삭제",
            "ontology.type.rename": "타입 slug 변경",
            "ontology.type.core": "코어 공개 변경",
            "ontology.type.implement": "인터페이스 구현 변경",
            "ontology.type.move": "객체를 다른 타입으로 옮기기",
            "ontology.type.promote": "타입을 전용 표로 승격",
            "ontology.type.unlock": "타입의 원천 잠금 해제",
            "ontology.property.create": "속성 추가",
            "ontology.property.update": "속성 수정",
            "ontology.property.delete": "속성 삭제",
            "ontology.property.rename": "속성 키 변경",
            "ontology.property.retype": "속성 종류 변경",
            "ontology.property.promote": "속성을 코드표로 승격",
            "ontology.relation_type.create": "관계 종류 생성",
            "ontology.relation_type.update": "관계 종류 수정",
            "ontology.relation_type.delete": "관계 종류 삭제",
            "ontology.relation_type.unlock": "관계 종류의 원천 잠금 해제",
            "ontology.relation.rename": "관계 종류 slug 변경",
            "ontology.relation_property.rename": "관계 속성 키 변경",
            "ontology.interface.create": "인터페이스 생성",
            "ontology.interface.update": "인터페이스 수정",
            "ontology.interface.delete": "인터페이스 삭제",
            "ontology.interface.unlock": "인터페이스의 원천 잠금 해제",
            "ontology.interface.rename": "인터페이스 slug 변경",
            "ontology.interface_property.create": "공통 속성 추가",
            "ontology.interface_property.update": "공통 속성 수정",
            "ontology.interface_property.delete": "공통 속성 삭제",
            "ontology.interface_property.rename": "공통 속성 키 변경",
            "ontology.interface_property.retype": "공통 속성 종류 변경",
            "ontology.group.create": "사이드바 묶음 생성",
            "ontology.group.update": "사이드바 묶음 수정",
            "ontology.group.delete": "사이드바 묶음 삭제",
            "ontology.import": "정의 가져오기",
            "ontology.restore": "정의 복원",
            "ontology.reset": "온톨로지 초기화",
            "ontology.proposal.create": "정의 제안",
            "ontology.proposal.accept": "정의 제안 적용",
            "ontology.proposal.reject": "정의 제안 거절",
            "ontology.proposal.reopen": "정의 제안 다시 열기",
            "ontology.proposal.replan": "정의 제안 다시 셈",
            "ontology.proposal.withdraw": "정의 제안 철회",
            "ontology.action.create": "행동 정의 추가",
            "ontology.action.update": "행동 정의 수정",
            "ontology.action.delete": "행동 정의 삭제",
            "ontology.flow.create": "상태 흐름 추가",
            "ontology.flow.update": "상태 흐름 수정",
            "ontology.flow.delete": "상태 흐름 삭제",
            "data_rule.create": "데이터 규칙 추가",
            "data_rule.update": "데이터 규칙 수정",
            "data_rule.delete": "데이터 규칙 삭제",
            "view_restriction.create": "열람 제한 추가",
            "view_restriction.update": "열람 제한 수정",
            "view_restriction.delete": "열람 제한 삭제",
            "definition.check": "뜻 검증",
            "definition.uncheck": "뜻 검증 해제",
        },
    ),
    AuditActions(
        "mention",
        "문서 속 이름",
        {
            "mention.decide": "문서 속 이름 연결 · 아님",
            "mention.targets": "문서 속 이름을 찾을 타입 변경",
        },
    ),
    AuditActions(
        "metric",
        "지표",
        {
            "metric.defined": "지표 생성",
            "metric.updated": "지표 수정",
            "metric.deleted": "지표 삭제",
            "metric.home": "지표 홈 게시 변경",
            "metric.saved_analysis.create": "분석 저장",
            "metric.saved_analysis.update": "저장한 분석 수정",
            "metric.saved_analysis.delete": "저장한 분석 삭제",
            "metric.saved_analysis.home": "저장한 분석 홈 게시 변경",
            "metric.saved_analysis.keep": "분석 결과 남기기",
            "metric.saved_analysis.unkeep": "남긴 결과 삭제",
        },
    ),
    AuditActions(
        "exchange",
        "가져오기 · 연동",
        {
            "bundle.import": "묶음 가져오기",
            "bundle.undo": "묶음 되돌리기",
            "migration.export": "데이터 이관 내보내기",
            "migration.import": "데이터 이관 가져오기",
            "datasource.create": "데이터 소스 생성",
            "datasource.update": "데이터 소스 수정",
            "datasource.delete": "데이터 소스 삭제",
            "datasource.sync": "데이터 소스 동기화",
            "core.pull": "코어 조회",
            "core_subscription.create": "코어 구독 추가",
            "core_subscription.update": "코어 구독 수정",
            "core_subscription.delete": "코어 구독 삭제",
            "webhook.create": "웹훅 생성",
            "webhook.update": "웹훅 수정",
            "webhook.delete": "웹훅 삭제",
            "autopipe.record": "해석 결과 기록",
            "autopipe.settings": "자동 파이프라인 설정 변경",
            "autopipe.result_type": "해석 결과 타입 생성",
        },
    ),
    AuditActions(
        "account",
        "계정 · 로그인",
        {
            "account.decided": "가입 신청 승인 · 거절",
            "account.created": "계정 생성",
            "account.suspended": "계정 정지",
            "account.activated": "계정 활성화",
            "account.admin_changed": "시스템 관리자 지정 · 해제",
            "account.home_changed": "대표 소속 변경",
            "account.workspaces_changed": "계정 소속 변경",
            "account.deleted": "계정 삭제",
            "account.password_reset": "비밀번호 초기화",
            "account.token_revoked": "액세스 토큰 폐기",
            "account.portal_requested": "포털로 가입 신청",
            "auth.portal_login": "포털 로그인",
            "auth.login_throttled": "로그인 시도 제한",
            "auth.gateway_delegated": "게이트웨이 위임 토큰 발급",
            "auth.gateway_delegation_revoked": "게이트웨이 위임 토큰 회수",
        },
    ),
    AuditActions(
        "workspace",
        "부서",
        {
            "workspace.created": "부서 생성",
            "workspace.updated": "부서 수정",
            "workspace.moved": "부서 위치 변경",
            "workspace.deleted": "부서 삭제",
            "workspace.reassigned": "부서 자료 이동",
            "workspace.import": "부서 붙여 넣어 추가",
            "workspace.member_added": "부서 멤버 추가",
            "workspace.member_role_changed": "부서 멤버 역할 변경",
            "workspace.member_removed": "부서 멤버 제외",
        },
    ),
    AuditActions(
        "server",
        "서버 · AI 설정",
        {
            "extension.toggle": "확장 모듈 활성화 · 비활성화",
            "server.profile": "플랫폼 자기소개 수정",
            "semantic.targets": "뜻으로 찾기의 대상 타입 변경",
            "call_example.create": "AI 호출 예시 추가",
            "call_example.update": "AI 호출 예시 수정",
            "call_example.delete": "AI 호출 예시 삭제",
            "review.auto": "검토함 자동 확인",
        },
    ),
    AuditActions(
        "writing",
        "게시판 · 장표",
        {
            "board.post.delete": "게시글 삭제",
            "board.post.pin": "게시글 고정",
            "board.post.unpin": "게시글 고정 해제",
            "board.comment.delete": "댓글 삭제",
            "slides.create": "장표 생성",
            "slides.delete": "장표 삭제",
            "slides.template.create": "장표 틀 생성",
            "slides.template.update": "장표 틀 수정",
            "slides.template.delete": "장표 틀 삭제",
        },
    ),
)


def groups() -> list[AuditActions]:
    """코어의 묶음들 뒤에 확장이 등록한 묶음들."""
    return [*CORE, *audit_actions()]


def label_of(action: str) -> str:
    """그 일의 이름 — 모르는 일은 코드 그대로(빈칸으로 두면 기록이 없는 것처럼 읽힌다)."""
    for one in groups():
        if action in one.actions:
            return one.actions[action]
    return action


def group_of(action: str) -> str:
    return next((one.key for one in groups() if action in one.actions), OTHER_KEY)


def is_group(key: str) -> bool:
    return key == OTHER_KEY or any(one.key == key for one in groups())


def arranged(present: Iterable[str]) -> list[AuditActions]:
    """있는 일만 묶음 차례로 — 고르는 자리가 그대로 그린다. 이름을 모르는 일은 맨 뒤
    「그 밖」."""
    left = set(present)
    out: list[AuditActions] = []
    for one in groups():
        kept = {name: label for name, label in one.actions.items() if name in left}
        left -= kept.keys()
        if kept:
            out.append(AuditActions(one.key, one.label, kept))
    if left:
        out.append(AuditActions(OTHER_KEY, OTHER_LABEL, {name: name for name in sorted(left)}))
    return out
