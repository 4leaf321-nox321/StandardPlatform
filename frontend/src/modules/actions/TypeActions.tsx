/**
 * 정의 › 타입의 「행동」(ADR 0121 2단계) — 그 타입에 정해 둔 변경 묶음(AI 스키마의 `actions` 와 같은
 * 것)과 「행동 추가…」.
 *
 * 정의는 시스템 관리자만 본다. 원천이 관리하는 타입(허브 · 확장)에는 행동을 두지 않는다(값을 원천이
 * 정한다). 어느 쪽이든 까닭을 적는다 — 탭 하나를 차지하므로 아무것도 안 그리면 고장으로 읽힌다
 * (ADR 0125).
 */

import { useState } from 'react'

import { ActionEditDialog } from '@/modules/actions/ActionEditDialog'
import { RUN_BY_LABELS, actionApi } from '@/modules/actions/api'
import type { ObjectAction } from '@/modules/actions/api'
import type { ObjectType, PropertyDef, RelationType } from '@/modules/ontology/api'
import { ApiError } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'

interface TypeActionsProps {
  typeSlug: string
  typeLabel: string
  properties: PropertyDef[]
  relationTypes: RelationType[]
  /** 입력이 가리킬 수 있는 타입(객체를 선택하는 입력). */
  types: Pick<ObjectType, 'slug' | 'label' | 'kind_class'>[]
  readOnly?: boolean
  /** 행동을 바꾼 뒤 — 스키마를 다시 읽는다. */
  onChanged?: () => void
}

export function TypeActions({
  typeSlug,
  typeLabel,
  properties,
  relationTypes,
  types,
  readOnly = false,
  onChanged,
}: TypeActionsProps) {
  const found = useResource(() => actionApi.list(typeSlug), [typeSlug])
  const [editing, setEditing] = useState<ObjectAction | 'new' | null>(null)
  const rows = found.data ?? []
  if (found.error) {
    if (found.error instanceof ApiError && found.error.status === 403) {
      return <p className="text-muted-foreground text-sm">행동의 정의는 시스템 관리자만 봅니다.</p>
    }
    return <ErrorNotice error={found.error} />
  }
  if (!found.data) return null
  if (rows.length === 0 && readOnly) {
    return (
      <p className="text-muted-foreground text-sm">
        이 타입에는 행동이 없습니다. 원천이 관리하는 타입에는 행동을 두지 않습니다 — 값을 원천이
        정합니다.
      </p>
    )
  }

  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">행동 {rows.length > 0 && `${rows.length}개`}</h3>
        {!readOnly && (
          <Button size="sm" variant="outline" onClick={() => setEditing('new')}>
            행동 추가…
          </Button>
        )}
      </div>
      {rows.length === 0 ? (
        <p className="text-muted-foreground text-xs">
          정해 둔 변경 묶음을 이름 하나로 둡니다(예: 「단종 처리」 = 단계를 단종으로 · 대체 제품
          관계 추가 · 소유 부서 관리자에게 알림). 객체 상세의 「행동」 에서 미리 보기로 확인한 뒤
          실행하고, 효과 전부가 한 번에 저장되거나 하나도 저장되지 않습니다.
        </p>
      ) : (
        <ul className="divide-y rounded-md border text-sm">
          {rows.map((one) => (
            <li key={one.id} className="flex items-baseline justify-between gap-3 px-3 py-1.5">
              <span className="min-w-0">
                <span className="font-medium">{one.label}</span>
                <span className="text-muted-foreground ml-1 text-xs">({one.key})</span>
                <Badge variant="secondary" className="ml-2">
                  {RUN_BY_LABELS[one.run_by] ?? one.run_by}
                </Badge>
                {!one.is_active && (
                  <Badge variant="outline" className="ml-1">
                    비활성
                  </Badge>
                )}
                {one.broken && (
                  <Badge variant="destructive" className="ml-1">
                    실행 안 됨
                  </Badge>
                )}
                <span className="text-muted-foreground block text-xs">
                  {one.effects_text.join(' · ')}
                  {one.conditions_text && ` · 실행할 수 있을 때: ${one.conditions_text}`}
                  {one.runs > 0 && ` · 실행 ${one.runs.toLocaleString()}번`}
                </span>
                {one.broken && <span className="text-destructive block text-xs">{one.broken}</span>}
              </span>
              {!readOnly && (
                <Button size="sm" variant="ghost" onClick={() => setEditing(one)}>
                  수정
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <ActionEditDialog
          typeSlug={typeSlug}
          typeLabel={typeLabel}
          properties={properties}
          relationTypes={relationTypes}
          types={types}
          action={editing === 'new' ? undefined : editing}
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
