"""FastAPI 앱 — API 와 SPA 를 한 프로세스가 서빙한다.

배포 산출물이 하나면 롤백도 하나다. 프론트를 따로 띄우는 구성은 개발에서는 편하지만
출하 형태가 성립하지 않는다 — "어느 쪽이 옛 버전인가" 를 물을 자리가 생긴다.

**조립은 여기 하나다.** 라우터도, 확장 지점 등록도, PAT 범위도 전부 이 파일을
거친다. 모듈이 서로를 import 하지 않게 하려면 조립 지점이 하나여야 하고, 그래야
"이게 왜 안 뜨지" 를 물을 자리가 생긴다.
"""

from __future__ import annotations

import logging
import re
from html import escape as html_escape

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Receive, Scope, Send

from app import api_docs, readiness, version
from app import extensions as ext_loader
from app.config import Settings, get_settings
from app.database import SessionLocal, engine, get_db
from app.logging_setup import setup_logging
from app.modules.accounts import routes as accounts_routes
from app.modules.accounts import services as accounts_services
from app.modules.actions import routes as actions_routes
from app.modules.aiexamples import routes as aiexamples_routes
from app.modules.audit import routes as audit_routes
from app.modules.auth import delegation
from app.modules.auth import routes as auth_routes
from app.modules.autopipe import policy as autopipe_policy
from app.modules.autopipe import routes as autopipe_routes
from app.modules.board import models as board_models
from app.modules.board import routes as board_routes
from app.modules.board import services as board_services
from app.modules.bundles import routes as bundles_routes
from app.modules.checks import routes as checks_routes
from app.modules.checks import services as checks_services
from app.modules.coreapi import routes as coreapi_routes
from app.modules.datasources import routes as datasources_routes
from app.modules.datasources import services as datasources_services
from app.modules.files import routes as files_routes
from app.modules.files import services as files_services
from app.modules.flows import routes as flows_routes
from app.modules.graph import calcroutes as graph_calc_routes
from app.modules.graph import cypherroutes as graph_cypher_routes
from app.modules.graph import routes as graph_routes
from app.modules.jobs import routes as jobs_routes
from app.modules.jobs import services as jobs_services
from app.modules.jobs import token_apply as jobs_token_apply
from app.modules.mentions import review as mentions_review
from app.modules.mentions import routes as mentions_routes
from app.modules.mentions import services as mentions_services
from app.modules.metrics import insight_routes as metrics_insight_routes
from app.modules.metrics import routes as metrics_routes
from app.modules.metrics import services as metrics_services
from app.modules.migration import routes as migration_routes
from app.modules.notices import routes as notices_routes
from app.modules.notifications import routes as notifications_routes
from app.modules.objects import attachments as objects_attachments
from app.modules.objects import auditview as objects_auditview
from app.modules.objects import documents as objects_documents
from app.modules.objects import lineage_review as objects_lineage_review
from app.modules.objects import misses as objects_misses
from app.modules.objects import proposal_review as objects_proposal_review
from app.modules.objects import proposals as objects_proposals
from app.modules.objects import quality as objects_quality
from app.modules.objects import review as objects_review
from app.modules.objects import routes as objects_routes
from app.modules.objects import services as objects_services
from app.modules.objects import undelete as objects_undelete
from app.modules.objects import watches as objects_watches
from app.modules.ontology import profile as ontology_profile
from app.modules.ontology import proposal_review as ontology_proposal_review
from app.modules.ontology import proposal_routes as ontology_proposal_routes
from app.modules.ontology import restriction_routes as ontology_restriction_routes
from app.modules.ontology import restriction_workspaces as ontology_restriction_workspaces
from app.modules.ontology import routes as ontology_routes
from app.modules.rdf import routes as rdf_routes
from app.modules.review import links as review_links
from app.modules.review import registry as review_registry
from app.modules.review import routes as review_routes
from app.modules.rules import routes as rules_routes
from app.modules.rules import services as rules_services
from app.modules.search import routes as search_routes
from app.modules.semantic import routes as semantic_routes
from app.modules.server import performance as server_performance
from app.modules.server import routes as server_routes
from app.modules.server import services as server_services
from app.modules.slides import routes as slides_routes
from app.modules.slides import services as slides_services
from app.modules.webhooks import routes as webhooks_routes
from app.modules.webhooks import services as webhooks_services
from app.modules.workspaces import routes as workspaces_routes
from app.modules.workspaces import services as workspaces_services
from app.schema_version import warn_if_behind
from app.shared import (
    access_log,
    events,
    extensions,
    ops,
    public_url,
    scopes,
    system_sources,
)
from app.shared.access_log import AccessLogMiddleware
from app.shared.errors import NotFound, code, register_error_handlers
from app.shared.read_override import ReadOverrideMiddleware
from app.shared.request_context import RequestIdMiddleware

logger = logging.getLogger(__name__)

API_PREFIX = "/api"


