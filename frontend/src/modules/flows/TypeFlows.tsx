/**
 * 정의 › 타입의 「상태 흐름」(ADR 0121) — 그 타입의 선택 속성에 둔 흐름(AI 스키마의 `flows` 와 같은
 * 것)과 「상태 흐름 추가…」.
 *
 * 원천이 관리하는 타입(허브 · 확장)에서는 볼 수만 있다. 둘 수 있는 속성이 없으면 무엇이 있어야
 * 하는지 적는다 — 탭 하나를 차지하므로 아무것도 안 그리면 고장으로 읽힌다(ADR 0125).
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'

import { FlowEditDialog } from '@/modules/flows/FlowEditDialog'
import { MODE_LABELS, flowApi } from '@/modules/flows/api'
import type { StateFlow } from '@/modules/flows/api'
import type { PropertyDef } from '@/modules/ontology/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'

interface TypeFlowsProps {
  typeSlug: string
  typeLabel: string
  properties: PropertyDef[]
  readOnly?: boolean
  /** 흐름을 바꾼 뒤 — 스키마를 다시 읽는다(수정 폼의 안내가 따라간다). */
  onChanged?: () => void
}

export function stepsText(flow: Pick<StateFlow, 'steps'>): string {
  if (flow.steps.length === 0) return '걸음 없음'
  return flow.steps.map((one) => `${one.from} → ${one.to}`).join(' · ')
}

export function TypeFlows({
  typeSlug,
  typeLabel,
  properties,
  readOnly = false,
  onChanged,
}: TypeFlowsProps) {
  const found = useResource(() => flowApi.list(typeSlug), [typeSlug])
  const [editing, setEditing] = useState<StateFlow | 'new' | null>(null)
  const flows = found.data ?? []
  const taken = new Set(flows.map((one) => one.property_key))
  const candidates = properties.filter(
    (one) => one.data_type === 'enum' && !one.multi && (one.enum_options ?? []).length >= 2,
  )
  const free = candidates.filter((one) => !taken.has(one.key))
  if (found.error) return <ErrorNotice error={found.error} />
  if (!found.data) return null
  if (flows.length === 0 && (readOnly || free.length === 0)) {
    return (
      <p className="text-muted-foreground text-sm">
        이 타입에는 상태 흐름이 없습니다.{' '}
        {readOnly
          ? '원천이 관리하는 타입이라 여기서는 추가하지 않습니다.'
          : '흐름은 값 하나를 고르는 「선택」 속성(고를 값 둘 이상)에 둡니다 — 「속성」 탭에서 그런 속성을 먼저 추가하세요.'}
      </p>
    )
  }

  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">상태 흐름 {flows.length > 0 && `${flows.length}개`}</h3>
        {!readOnly && free.length > 0 && (
          <Button size="sm" variant="outline" onClick={() => setEditing('new')}>
            상태 흐름 추가…
          </Button>
        )}
      </div>
      {flows.length === 0 ? (
        <p className="text-muted-foreground text-xs">
          선택 속성이 어느 값에서 어느 값으로 바뀔 수 있는지 정합니다(예: 개발 → 시험 → 양산). 흐름
          밖 변경은 기록되고, 막기로 두면 사람 · AI 의 수정을 거절합니다.
        </p>
      ) : (
        <ul className="divide-y rounded-md border text-sm">
          {flows.map((flow) => (
            <li key={flow.id} className="flex items-baseline justify-between gap-3 px-3 py-1.5">
              <span className="min-w-0">
                <span className="font-medium">{flow.property_label}</span>
                <Badge
                  variant={flow.mode === 'block' ? 'destructive' : 'secondary'}
                  className="ml-2"
                >
                  {MODE_LABELS[flow.mode]}
                </Badge>
                <span className="text-muted-foreground ml-2 text-xs">
                  {stepsText(flow)}
                  {flow.initial.length > 0 && ` · 처음 값 ${flow.initial.join(' · ')}`}
                </span>
              </span>
              {!readOnly && (
                <Button size="sm" variant="ghost" onClick={() => setEditing(flow)}>
                  수정
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {flows.length > 0 && (
        <p className="text-muted-foreground text-xs">
          흐름 밖 변경 · 머문 날은{' '}
          <Link to="/quality#state-flows" className="underline">
            데이터 품질
          </Link>
          에서 봅니다.
        </p>
      )}
      {editing && (
        <FlowEditDialog
          typeSlug={typeSlug}
          typeLabel={typeLabel}
          candidates={editing === 'new' ? free : candidates}
          flow={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            found.reload()
            onChanged?.()
          }}
        />
      )}
    </section>
  )
}
