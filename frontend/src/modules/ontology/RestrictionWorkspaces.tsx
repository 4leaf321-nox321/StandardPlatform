/**
 * 열람 제한의 「볼 수 있는 부서」 — 부서마다 보관인가 · 구성원 몇 명(ADR 0112 보강, 2026-12-19 점검).
 *
 * 규칙은 부서를 id 로 적고 지금 그 부서의 구성원만 본다. 통폐합으로 멤버를 받을 부서로 옮기거나
 * 부서를 보관해도 이름만 보이면 「볼 수 있는 부서: 구매팀」 이 멀쩡해 보인다 — 옮겨 간 사람들은
 * 그날부터 그 자료를 못 보는데, 원인을 찾을 곳이 없었다.
 *
 * 구성원 수는 **목록 · 창이 같은 셈**이다(서버 `restriction_workspaces._viewers` — 시스템 관리자와
 * 삭제된 계정을 뺀다). 부서 목록의 `member_count` 는 시스템 관리자까지 세므로 창에 쓰지 않는다 —
 * 쓰면 만든 시스템 관리자만 남은 부서가 목록에서는 「구성원 0명」 인데 창에서는 「구성원 1명」 으로
 * 보인다(2026-12-19 검토).
 */

import type { ViewRestriction, ViewRestrictionWorkspace } from '@/modules/ontology/viewRestrictions'
import { StatusBadge } from '@/shared/components/StatusBadge'

/** 구성원 수가 무엇을 세나 — 부서 화면의 구성원 수와 다를 수 있다. */
export const COUNT_TITLE =
  '시스템 관리자와 삭제된 계정은 세지 않습니다 — 시스템 관리자는 규칙과 상관없이 늘 봅니다.'

/** 목록이 아무에게도 안 맞는 규칙에 다는 말(백엔드 `ViewRestrictionOut.stranded`). */
export const STRANDED_NOTE =
  '볼 수 있는 부서가 모두 보관됐거나 구성원이 없습니다 — 부서를 통폐합했다면 받은 부서를 추가하세요.'

/** 창에서 선택한 부서가 모두 그런 부서일 때의 말. */
export const IDLE_CHOICE_NOTE =
  '선택한 부서가 모두 보관됐거나 구성원이 없습니다 — 통폐합했다면 받은 부서도 선택하세요.'

/**
 * 그 부서로는 지금 아무도 새로 못 보나 — 지워졌거나 · 보관했거나 · 구성원이 0명. **모르면 아니다**
 * (옛 서버 · 구성원 수를 안 받는 사람) — 괜한 경고를 띄우지 않는다.
 */
export function isIdle(one: ViewRestrictionWorkspace): boolean {
  return one.slug === null || one.is_active === false || one.member_count === 0
}

/**
 * 부서 이름 곁 — 보관이면 「보관」 배지, 구성원 수(받았으면)는 글로. 적을 것이 없으면 아무것도 안
 * 그린다. **보관의 말과 색은 `StatusBadge` 가 정한다**(부서 트리와 같은 「보관」) — 글자색으로
 * 직접 칠하던 때는 같은 보관이 여기서만 경고색이었다(2026-12-19 재점검). 경고색은 구성원 수
 * 글자에만 — 그 부서로는 지금 아무도 새로 못 볼 때(`isIdle`).
 */
export function WorkspaceNote({ one }: { one: ViewRestrictionWorkspace }) {
  // 지워진 부서는 이름(「(삭제된 부서)」)이 이미 말한다.
  if (one.slug === null) return null
  const archived = one.is_active === false
  const count = one.member_count
  if (!archived && typeof count !== 'number') return null
  return (
    <>
      {archived && <StatusBadge kind="workspace" value="archived" />}
      {typeof count === 'number' && (
        <span
          title={COUNT_TITLE}
          className={
            isIdle(one)
              ? 'text-xs text-amber-700 dark:text-amber-400'
              : 'text-muted-foreground text-xs'
          }
        >
          {`구성원 ${count.toLocaleString()}명`}
        </span>
      )}
    </>
  )
}

/** 규칙 창이 고를 부서 하나. */
export interface WorkspaceChoice {
  slug: string
  name: string
  is_active?: boolean
  member_count?: number
}

/**
 * 규칙 창이 고를 부서 — 부서 목록(차례 · 이름 · 보관)에 **목록과 같은 셈**의 구성원 수
 * (`workspace_choices`)를 얹는다. 서버가 그것을 안 보내면(옛 서버) 구성원 수를 안 보인다 — 부서
 * 목록의 `member_count` 로 메우지 않는다(셈이 다르다).
 */
export function choicesOf(
  workspaces: { slug: string; name: string; is_active?: boolean }[],
  states?: ViewRestrictionWorkspace[] | null,
): WorkspaceChoice[] {
  const counts = new Map((states ?? []).map((one) => [one.slug, one.member_count]))
  return workspaces.map((one) => ({
    slug: one.slug,
    name: one.name,
    is_active: one.is_active,
    member_count: counts.get(one.slug) ?? undefined,
  }))
}

/** 목록의 「볼 수 있는 부서」 칸 — 부서마다 보관 · 구성원 수, 아무에게도 안 맞는 규칙이면 경고. */
export function RuleWorkspaces({ rule }: { rule: ViewRestriction }) {
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap gap-x-3 gap-y-0.5">
        {rule.workspaces.map((one, at) => (
          <span key={one.slug ?? `gone-${at}`} className="inline-flex items-baseline gap-1">
            <span>{one.name}</span>
            <WorkspaceNote one={one} />
          </span>
        ))}
      </div>
      {rule.stranded && (
        <p role="note" className="text-xs text-amber-700 dark:text-amber-400">
          {STRANDED_NOTE}
        </p>
      )}
    </div>
  )
}

/** 창 — 선택한 부서가 모두 보관 · 0명이면 그렇다고 말한다(저장은 막지 않는다). */
export function IdleChoiceNote({
  chosen,
  workspaces,
}: {
  chosen: string[]
  workspaces: ViewRestrictionWorkspace[]
}) {
  const picked = workspaces.filter((one) => one.slug !== null && chosen.includes(one.slug))
  if (picked.length === 0 || picked.length < chosen.length || !picked.every(isIdle)) return null
  return (
    <p role="note" className="text-xs text-amber-700 dark:text-amber-400">
      {IDLE_CHOICE_NOTE}
    </p>
  )
}