def _api_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix=API_PREFIX)

    @router.get("/health", tags=["system"])
    def health() -> dict[str, str | None]:
        # **버전을 함께 준다.** 원격에서 "지금 서버에 뭐가 깔렸나" 를 물을 수 있는
        # 유일한 자리다. 배포 뒤 확인도, 나중의 점검 스크립트도 여기를 본다.
        # 접두어 · 화면의 바탕 주소는 MCP 가 답에 「같은 조건의 화면」 을 붙이려고 읽는다 —
        # 바탕을 모르면(None) MCP 가 들어온 주소에 접두어를 붙인다. 둘 다 이미 사람에게 보이는
        # 주소라 로그인 없이 준다.
        return {
            "status": "ok",
            "version": version.current(),
            "app": settings.app_name,
            "slug": settings.app_slug,
            "base_path": settings.base_path,
            "public_url": public_url.screen_base(settings),
        }

    @router.get(
        "/health/ready",
        tags=["system"],
        responses={
            200: {"description": "준비됨 — DB 에 닿고 마이그레이션이 코드와 맞다"},
            503: {"description": "준비 안 됨 — `checks` 의 `ok: false` 가 까닭"},
        },
    )
    def health_ready() -> JSONResponse:
        # **준비됨**(ADR 0077) — 위의 살아 있음은 DB 가 끊겨도 200 이다. 배포 스크립트 · 감시는
        # 이것을 본다. 아니면 503 과 같은 모양의 본문(무엇이 아닌지) — 감시는 상태 코드를,
        # 사람은 `checks` 를 읽는다. 오류 봉투가 아닌 까닭: 준비됐을 때와 같은 모양이어야 둘을
        # 견준다.
        ready, checks = readiness.check(engine)
        return JSONResponse(
            status_code=200 if ready else 503,
            content={
                "status": "ready" if ready else "not_ready",
                "version": version.current(),
                "checks": [vars(one) for one in checks],
            },
        )

    # 모듈 라우터는 **여기서만** 모은다.
    router.include_router(auth_routes.router)
    router.include_router(accounts_routes.router)
    router.include_router(workspaces_routes.router)
    router.include_router(notices_routes.router)
    router.include_router(board_routes.router)
    # 여러 타입의 기록을 틀 한 장에 모아 본다 — 값은 열 때 센다(ADR 0037).
    router.include_router(slides_routes.router)
    router.include_router(webhooks_routes.router)
    router.include_router(datasources_routes.router)
    router.include_router(notifications_routes.router)
    router.include_router(files_routes.router)
    router.include_router(audit_routes.router)
    # 오래 걸리는 일(일괄 입력 · 내보내기)은 요청이 아니라 작업이다 — 워커가 돈다.
    router.include_router(jobs_routes.router)
    router.include_router(coreapi_routes.router)
    # 메타모델과 그 객체. **도메인이 아니라 메커니즘이다**(ADR 0005) —
    # 도메인은 여전히 이 저장소에 없고, 여기 정의로 얹힌다.
    # 정의 제안(ADR 0096) — 정의 라우터와 경로가 겹치지 않지만 먼저 둔다(`/ontology/{…}`).
    router.include_router(ontology_proposal_routes.router)
    router.include_router(ontology_restriction_routes.router)
    router.include_router(ontology_routes.router)
    # 문서(ADR 0053) — 객체 라우터보다 먼저(`/{type}/{id}/…` 의 넓은 경로에 먹히지 않게).
    router.include_router(objects_documents.router)
    # 지운 객체 · 되살리기(ADR 0106) — `/{type}/deleted` 가 상세(`/{type}/{id}`)에
    # 먹히지 않게 먼저.
    router.include_router(objects_undelete.router)
    router.include_router(objects_routes.router)
    # 기록을 미리 세어 둔 값 — 물으면 데이터로 바로 답한다(ADR 0013).
    router.include_router(metrics_routes.router)
    # 플랫폼이 스스로 지표를 훑어 찾은 결론 — 묻기 전에 알린다(ADR 0032).
    router.include_router(metrics_insight_routes.router)
    # 정의 · 객체 · 관계를 한 묶음으로 — 로컬 정제 도구(pipeline/)가 부른다.
    router.include_router(bundles_routes.router)
    # 데이터 이관(ADR 0104) — 시스템 관리자만. **토큰 범위를 등록하지 않는다**(아래 PAT 범위
    # 참고).
    router.include_router(migration_routes.router)
    router.include_router(graph_routes.router)
    # 밤 그래프 계산(ADR 0067) — 기대는 수 · 군집 · 비슷한 것 · 다리 역할.
    router.include_router(graph_calc_routes.router)
    router.include_router(graph_cypher_routes.router)
    # 정의 · 데이터를 RDF/OWL 로 — 추론은 바깥(또는 owlrl)이 한다. 플랫폼이 정본, RDF 는 사본.
    router.include_router(rdf_routes.router)
    router.include_router(search_routes.router)
    router.include_router(semantic_routes.router)
    router.include_router(server_routes.router)
    # 사람이 판단할 일을 한 곳에서 한꺼번에 — 원래 자리에서 읽어 모은다(ADR 0027).
    router.include_router(review_routes.router)
    # 사람이 맞다고 한 「질문 → 호출」 — 비슷한 질문의 예시로 AI 에게 돌려준다(ADR 0111).
    router.include_router(aiexamples_routes.router)
    # 사람이 뜻을 확인한 정의 · 지표 — 확인한 때의 지문과 지금을 견준다(ADR 0118).
    router.include_router(checks_routes.router)
    # 데이터 규칙 — 목록 조건을 밤마다 확인해 늘어난 위반만 알린다(ADR 0120).
    router.include_router(rules_routes.router)
    # 상태 흐름 — 선택 속성이 바뀔 수 있는 값의 걸음, 흐름 밖 변경의 기록(ADR 0121).
    router.include_router(flows_routes.router)
    # 행동 — 정해진 변경 여럿을 이름 하나로, 미리 보기 → 실행(ADR 0121 2단계).
    router.include_router(actions_routes.router)
    # 문서 속 이름 — 본문에 링크 없이 적힌 객체 이름을 찾아 사람이 연결한다(ADR 0122).
    router.include_router(mentions_routes.router)
    # 자동 파이프라인 — HWAX 포털 엔진에 과제 변경을 알리고, 해석 결과를 적는다(ADR 0124).
    router.include_router(autopipe_routes.router)

    # --- 확장의 라우터 ---------------------------------------------------
    # 코어는 확장을 import 하지 않는다. 이름으로 찾아 붙이는 자리가 여기 하나다.
    #
    # **번들에 든 확장은 전부 붙이고, 켜짐은 문이 판단한다.** 켜고 끄는 일이 화면으로
    # 옮겨 왔으므로(시스템 관리자 › 서버) 기동에서 라우터를 가릴 수 없다 — 운영은 워커가
    # 넷이라, 한 프로세스가 기동 때 본 값을 들고 있으면 넷이 서로 다른 답을 한다.
    # 꺼진 확장은 문이 404 로 답한다(`require_extension`).
    names = ext_loader.available()
    server_services.register_available(names)
    for name in names:
        gated = APIRouter(dependencies=[Depends(server_services.require_extension(name))])
        module = ext_loader.load(name)
        # 여기서 연 범위는 그 확장의 것 — 끄면 토큰 발급 목록에서 빠진다(`shared/scopes.py`).
        with scopes.owned_by(name):
            module.register(gated)
        # 하는 일 한 줄 — 자기소개 · 서버 화면이 이름 곁에 싣는다(코어는 확장을 모르므로
        # 여기서 넘긴다).
        server_services.register_description(name, getattr(module, "DESCRIPTION", ""))
        router.include_router(gated)

    # --- 여기에 도메인 라우터를 더한다 -----------------------------------
    #
    #   from app.modules.<name> import routes as <name>_routes
    #   router.include_router(<name>_routes.router)

    return router


