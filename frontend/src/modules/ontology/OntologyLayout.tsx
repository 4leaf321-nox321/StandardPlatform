/**
 * 온톨로지 관리의 **두 번째 사이드바.**
 *
 * 한 화면에 쌓으면 스크롤이 길어지고, 「지금 어디를 보고 있나」 를 화면이 말해
 * 주지 못한다. 왼쪽에 줄을 하나씩 두고 각각을 제 화면에서 본다 — 지금 자리가
 * 굵게 서 있으므로 물을 일이 없다.
 *
 * **스키마는 여기서 한 번 받는다.** 화면마다 받으면 묶음을 만들고 타입 화면으로
 * 옮겼을 때 방금 만든 것이 안 보이는 순간이 생기고, 그것은 저장이 안 된 것과
 * 구별되지 않는다.
 */

import { useState } from 'react'
import { NavLink, Outlet, useLocation, useOutletContext } from 'react-router-dom'
import {
  Boxes,
  EyeOff,
  Inbox,
  LayoutList,
  ListChecks,
  Radio,
  Search as SearchIcon,
  Shapes,
  Share2,
  Upload,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

import { OntologyExportButton } from '@/modules/ontology/OntologyExportButton'
import { ontologyApi } from '@/modules/ontology/api'
import type { OntologySchema } from '@/modules/ontology/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { useResource } from '@/shared/hooks/useResource'
import { navChanged } from '@/shared/layout/navSignal'
import { ONTOLOGY_SECTIONS } from '@/shared/layout/places'
import type { OntologySection } from '@/shared/layout/places'
import { cn } from '@/shared/lib/utils'

export interface OntologyContext {
  schema: OntologySchema | null
  reload: () => void
  /** 화면들이 같은 자리에 오류를 세우도록 위로 올린다. */
  setError: (error: Error | null) => void
  /** 「정의 제안」 줄의 수를 다시 센다 — 제안을 철회한 뒤에 부른다. */
  recountProposals: () => void
}

export function useOntology(): OntologyContext {
  return useOutletContext<OntologyContext>()
}

/** 두 번째 사이드바의 줄마다 그림과 수 — 이름 · 차례는 `shared/layout/places.ts` 가 정본이다. */
const ICONS: Record<OntologySection, LucideIcon> = {
  groups: Boxes,
  types: LayoutList,
  interfaces: Shapes,
  relations: Share2,
  import: Upload,
  core: Radio,
  restrictions: EyeOff,
  search: SearchIcon,
  check: ListChecks,
  proposals: Inbox,
}

/** 비어 있는 자리를 눌러 보고 알게 하지 않는다 — 셀 수 있는 것은 줄에 수를 적는다. */
function countsOf(
  schema: OntologySchema | null,
  openProposals: number | undefined,
): Partial<Record<OntologySection, number | undefined>> {
  return {
    groups: schema?.groups.length,
    types: schema?.types.length,
    interfaces: schema?.interfaces?.length,
    relations: schema?.relation_types.length,
    core: schema?.types.filter((one) => one.core).length || undefined,
    // **기다리는 제안**(사람이 판단할 일)만 센다. 없으면 적지 않는다 — 0 은 할 일이 아니다.
    proposals: openProposals || undefined,
  }
}

export default function OntologyLayout() {
  const resource = useResource(() => ontologyApi.schema(), [])
  const [error, setError] = useState<Error | null>(null)
  // 줄을 옮길 때마다 다시 센다 — 검토함에서 적용하고 돌아온 사람이 옛 수를 보지 않게.
  const { pathname } = useLocation()
  const proposals = useResource(() => ontologyApi.openProposals(), [pathname])
  const counts = countsOf(resource.data, proposals.data?.open)

  const context: OntologyContext = {
    schema: resource.data,
    // **사이드바에도 알린다.** 정의를 고치면 메뉴가 그 자리에서 따라와야 한다 — 관리 화면들이
    // 무엇을 바꾸든 이 `reload` 를 부르므로, 신호를 여기 한 곳에 둔다.
    reload: () => {
      resource.reload()
      navChanged()
    },
    setError,
    recountProposals: proposals.reload,
  }

  return (
    // **두 번째 사이드바는 고정하고 내용만 굴린다.** 바깥(AppShell 의 main)이 통째로
    // 굴리면 목록을 내려 보는 동안 「지금 어느 화면인가」 를 말해 주던 줄이 화면 밖으로
    // 사라진다 — 그러면 돌아가려고 매번 위로 올려야 한다.
    <div className="flex h-full gap-6 overflow-hidden">
      <aside className="w-48 shrink-0 overflow-y-auto border-r pr-3">
        <nav className="space-y-0.5">
          {ONTOLOGY_SECTIONS.map((section) => {
            const count = counts[section.path]
            const Icon = ICONS[section.path]
            return (
              <NavLink
                key={section.path}
                to={section.path}
                className={({ isActive }) =>
                  cn(
                    'flex items-center gap-2 rounded-md px-2.5 py-2 text-sm',
                    isActive
                      ? 'bg-accent text-accent-foreground font-medium'
                      : 'text-muted-foreground hover:bg-accent/50',
                  )
                }
              >
                <Icon className="size-4 shrink-0" />
                <span className="flex-1">{section.label}</span>
                {count !== undefined && (
                  <span className="text-muted-foreground text-xs tabular-nums">{count}</span>
                )}
              </NavLink>
            )
          })}
        </nav>
      </aside>

      {/* 제목 줄과 오류는 붙박이다 — 오류가 화면 밖으로 밀려 나가면 무엇이 잘못됐는지
          모른 채 같은 동작을 반복한다. */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <PageHeader
          title="온톨로지"
          description="타입을 정의하면 사이드바와 화면이 생깁니다. 코드를 수정하지 않습니다."
          actions={<OntologyExportButton onError={setError} />}
        />

        {resource.error && <ErrorNotice error={resource.error} />}
        {error && <ErrorNotice error={error} />}

        <div className="min-h-0 flex-1 overflow-y-auto pr-1">
          <Outlet context={context} />
        </div>
      </div>
    </div>
  )
}
