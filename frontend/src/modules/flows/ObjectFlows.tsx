/**
 * 객체 상세의 「상태 흐름」(ADR 0121) — 흐름이 있는 속성마다 지금 값 · 그 값이 된 때 · 갈 수 있는
 * 값 · 최근 변경. 흐름이 없으면(또는 그 칸을 볼 수 없으면) 띄우지 않는다.
 *
 * 저장하면(`version` 이 바뀌면) 다시 묻는다 — 방금 바꾼 값이 바로 선다.
 */

import { Route } from 'lucide-react'

import { MODE_LABELS, actionOnly, flowApi } from '@/modules/flows/api'
import type { FlowWarning } from '@/modules/flows/api'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'
import { Badge } from '@/shared/components/ui/badge'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

export function ObjectFlows({ objectId, version }: { objectId: string; version?: string }) {
  const found = useResource(() => flowApi.ofObject(objectId), [objectId, version])
  const rows = found.data ?? []
  if (rows.length === 0) return null
  return (
    <section className="space-y-3 rounded-md border p-4">
      <h2 className="flex items-center gap-2 text-sm font-medium">
        <Route className="text-muted-foreground size-4" />
        상태 흐름
      </h2>
      {rows.map((one) => (
        <div key={one.flow_id} className="space-y-1.5 text-sm">
          <p className="flex flex-wrap items-center gap-1.5">
            <span className="text-muted-foreground">{one.property_label}</span>
            <span className="font-medium">{one.current ?? '(비어 있음)'}</span>
            <Badge variant={one.mode === 'block' ? 'destructive' : 'secondary'}>
              {MODE_LABELS[one.mode]}
            </Badge>
          </p>
          {one.since && (
            <p className="text-muted-foreground text-xs">{shownDateTime(one.since)} 부터</p>
          )}
          <p className="text-xs">
            <span className="text-muted-foreground">갈 수 있는 값 </span>
            {one.nexts.length === 0
              ? '없음(마지막 값)'
              : one.nexts
                  .map((next) => actionOnly(next.value, next.action, next.action_label))
                  .join(' · ')}
          </p>
          {one.recent.length > 0 && (
            <ul className="text-muted-foreground space-y-0.5 text-xs">
              {one.recent.slice(0, 5).map((change) => (
                <li key={change.id}>
                  {change.before ?? '(비어 있음)'} → {change.after ?? '(비어 있음)'}
                  {!change.on_flow && (
                    <span className="text-amber-700 dark:text-amber-400">
                      {' '}
                      · 흐름 밖({change.kind_label})
                    </span>
                  )}{' '}
                  · {change.path_label}
                  {change.by_token ? ' · 토큰' : ''} · {change.actor} · {shownDateTime(change.at)}
                  {change.override_reason && (
                    <span className="block pl-3">관리자 사유: {change.override_reason}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </section>
  )
}

/** 저장한 뒤의 흐름 밖 변경 — 저장은 됐고 기록에 남았다(경고만 · 관리자 사유). */
export function FlowWarningsNotice({ warnings }: { warnings: FlowWarning[] }) {
  if (warnings.length === 0) return null
  const overridden = warnings.every((one) => one.mode === 'block')
  return (
    <Alert className="border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-amber-950/40">
      <Route className="size-4 text-amber-600" />
      <AlertTitle>
        {overridden
          ? '관리자 사유로 상태 흐름 밖으로 저장했습니다 — 사유가 기록에 남습니다'
          : '상태 흐름 밖입니다 — 저장은 됐습니다'}
      </AlertTitle>
      <AlertDescription>
        <ul className="mt-1 list-disc space-y-0.5 pl-4">
          {warnings.map((one) => (
            <li key={one.property}>{one.message}</li>
          ))}
        </ul>
      </AlertDescription>
    </Alert>
  )
}