def _register_extensions() -> None:
    """공통 화면에 무엇이 뜨는지 — **등록하지 않으면 안 뜬다.**

    홈의 「남은 일」, 서버 화면의 「쌓인 것」, 부서 삭제 확인의 참조 목록이
    여기서 정해진다. 도메인이 자기 표를 안 걸면 **부서를 지울 때 그 표는 아무 데도
    안 나타나고**, 사람은 아무것도 안 걸린 줄 안다.
    """
    extensions.register_maintenance(accounts_services.maintenance)
    extensions.register_stats(accounts_services.stats)
    extensions.register_stats(files_services.stats)
    # **백업이 오래되면 홈이 말한다.** 스케줄러가 죽어도 아무도 모르는 것이
    # 백업의 기본 실패 방식이고, 그 사실은 복구가 필요한 날에야 드러난다.
    extensions.register_maintenance(ops.maintenance)
    # **부서를 지울 때 첨부가 목록에 뜬다.** 안 걸면 사람은 아무것도 안 걸린 줄
    # 알고 지우려 하는데, FK 가 RESTRICT 라 서버가 500 을 낸다.
    extensions.register_workspace_reference(files_services.workspace_reference)
    # **부서를 지울 때 그 부서 소유의 객체가 목록에 뜬다.** 안 걸면 사람은
    # 아무것도 안 걸린 줄 알고 지우려 하는데, FK 가 RESTRICT 라 500 이 난다.
    extensions.register_workspace_reference(objects_services.workspace_reference)
    # **데이터 소스 · 함께 쓰는 저장한 분석 · 그 분석에 남긴 결과 · 홈의 지표도 뜬다**
    # (2026-12-19 점검). 데이터 소스는 FK 가 RESTRICT 라 안 걸면 500 이고, 지표의 셋은
    # CASCADE 라 안 걸면 부서와 함께 말없이 사라진다 — 둘 다 「지워도 잃는 자료가 없습니다」
    # 라고 말해 놓고서. 막는다 — 자료 이동으로 넘긴 뒤에 지운다.
    extensions.register_workspace_reference(datasources_services.workspace_reference)
    extensions.register_workspace_reference(metrics_services.workspace_reference)
    # **부서를 통폐합할 때 자료를 넘기는 길.** 안 걸면 그 표는 옮기기 화면에 안 뜨고,
    # 사람은 없어지는 부서를 비울 방법이 없어 삭제도 보관도 못 한다.
    extensions.register_workspace_content(objects_services.workspace_content)
    extensions.register_workspace_content(files_services.workspace_content)
    extensions.register_workspace_content(datasources_services.workspace_content)
    extensions.register_workspace_content(metrics_services.workspace_content)
    # 객체에 붙는 첨부 — 객체가 있나 · 고칠 수 있나 · 파일 칸인가 · 이미지만인가(ADR 0012).
    extensions.register_attachment_owner("objects", objects_attachments.owner)
    # 읽는 길도 — 그 객체를 지금 볼 수 있어야(지우지 않았고 열람 제한에 안 가려졌어야,
    # ADR 0112) 첨부의 목록 · 내용 · 미리보기가 열린다. 안 걸면 객체는 404 인데 파일은
    # id 만으로 받아진다.
    extensions.register_attachment_reader("objects", objects_attachments.readable)
    # 변경 이력(감사 목록)을 보는 사람의 눈으로 — 가린 칸의 값 · 못 보는 객체의 이름을
    # 뺀다(ADR 0112, 객체 이력과 같은 판정). 안 걸면 칸 규칙으로 못 보는 값이 부서 관리자의
    # 변경 이력에 선다.
    extensions.register_audit_view(objects_auditview.shown)
    # 객체를 병합하면 장표의 주제 · 고른 기록도 이긴 쪽으로(ADR 0106). 안 걸면 장표가 지운 진
    # 쪽을 들고 「주제가 없습니다」 를 말한다.
    extensions.register_object_merge(slides_services.move_on_merge)
    # 문서 속 이름(ADR 0122)도 — 진 쪽을 가리킨 「연결」 이 이긴 쪽의 「언급한 문서」 로 온다.
    extensions.register_object_merge(mentions_services.move_on_merge)
    # 게시글의 첨부 — 작성자가 자기 글에 붙이고 뗀다(ADR 0033). 안 걸면 첨부의 예전 규칙
    # (전역은 시스템 관리자만)이 걸려 작성자가 파일을 못 붙인다.
    extensions.register_attachment_owner(
        board_models.POST_TABLE, board_services.attachment_owner
    )
    extensions.register_stats(board_services.stats)
    # 데이터 품질 — 필수값 빈 것·고아·깨진 참조·이름 같은 것을 홈 「남은 일」 에.
    extensions.register_maintenance(objects_quality.maintenance)
    extensions.register_stats(objects_quality.stats)
    # **여러 번 찾았는데 못 찾은 이름 · 원천이 보낸 코드**(별칭 후보) — 한 번 친 오타는 세지
    # 않는다. 별칭으로 붙이면 다음부터 찾히는데, 그 목록을 여는 사람이 없으면 같은 것이 계속
    # 새로 만들어진다.
    extensions.register_maintenance(objects_misses.maintenance)
    # **검토함의 종류** — 사람의 판단을 기다리는 일을 원래 자리에서 읽어 모으는 제공자(ADR
    # 0027). 안 걸면 그 종류는 검토함에 안 뜨고, 홈 「남은 일」 의 그 줄도 원래 화면으로 간다.
    for provider in (
        *objects_review.PROVIDERS,
        *objects_lineage_review.PROVIDERS,
        *objects_proposal_review.PROVIDERS,
        *ontology_proposal_review.PROVIDERS,
        *review_links.PROVIDERS,
        *mentions_review.PROVIDERS,
    ):
        review_registry.register(provider)
    # **정의 제안**(ADR 0096) — 적용할 수 있는 사람(시스템 관리자)의 홈에 수를 띄운다.
    extensions.register_maintenance(ontology_proposal_review.maintenance)
    # **제안된 관계**(ADR 0042) — AI · 규칙이 남긴 것을 아무도 안 열면 영영 제안으로 남는다.
    # 확정할 수 있는 사람의 홈에 수를 띄우고, 누르면 검토함의 그 종류로 간다.
    extensions.register_maintenance(objects_proposals.maintenance)

    # `system` 타입이 비추는 원 표. **등록하지 않으면 그 타입은 만들 수 없다** —
    # 스키마의 `system_sources` 가 여기서 나온다. 승격한 전용 표도 여기 더한다.
    system_sources.register_system_source(workspaces_services.SYSTEM_SOURCE)
    system_sources.register_system_source(accounts_services.SYSTEM_SOURCE)

    # 변경 이벤트(감사 기록이 커밋된 뒤)를 웹훅이 듣는다.
    # 웹훅은 작업 안의 변경을 줄마다 받지 않고 작업이 끝난 뒤 요약 한 건으로
    # (`events.job_scope`).
    events.register_listener(webhooks_services.on_events, in_jobs="summary")
    # **지켜보는 사람에게도 같은 줄기로 간다.** 따로 심으면 두 벌이 되고, 두 벌은
    # 반드시 갈린다 — 감사에는 남는데 알림은 안 가는 변경이 생긴다.
    events.register_listener(objects_watches.on_events)
    extensions.register_stats(webhooks_services.stats)

    # **조용히 멎는 것들을 홈이 말한다.** 동기화 실패와 포기한 웹훅 전송은 지금까지
    # 각자의 표에만 적혔고, 그 화면을 여는 사람만 알았다 — 그리고 잘 도는 동안에는
    # 아무도 그 화면을 안 연다. 그것이 정기 작업의 기본 실패 방식이고, 백업을 같은
    # 이유로 이미 여기 걸어 두었다(ops.maintenance).
    extensions.register_maintenance(datasources_services.maintenance)
    extensions.register_stats(datasources_services.stats)
    extensions.register_maintenance(webhooks_services.maintenance)
    # 끝났는데 아무도 안 누른 계획 · 실패한 내 작업 · 멎은 워커. **워커가 죽으면 가져오기도
    # 웹훅도 멎는다** — 그 사실이 「작업」 화면 안에만 있으면 아무도 제때 모른다.
    extensions.register_maintenance(jobs_services.maintenance)
    extensions.register_stats(jobs_services.stats)
    # 계산에 실패했거나 오래 안 센 지표 — 밤의 타이머가 조용히 멎는 것은 같은 실패 방식이다.
    extensions.register_maintenance(metrics_services.maintenance)
    # 검증 뒤 바뀐 정의 · 지표(ADR 0118) — 확인한 사람이 다시 본다.
    extensions.register_maintenance(checks_services.maintenance)
    # 데이터 규칙의 위반(ADR 0120) — 고칠 수 있는 관리자에게. 부서 규칙은 부서 삭제 확인 ·
    # 통폐합에도 뜬다.
    extensions.register_maintenance(rules_services.maintenance)
    extensions.register_workspace_reference(rules_services.workspace_reference)
    extensions.register_workspace_content(rules_services.workspace_content)
    # 통폐합이 객체를 옮기면 두 부서 규칙의 다음 확인은 기준선 — 옮겨 온 객체의 오래된 위반은
    # 「새 위반」 이 아니다(규칙을 고르지 않고 객체만 옮겨도).
    extensions.register_workspace_moved(rules_services.workspace_moved)
    # 열람 제한(ADR 0112)의 「볼 수 있는 부서」 — 통폐합이 멤버만 옮기면 원본 부서만 적은
    # 규칙이 아무에게도 안 맞는다. 계획이 그것을 말하고, 고르면 받을 부서를 추가한다(미리
    # 선택하지 않는다 — 받을 부서의 구성원 모두에게 넓힌다). 부서가 모두 보관 · 0명인 규칙은
    # 홈에.
    extensions.register_workspace_content(ontology_restriction_workspaces.workspace_content)
    extensions.register_maintenance(ontology_restriction_workspaces.maintenance)
    extensions.register_stats(metrics_services.stats)
    # 플랫폼 자기소개의 자동 요약(ADR 0019) — 담긴 것 · 들어오는 곳 · 지표. 서버 모듈은
    # 모으기만 한다(도메인 표를 모른다).
    extensions.register_profile_facts(ontology_profile.facts)
    extensions.register_profile_facts(datasources_services.profile_facts)
    extensions.register_profile_facts(metrics_services.profile_facts)
    extensions.register_maintenance(server_services.maintenance)
    # **느린 요청 · 큰 응답**(ADR 0026) — 작업 목록 한 번이 93MB · 4.4초였던 것을 사용자가
    # 「화면이 느리다」 고 말하고 나서야 알았다(2026-10-09). 문턱을 넘은 경로가 홈에 뜬다.
    extensions.register_maintenance(server_performance.maintenance)

    # **기계 자격으로 온톨로지를 채우는 길**(3-d). 안 열면 PAT 로는 못 고친다 —
    # 기본이 「막힘」 이고, 그것이 맞는 기본값이다(shared/scopes.py).
    #
    # 정의와 데이터를 **가른다.** 정의를 바꾸는 것은 화면의 모양을 바꾸는 일이라
    # 데이터를 넣는 것과 무게가 다르다 — 한 범위로 묶으면 「객체만 넣게」 하려던
    # 토큰이 타입까지 지울 수 있다.
    scopes.register_write_scope("/api/ontology", "ontology:write")
    # **정의 제안은 객체 범위다**(ADR 0096) — 정의를 바꾸지 않고 쌓기만 한다. `ontology:write`
    # 가 없는 사람의 AI 도 제안을 낸다. 적용은 시스템 관리자가 검토함(`/api/review`)에서.
    scopes.register_write_scope("/api/ontology/proposals", "objects:write")
    scopes.register_write_scope("/api/objects", "objects:write")
    # 묶음은 객체를 쓴다. 정의가 들면 라우트가 ontology:write 를 더 묻는다.
    scopes.register_write_scope("/api/bundles", "objects:write")
    # 작업은 파일로 객체를 넣거나 내는 일이다 — 같은 범위. 정의가 든 묶음의 적용은 넣을 때
    # 적어 둔 `needs_scope` 를 apply 라우트가 다시 묻는다.
    scopes.register_write_scope("/api/jobs", "objects:write")
    # 첨부 — 객체에 붙이는 일은 객체를 고치는 일이다(MCP 의 업로드 티켓도 이 범위).
    scopes.register_write_scope("/api/attachments", "objects:write")
    # **내보내기는 읽기다.** 작업 한 줄을 남기니 표로는 쓰기지만, 하는 일은 「가진 것을 파일로
    # 받기」 다 — 받아만 가는 쪽(허브에서 정의를 받는 쌍둥이 · 바깥 시스템)에 쓰기 토큰을
    # 주게 하지 않는다. 실측: 쌍둥이 리허설에서 `read` 토큰이 묶음 내보내기에 403 을 받았다.
    for pattern in (
        "/api/ontology/export",
        "/api/bundles/export",
        "/api/objects/*/export",
        "/api/objects/*/relations/export",
        # 전수 집계를 작업으로(ADR 0079) — 세어서 결과 파일을 주기만 한다.
        "/api/objects/*/census/job",
        # 결과 파일을 브라우저가 바로 받는 한 번 쓰는 표(ADR 0104) — 받기와 같은 읽기다.
        "/api/jobs/*/download-ticket",
    ):
        scopes.register_read_only_post_pattern(pattern)
    # **이름 풀기도 읽기다.** POST 인 이유는 이름을 오백 개까지 담기 때문이고(주소에 넣을 수
    # 없다), 하는 일은 「이 이름이 어느 것인지 묻기」 다. 쓰기로 두면 **보내기 전에 미리
    # 물어보는** 도구가 쓰기 토큰을 들어야 한다 — 그 토큰은 실수로 넣을 수도 있다.
    scopes.register_read_only_post_pattern("/api/objects/*/resolve-many")
    # **SPARQL 도 읽기다.** POST 인 이유는 질의가 길어서(주소에 못 넣는다)이고, 하는 일은
    # 「묻기」 다 — `SELECT` · `ASK` 만 받고 쓰는 말(INSERT · DELETE …)과 바깥 호출은 경로가
    # 거절하며, 질의는 메모리에 세운 사본 그래프에서 돌아 DB 를 바꿀 길이 없다. 안 열면 읽기
    # 토큰으로 들어온 AI(MCP `rdf_query`)가 여러 타입을 잇는 물음을 못 묻는다.
    scopes.register_read_only_post("/api/rdf/query")
    # 바깥 SPARQL 도구의 창구(SPARQL 1.1 Protocol)도 같다 — 질의가 길면 POST 로 보낸다.
    scopes.register_read_only_post("/api/rdf/sparql")
    # **Cypher 도 읽기다** — 그래프 사본(Neo4j)에 읽기 세션(`READ_ACCESS`)으로 묻고,
    # 계획(`EXPLAIN`)이 읽기가 아니면 거절하며 트랜잭션은 되돌린다(`graph/cypher.run`).
    # SP 의 DB 는 안 만진다. 안 열면 토큰으로 들어온 AI(MCP `graph_query(action="query")`)
    # 는 **어떤 범위로도** 못 물었다 — 등록 안 된 POST 라 AUTH-105.
    scopes.register_read_only_post("/api/graph/cypher")
    # 태그 묶음과 비슷한 기록(`POST /api/objects/{타입}/similar`) — 태그를 본문에 싣는 묻기다.
    # 안 열면 `objects:write` 를 요구해, 읽기 토큰의 AI 는 「전에 비슷한 것」 을 못 찾았다.
    scopes.register_read_only_post_pattern("/api/objects/*/similar")
    # **바깥 시스템에 주는 토큰은 코어만 읽는다.** `read` 를 주면 그 계정이 볼 수 있는 전부가
    # 나간다 — 연동 하나 때문에 사내 전체를 여는 일이 된다.
    scopes.register_read_scope("/api/core", coreapi_routes.SCOPE)
    # 동기화는 객체를 넣는 일이다 — 같은 범위. 소스 정의 자체는 시스템 관리자만.
    scopes.register_write_scope("/api/datasources", "objects:write")
    # 데이터 규칙(ADR 0120) — 쓰기를 막지 않고 세기만 하는 조건이라 객체 범위다. 누가 만드나
    # (관리자)는 라우트가 보고, 토큰의 저장은 미리 본 그 내용(`confirm`)에만 묶인다. 미리
    # 보기는    # 세어 보이기만 하는 읽기다.
    scopes.register_write_scope("/api/data-rules", "objects:write")
    scopes.register_read_only_post("/api/data-rules/preview")
    # 상태 흐름(ADR 0121)은 타입 정의의 일부다 — 정의 범위. 정하기는 시스템 관리자만(라우트),
    # 미리 보기는 지난 기록에 대어 보는 읽기다.
    scopes.register_write_scope("/api/state-flows", "ontology:write")
    scopes.register_read_only_post("/api/state-flows/preview")
    # 행동(ADR 0121 2단계) — 정하기는 정의 범위(시스템 관리자만, 라우트), 객체에서 실행하기는
    # 객체를 바꾸는 일이라 객체 범위다. 미리 보기는 해 보고 되돌리는 읽기다. 토큰의 실행은 미리
    # 본 그 내용(`confirm`)에만 묶인다.
    scopes.register_write_scope("/api/object-actions", "ontology:write")
    scopes.register_write_scope("/api/object-actions/objects", "objects:write")
    scopes.register_read_only_post_pattern("/api/object-actions/objects/*/*/preview")
    # 그러나 **정의를 바꾸는 두 자리는 정의 범위다** — RA 보고서 기록 타입 만들기와 코어 구독
    # (허브의 정의를 받아 적용 · 보류된 정의 변경 승인). 전에는 `objects:write` 만 받은 토큰이
    # 이 길로 타입 · 칸을 만들었다(「객체만 넣게」 하려던 토큰).
    scopes.register_write_scope("/api/datasources/ra-report-type", "ontology:write")
    scopes.register_write_scope("/api/datasources/core-subscriptions", "ontology:write")
    # 지표 정의는 화면의 모양을 정하는 일이라 정의 범위다. 계획은 POST 지만 읽기다.
    scopes.register_write_scope("/api/metrics", "ontology:write")
    # 플랫폼의 자기소개 — 에이전트가 이 글로 어느 플랫폼에 물을지 고른다. 서버 화면의 다른 쓰기
    # (확장 켜기)는 토큰에 열지 않는다.
    scopes.register_write_scope("/api/server/profile", "ontology:write")
    scopes.register_read_only_post("/api/metrics/plan")
    # **경보의 「지금 확인」 도 읽기다**(`POST /api/metrics/{slug}/alerts/{id}/check`) —
    # 지금 셀에서 결론을 세어 보이기만 하고 적지도 알리지도 않는다(`alert_routes`). 안
    # 열면 읽기 도구(MCP `metric_alerts(check=True)`)가 `read` 만 고른 토큰으로 AUTH-0106 을
    # 받았다 — 읽기 하나를 위해 정의까지 고칠 수 있는 토큰을 새로 만들게 된다(2026-12-19
    # 점검). 사람마다 하는 쓰기(경보 걸기 · 고치기, 분석 저장 · 결과 남기기, 알림 받기)는
    # 그대로 지표 아래 쓰기라 `ontology:write` 다 — 그 삭제는 토큰이면 시스템 관리자만(아래).
    scopes.register_read_only_post_pattern("/api/metrics/*/alerts/*/check")
    # 검토함의 적용 · 복원은 객체를 고치는 일이다 — 같은 범위. 미리 보기는 POST 지만 읽기다
    # (결정 수백 개를 본문에 싣는다).
    scopes.register_write_scope("/api/review", "objects:write")
    # 문서 속 이름(ADR 0122)의 쓰기(`/api/mentions` — 연결 · 아님 · 지금 찾기 · 설정)는
    # **등록하지 않는다** — 토큰은 「화면에서 하세요」 를 받는다. AI 는 검토함의 종류 「문서 속
    # 이름」 으로 정한다(위 `/api/review` — 미리 보기를 사람이 확인한 뒤).
    scopes.register_read_only_post("/api/review/plan")
    # 자동 파이프라인(ADR 0124) — 엔진의 서비스 계정은 이 둘만 받는다(`autopipe/policy.py`).
    # 읽기(변경 목록 · profile · 상태 · 결과 봉투)는 좁은 읽기로, 확인은 POST 지만 읽기다.
    # 결과 기록은 `autopipe:submit` — 사람의 위임 토큰에는 싣지 않는다(서비스 계정만 쓴다).
    # 서버 화면(`/setup` · `/settings` · `/result-type`)은 시스템 관리자만(라우트)이다.
    scopes.register_read_scope("/api/autopipe", autopipe_policy.READ_SCOPE)
    scopes.register_read_only_post("/api/autopipe/check")
    scopes.register_write_scope("/api/autopipe/runs", autopipe_policy.SUBMIT_SCOPE)
    # 엔진이 2분마다 묻는 두 길 — 요청 시간 기록에서 뺀다(접근 로그는 GET 을 원래 안 남긴다).
    access_log.register_polling_route("/api/autopipe/changes")
    access_log.register_polling_route("/api/autopipe/runs/{run_ref}/status")
    # 장표는 기록을 모아 보는 글이다 — 객체를 넣는 범위와 같다. 틀은 시스템 관리자만이라 토큰의
    # 범위가 있어도 사람의 권한이 막는다. 틀의 미리 보기는 POST 지만 읽기다.
    scopes.register_write_scope("/api/slides", "objects:write")
    scopes.register_read_only_post("/api/slides/templates/preview")
    # 눈여겨볼 것의 처리(그만 보기 · 지금 훑기 · 지표마다 끄기)는 지표 정의와 같은
    # 범위다 — 모두 되돌릴 수 있고 사람의 권한(시스템 관리자)이 그대로 막는다. 처음에는
    # 관리의 쓰기라 토큰에 열지 않았다 — 그러면 결론을 읽는 AI 가 사람이 「확인함」 이라
    # 한 것을 내리지 못한다(2026-10-25 사용자 결정, ADR 0032).
    scopes.register_write_scope("/api/insights", "ontology:write")
    # 검증된 호출 예시(ADR 0111) — 저장 · 삭제는 그 설치의 모든 AI 를 끌고 가는 일이라 정의와
    # 같은 범위다. 사람의 권한(시스템 관리자)이 그대로 막는다.
    scopes.register_write_scope("/api/call-examples", "ontology:write")
    # **데이터 이관(`/api/migration`, ADR 0104)은 일부러 열지 않는다** — 설치의 데이터 전부를
    # 파일로 내보내거나 덮어쓰는 일이라 사람이 화면에서(시스템 관리자) 하거나 서버에서
    # `scripts/migration.py` 로 한다. 열지 않았으므로 어떤 토큰으로도 그 POST 는 막힌다.
    # `import` 는 POST 지만 `dry_run` 이면 아무것도 안 바꾼다. 그래도 **읽기로
    # 열지 않는다** — 같은 경로가 적용도 하기 때문이다. 읽기 토큰은 `schema` 로
    # 본다.
    _register_token_admin_only()

    # --- 여기에 도메인 확장을 더한다 ---------------------------------------
    #
    #   extensions.register_stats(equipment_services.stats)
    #   extensions.register_maintenance(equipment_services.maintenance)
    #   extensions.register_workspace_reference(equipment_services.workspace_reference)
    #   extensions.register_workspace_content(equipment_services.workspace_content)
    #
    # PAT 범위도 같은 자리에서 연다. **안 열면 기계 자격으로 못 고친다** —
    # 그것이 맞는 기본값이다(shared/scopes.py).
    #
    #   scopes.register_write_scope("/api/equipment", "equipment:write")
    #   scopes.register_read_only_post("/api/search/")


#: **토큰이면 시스템 관리자만** 하는 쓰기 — MCP 의 위험 도구(`DESTRUCTIVE_TOOLS`, ADR 0030)가
#: 부르는 REST 자리. 범위가 있어도, 부서 관리자가 화면에서는 할 수 있어도 토큰으로는 막는다
#: (`shared/auth.py` 의 `_enforce_token_admin_only`). MCP 에서만 막던 때는 같은 토큰으로
#: REST 를 바로 부르면 그대로 됐다(2026-12-05 점검). 정의의 쓰기는 사람에게도 시스템
#: 관리자만이라 바뀌는 것이 없지만, 목록이 위험 도구와 한 줄씩 맞게 함께 적는다.
#:
#: **일부러 뺀 것** — 묶음 되돌리기(`/api/bundles/runs/{id}/undo`)는 정제 키트의 `run_undo` ·
#: 명령 창의 `undo --apply` 가 쓰고(ADR 0100), 확장의 API(`/api/ext/…`)는 확장이 제 범위로 연다
#: (MCP 의 `extension_call` 은 그대로 막는다). 계획의 적용은 키트가 넣는 종류만 연다
#: (`jobs.token_apply`).
_TOKEN_ADMIN_ONLY: tuple[tuple[str, str], ...] = (
    # 객체 — 삭제(하나 · 여럿 · 참조를 비우고 작업으로) · 병합 · 복원 · 관계 해제 · 일괄 수정
    ("DELETE", "/api/objects/*/*"),
    ("POST", "/api/objects/*/bulk-delete"),
    ("POST", "/api/objects/*/*/detach/job"),
    ("POST", "/api/objects/*/*/merge"),
    ("POST", "/api/objects/*/*/merge/job"),
    ("POST", "/api/objects/*/*/restore"),
    ("DELETE", "/api/objects/*/*/relations/*"),
    ("POST", "/api/objects/*/bulk-edit"),
    ("POST", "/api/objects/*/bulk-edit/*/undo"),
    ("DELETE", "/api/attachments/*"),
    # 정의 — 삭제 · 스냅샷 복원 · 종류 변경 · 고를 값 이름 변경 · 키 · slug 변경 · 옮기기
    ("DELETE", "/api/ontology/groups/*"),
    ("DELETE", "/api/ontology/types/*"),
    ("DELETE", "/api/ontology/interfaces/*"),
    ("DELETE", "/api/ontology/relation-types/*"),
    ("DELETE", "/api/ontology/types/*/properties/*"),
    ("DELETE", "/api/ontology/interfaces/*/properties/*"),
    ("POST", "/api/ontology/snapshots/*/restore"),
    ("POST", "/api/ontology/*/*/properties/*/retype"),
    ("POST", "/api/ontology/*/*/properties/*/retype/job"),
    ("POST", "/api/ontology/*/*/properties/*/rename-option"),
    ("POST", "/api/ontology/*/*/properties/*/rename-option/job"),
    ("POST", "/api/ontology/types/*/rename"),
    ("POST", "/api/ontology/types/*/properties/*/rename-key"),
    ("POST", "/api/ontology/types/*/properties/*/rename-key/job"),
    ("POST", "/api/ontology/types/*/move"),
    ("POST", "/api/ontology/types/*/move/job"),
    # 작업 — 여럿 한 번에 적용 · 취소, 작업 파일 정리
    ("POST", "/api/jobs/apply"),
    ("POST", "/api/jobs/*/cancel"),
    ("POST", "/api/jobs/cancel"),
    ("POST", "/api/jobs/maintenance/purge"),
    # 검토함 — 적용 · 일괄 처리 · 묶음 복원
    ("POST", "/api/review/apply"),
    ("POST", "/api/review/bulk"),
    ("POST", "/api/review/batches/*/undo"),
    # 설정 삭제 — 지표 · 경보 · 저장한 분석 · 데이터 소스 · 저장된 뷰 · 장표 · 장표 틀. `*` 는
    # 마디 하나라 지표의 모양(`/api/metrics/*`)이 그 아래 자리를 덮지 않는다 — 저장한
    # 분석(ADR 0118)이 이 목록보다 늦게 생기면서 빠져, MCP 의 `config_delete` 만 막고 같은
    # 토큰의 REST 는 열려 있었다(2026-12-19 점검).
    ("DELETE", "/api/metrics/*"),
    ("DELETE", "/api/metrics/*/alerts/*"),
    # 저장한 분석을 지우면 거기 남긴 결과(ADR 0119 — 그때 센 답이라 다시 셀 수 없다)도 함께
    # 사라진다. 남긴 결과 하나의 삭제는 MCP 도구가 부르지 않지만 되살릴 길이 없기는 같다.
    # 남기기(`POST …/results`)는 그대로 정의 쓰기 범위의 토큰에 열려 있다(ADR 0118).
    ("DELETE", "/api/metrics/*/saved-analyses/*"),
    ("DELETE", "/api/metrics/*/saved-analyses/*/results/*"),
    ("DELETE", "/api/datasources/*"),
    ("DELETE", "/api/objects/*/views/*"),
    ("DELETE", "/api/slides/*"),
    ("DELETE", "/api/slides/templates/*"),
    # 데이터 규칙의 수정 · 삭제(ADR 0120) — 토큰의 저장은 미리 본 내용에만 묶이므로, 그 밖의
    # 바꾸기는 사람이 화면에서(시스템 관리자의 토큰만 예외).
    ("PATCH", "/api/data-rules/*"),
    ("DELETE", "/api/data-rules/*"),
    # 상태 흐름의 삭제(ADR 0121) — 흐름 밖 변경의 기록도 함께 간다.
    ("DELETE", "/api/state-flows/*"),
    # 행동의 수정 · 삭제(ADR 0121 2단계) — 정의 범위의 토큰이라도 바꾸기는 사람이 화면에서.
    ("PATCH", "/api/object-actions/*"),
    ("DELETE", "/api/object-actions/*"),
)


def _register_token_admin_only() -> None:
    for method, pattern in _TOKEN_ADMIN_ONLY:
        if pattern == "/api/objects/*/*":
            # 관계 제안의 철회(`DELETE /api/objects/relation-proposals/{id}`)는 같은 모양의
            # 고정 경로다 — 지우기가 아니다(타입 slug 에는 `-` 가 못 든다).
            scopes.register_token_admin_only(
                method, pattern, unless=lambda _db, got: got[0] == "relation-proposals"
            )
        else:
            scopes.register_token_admin_only(method, pattern)
    # 한 건 적용 — 정제 키트가 사람의 확인 뒤에 넣는 종류(묶음 가져오기 · 되돌리기 · 문서
    # 올리기)만 관리자가 아니어도 연다.
    scopes.register_token_admin_only(
        "POST", "/api/jobs/*/apply", unless=jobs_token_apply.kit_may_apply
    )


#: `index.html` 의 확장 메타에 박아 두고 요청마다 바꿔 끼우는 자리.
_EXTENSIONS_TOKEN = "__APP_EXTENSIONS__"


def _enabled_meta(db: Session, settings: Settings) -> str:
    """화면에 심을 켜진 확장 목록.

    **DB 를 못 읽어도 화면은 떠야 한다.** 여기서 터지면 로그인 화면조차 안 뜨고,
    그러면 사람은 원인을 볼 자리가 없다 — 그때는 `.env` 의 기본값으로 그린다.
    """
    try:
        return ",".join(server_services.enabled_names(db))
    except SQLAlchemyError:
        logger.warning("확장 켜짐을 DB 에서 못 읽었습니다 — .env 기본값으로 화면을 그립니다.")
        return ",".join(settings.extension_names)


def _mount_spa(app: FastAPI, settings: Settings) -> None:
    dist = settings.frontend_dist
    index = dist / "index.html"
    if not index.exists():
        logger.info("frontend dist 없음 (%s) — API만 서빙합니다.", dist)
        return

    # 해시가 붙은 자산은 오래 캐시해도 안전하다.
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    # **접두어를 화면에 심는다.** 빌드는 접두어를 모르고(`base: "./"`), 브라우저는
    # `<base href>` 로 자산 주소를, `<meta name="app-base">` 로 API · 라우터 주소를 푼다.
    # 그래서 같은 이미지가 `/` 에서도 `/plm/` 에서도 뜬다 — 접두어는 배포 설정(.env)이지
    # 빌드가 아니다.
    # **이름도 심는다.** 번들 하나로 여러 플랫폼을 띄우므로 화면은 자기가 무슨 플랫폼인지
    # 빌드로는 모른다 — `<meta name="app-name">` 들이 말해 주고, 없을 때(개발 서버)만
    # 화면의 기본값이 쓰인다. `<title>` 도 여기서 바꾼다.
    base = settings.base_path
    metas = "\n    ".join(
        f'<meta name="{key}" content="{html_escape(value)}" />'
        for key, value in (
            ("app-base", base),
            ("app-name", settings.app_name),
            ("app-slug", settings.app_slug),
            ("app-tagline", settings.app_tagline),
            # **MCP 주소.** 비어 있으면 화면이 짐작한다(앱 포트 +2 · 프록시 뒤면 접두어).
            # 짐작이 안 되는 구성에서만 채운다 — `.env` 의 `MCP_PUBLIC_URL`, 포털 뒤면
            # `<포털>/<id>-mcp/mcp`(`public_url.mcp_url` — 화면의 짐작은 앱으로 가는 길이다).
            ("app-mcp", public_url.mcp_url(settings)),
            # **HWAX 포털로 로그인**(ADR 0028) — 로그인 화면이 이 주소가 있을 때만 단추를 낸다.
            # 받는 쪽(`PORTAL_JWKS_URL`)이 꺼져 있으면 비운다: 단추를 누른 사람이 포털을 돌아
            # 콜백의 404 JSON 을 보게 된다.
            (
                "app-portal-launch",
                settings.portal_launch_url.strip() if settings.portal_jwks_url.strip() else "",
            ),
            # **포털 안에서 열렸을 때의 자동 로그인**(ADR 0028) — 화면이 포털의 표준 launch
            # (`/systems/<id>/launch`)를 부를 타일 id. 타일 id = audience(기본 slug)다. 받는
            # 쪽이 꺼져 있으면 비운다 — 그때 화면은 자동 로그인을 시도하지 않는다.
            (
                "app-portal-system",
                settings.portal_audience.strip() if settings.portal_jwks_url.strip() else "",
            ),
            # **이 자리는 요청마다 채운다.** 켜짐이 화면에서 바뀌므로(시스템 관리자 ›
            # 서버) 기동 때 박아 두면 재시작까지 옛 메뉴가 붙는다.
            ("app-extensions", _EXTENSIONS_TOKEN),
        )
    )
    html = index.read_text(encoding="utf-8").replace(
        "<head>", f'<head>\n    <base href="{base}/" />\n    {metas}', 1
    )
    title = f"<title>{html_escape(settings.app_name)}</title>"
    html = re.sub(r"<title>.*?</title>", title, html, count=1)

    # response_model=None — 이 경로는 스키마에 나오지 않으므로 응답 모델이 필요
    # 없다. 반환 애노테이션에 Union 을 쓰면 FastAPI 가 모델을 만들려다 기동에
    # 실패하므로, 여기는 앞으로도 단일 Response 타입으로 둔다.
    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa(full_path: str, db: Session = Depends(get_db)) -> HTMLResponse:
        # /api 아래는 위에서 이미 매칭됐어야 한다. 여기 닿았다면 없는 엔드포인트다.
        # index.html 을 돌려주면 프론트가 200 HTML 을 JSON 으로 파싱하려다 실패해
        # 원인이 흐려지므로, 명시적으로 404 를 준다. 응답 본문은 직접 만들지 않고
        # 오류 핸들러에 맡긴다 — 그래야 request_id 와 로그가 함께 남는다.
        if full_path.startswith("api/"):
            raise NotFound(
                code("COMMON", 404),
                "존재하지 않는 엔드포인트입니다.",
                details={"path": f"/{full_path}"},
            )
        # index.html 은 캐시하지 않는다. 배포 후 사용자가 옛 index 를 들고 있으면
        # 사라진 청크를 요청하게 된다.
        return HTMLResponse(
            html.replace(_EXTENSIONS_TOKEN, _enabled_meta(db, settings)),
            headers={"Cache-Control": "no-store"},
        )

    logger.info("SPA 서빙: %s", dist)


def _secret_problem(value: str, *, default: str | None = None) -> str | None:
    """운영에 못 쓰는 비밀이면 까닭 — 기본값 · 예시의 자리표(`REPLACE_…`). 둘 다 공개 저장소에
    있어 **누구나 아는 값**이다."""
    if default is not None and value == default:
        return "기본값입니다"
    if value.strip().upper().startswith("REPLACE_"):
        return f"예시 파일의 자리표 그대로입니다({value.strip()})"
    return None


def _secret_short(value: str) -> str | None:
    """짧은 비밀이면 까닭 — **막지 않고 경고만 한다.** 하한은 위임 비밀의 진단과 같은 값이다
    (`delegation.SECRET_MIN_CHARS` — 32자). `deploy.sh` 는 `token_urlsafe(48)` · `openssl rand
    -hex 32`(둘 다 64자)를 만든다."""
    least = delegation.SECRET_MIN_CHARS
    if len(value.strip()) < least:
        return f"{len(value.strip())}자로 짧습니다(권장 {least}자 이상)"
    return None


def _guard_production_secrets(settings: Settings) -> None:
    """운영에서 **누구나 아는** 비밀(기본값 · 예시의 자리표)로 뜨는 것을 막는다.

    기본값이 그대로 배포되면 누구나 access 토큰을 위조할 수 있다. **경고 로그는
    아무도 읽지 않으므로 기동 자체를 거부한다.** 기본값만 보던 때는 예시 파일의 자리표
    (`REPLACE_WITH_RANDOM_48_CHAR_SECRET` — 저장소가 공개라 누구나 안다)로도 운영이 떴다
    (2026-12-05 점검). 개발(`APP_ENV=development`)은 그대로 뜬다.

    게이트웨이 위임 비밀(`HEAX_SSO_SECRET`)도 같다 — 그 비밀을 아는 쪽은 **아무 사람의
    이메일로** 그 사람 명의의 토큰을 받는다(ADR 0028). 비우면 위임이 꺼질 뿐이라 비운 것은
    막지 않고, 적었는데 자리표면 막는다.

    **짧은 값(32자 미만)은 막지 않고 경고만 남긴다**(v0.4.112 는 막았다 — 2026-12-06 되돌림).
    짧아도 난수면 위조가 어렵고, 위임 비밀은 포털과 함께 쓰는 값이라 이 설치 혼자 못 바꾼다 —
    막으면 그 설치는 포털 담당과 맞출 때까지 갱신이 멈춘다. 위임 비밀이 짧으면 서버 화면의
    「HWAX 포털 로그인」 도 경고한다(`delegation.problems`), `deploy/env-check.sh` 도 경고다.
    """
    if settings.app_env != "production":
        return
    problem = _secret_problem(
        settings.jwt_secret, default=Settings.model_fields["jwt_secret"].default
    )
    if problem:
        raise RuntimeError(
            f"JWT_SECRET 이 {problem}. .env 에 난수 값(예: python3 -c 'import secrets; "
            "print(secrets.token_urlsafe(48))')을 넣고 다시 시작하세요."
        )
    sso = settings.heax_sso_secret
    problem = _secret_problem(sso) if sso.strip() else None
    if problem:
        raise RuntimeError(
            f"HEAX_SSO_SECRET 이 {problem}. openssl rand -hex 32 로 다시 만들어 .env 에 넣고 "
            "포털 담당에게 다시 전한 뒤 시작하세요(게이트웨이 위임을 안 쓰면 그 줄을 "
            "비웁니다)."
        )
    short = _secret_short(settings.jwt_secret)
    if short:
        logger.warning(
            "JWT_SECRET 이 %s — 그대로 뜨지만 난수 64자로 바꾸기를 권합니다"
            "(python3 -c 'import secrets; print(secrets.token_urlsafe(48))', "
            "바꾸면 전원이 다시 로그인합니다).",
            short,
        )
    short = _secret_short(sso) if sso.strip() else None
    if short:
        logger.warning(
            "HEAX_SSO_SECRET 이 %s — 그대로 뜨지만 openssl rand -hex 32 로 다시 만들어 포털 "
            "담당과 함께 바꾸기를 권합니다.",
            short,
        )


def _guard_writable_paths(settings: Settings) -> None:
    """쓸 수 있어야 하는 곳에 쓸 수 있나 — **로그를 열기 전에 본다.**

    컨테이너 루트는 읽기 전용이다. 이 경로들이 bind-mount 밖을 가리키면 앱은
    `[Errno 30] Read-only file system` 으로 죽는데, **그 메시지는 무엇을 고쳐야
    하는지 말해 주지 않는다** — 실측으로 겪었다: `.env` 에 `LOG_DIR` 이 없어서
    기본값인 이미지 안 경로로 떨어졌고, 트레이스백은 `pathlib.mkdir` 을 가리켰다.

    로그 설정보다 **먼저** 부른다. 로그를 여는 것 자체가 첫 번째 쓰기라서, 그
    뒤에 두면 이 검사가 영영 안 돈다.
    """
    targets = (
        ("LOG_DIR", settings.log_dir),
        ("FILESTORE_DIR", settings.filestore_dir),
    )
    for label, path in targets:
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write-probe"
            probe.touch()
            probe.unlink()
        except OSError as failure:
            raise RuntimeError(
                f"{label} 에 쓸 수 없습니다: {path} ({failure.strerror})\n"
                f"\n"
                f"컨테이너로 돌고 있다면 그 경로가 bind-mount 밖입니다. "
                f"systemd 유닛의 --bind 대상과 이 값이 같아야 합니다 "
                f"(이미지는 /data/logs · /data/filestore 를 기본으로 둡니다).\n"
                f"호스트에서 돌고 있다면 그 폴더의 소유자와 권한을 확인하세요."
            ) from failure


class PrefixMiddleware:
    """접두어(`/<slug>`)가 **없이** 온 요청에 접두어를 붙여 준다.

    Starlette 는 `root_path` 가 경로에 **붙어 있다**고 본다 — 라우트 매칭은 붙어 있으면
    떼고 없으면 그대로 두지만, 정적 파일 마운트는 붙어 있어야만 찾는다(없으면
    `/assets/…` 가 404 — 실측). 그런데 앞의 nginx 는 접두어를 떼고 넘기는 쪽이 흔하고,
    직접 붙는 확인은 붙인 채로 온다. 어느 쪽이든 되게 여기서 모양을 하나로 맞춘다.
    """

    def __init__(self, app: ASGIApp, base_path: str) -> None:
        self.app = app
        self.base = base_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.base and scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path != self.base and not path.startswith(self.base + "/"):
                scope = dict(scope)
                scope["path"] = self.base + path
                if scope.get("raw_path"):
                    scope["raw_path"] = self.base.encode() + scope["raw_path"]
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    settings = get_settings()
    # **로그보다 먼저다.** 로그를 여는 것이 첫 번째 쓰기다.
    _guard_writable_paths(settings)
    setup_logging(settings)
    _guard_production_secrets(settings)

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=version.current(),
        # 문서 화면은 기본값을 끄고 직접 붙인다(`api_docs`) — 기본값은 화면 파일을 CDN 에서
        # 받아 폐쇄망에서 흰 화면이었고, ReDoc 은 `/api` 밖이라 nginx 뒤에서 닿지도 않았다.
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        # 앞의 nginx 가 `/<slug>` 를 떼고 넘기므로 문서 · 리다이렉트가 만드는 주소에 접두어를
        # 다시 붙여야 한다 — root_path 가 그 자리다.
        root_path=settings.base_path,
    )

    # 순서가 중요하다. add_middleware 는 **나중에 더한 것이 바깥**이므로 아래 두
    # 줄은 RequestId(바깥) -> AccessLog(안쪽) 이 된다. 접근 로그가 요청 id 를
    # 읽으려면 그 id 가 먼저 설정돼 있어야 한다.
    # 맨 안쪽 — 긴 읽기(POST + `X-HTTP-Method-Override: GET`)를 같은 GET 경로로 돌린다. 접근
    # 로그 · 요청 id 는 바깥에서 온 그대로(POST) 본다.
    app.add_middleware(ReadOverrideMiddleware, api_prefix=API_PREFIX)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
    # 맨 바깥 — 접근 로그도 접두어가 붙은 한 가지 모양으로 본다.
    app.add_middleware(PrefixMiddleware, base_path=settings.base_path)

    # 요청 처리 밖에서 DB 를 쓰는 곳(접근 로그)이 참조한다. 테스트는 이 값을 자기
    # DB 로 바꿔 끼운다.
    app.state.session_factory = SessionLocal
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    register_error_handlers(app)
    _register_extensions()
    app.include_router(_api_router(settings))
    api_docs.mount(app, f"{API_PREFIX}/docs")
    api_docs.install(app)

    # SPA catch-all 은 반드시 API 라우터 · 문서 화면 뒤에 등록한다.
    _mount_spa(app, settings)

    # **DB 가 코드보다 뒤처져 있으면 여기서 말한다.** 안 그러면 사람은 화면의 500
    # 으로 먼저 만나는데, 거기엔 원인이 안 적힌다.
    warn_if_behind(engine)

    logger.info(
        "%s (%s) 기동 (env=%s, 확장 번들=%s, .env 기본=%s)",
        settings.app_name,
        settings.app_slug,
        settings.app_env,
        ",".join(ext_loader.available()) or "없음",
        # **켜짐은 DB 가 답한다** — 기동 때는 DB 를 안 보므로 기본값만 적는다.
        ",".join(settings.extension_names) or "없음",
    )
    return app


app = create_app()
