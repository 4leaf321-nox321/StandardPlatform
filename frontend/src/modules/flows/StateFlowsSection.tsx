/**
 * 데이터 품질의 「상태 흐름」 구역(ADR 0121) — 흐름마다 최근 30일의 변경 · 흐름 밖 변경 · 관리자
 * 사유와 길별 수. 하나를 펼치면 흐름 밖 변경(최근 것부터)과 값마다 머문 날(중앙값).
 *
 * 수는 **보는 사람이 볼 수 있는 객체로** 센 것이다. 머문 날은 서버가 센 수를 1분 동안 기억한다 —
 * 「지금 이 값」 은 그 타입의 객체 전부를 훑기 때문이다. 흐름이 없으면 자리를 띄우지 않는다 —
 * 흐름은 정의 › 타입의 「속성」 창에서 정한다.
 */

import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { ChevronDown, ChevronRight, Route } from 'lucide-react'

import { MODE_LABELS, flowApi } from '@/modules/flows/api'
import type { FlowQuality } from '@/modules/flows/api'
import { stepsText } from '@/modules/flows/TypeFlows'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

function FlowDetail({ row }: { row: FlowQuality }) {
  const id = row.flow.id ?? ''
  const changes = useResource(() => flowApi.changes(id), [id])
  const stays = useResource(() => flowApi.stays(id), [id])
  return (
    <div className="space-y-3 px-9 pb-3">
      <p className="text-muted-foreground text-xs">
        {stepsText(row.flow)}
        {row.flow.initial.length > 0 && ` · 처음 값 ${row.flow.initial.join(' · ')}`}
      </p>
      {stays.error && <ErrorNotice error={stays.error} />}
      {stays.data && (
        <table className="text-xs">
          <caption className="text-muted-foreground mb-1 text-left">
            머문 날(중앙값, 최근 1년) — 흐름을 정한 뒤의 기록으로 셉니다 · 최대 1분 전에 센 수입니다
          </caption>
          <thead>
            <tr className="text-muted-foreground">
              <th scope="col" className="pr-4 text-left font-normal">
                값
              </th>
              <th scope="col" className="pr-4 text-right font-normal">
                머문 날
              </th>
              <th scope="col" className="pr-4 text-right font-normal">
                다음 값으로 간 수
              </th>
              <th scope="col" className="text-right font-normal">
                지금 이 값
              </th>
            </tr>
          </thead>
          <tbody>
            {stays.data.map((one) => (
              <tr key={one.value}>
                <th scope="row" className="pr-4 text-left font-medium">
                  {one.value}
                </th>
                <td className="pr-4 text-right">
                  {one.median_days === null ? '—' : `${one.median_days}일`}
                </td>
                <td className="pr-4 text-right">{one.finished.toLocaleString()}</td>
                <td className="text-right">{one.staying.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {changes.error && <ErrorNotice error={changes.error} />}
      {changes.data &&
        (changes.data.length === 0 ? (
          <p className="text-muted-foreground text-xs">흐름 밖 변경이 없습니다.</p>
        ) : (
          <ul className="divide-y rounded-md border text-xs">
            {changes.data.map((one) => (
              <li key={one.id} className="flex flex-wrap items-baseline gap-x-2 px-2 py-1">
                <Link
                  to={`/o/${row.flow.type_slug}/${one.object_id}`}
                  className="font-medium hover:underline"
                >
                  {one.object_label}
                </Link>
                <span>
                  {one.before ?? '(비어 있음)'} → {one.after ?? '(비어 있음)'}
                </span>
                <Badge variant="outline">{one.kind_label}</Badge>
                <span className="text-muted-foreground">
                  {one.path_label}
                  {one.by_token ? ' · 토큰' : ''} · {one.actor} · {shownDateTime(one.at)}
                </span>
                {one.override_reason && (
                  <span className="text-amber-700 dark:text-amber-400">
                    관리자 사유: {one.override_reason}
                  </span>
                )}
              </li>
            ))}
          </ul>
        ))}
    </div>
  )
}

export function StateFlowsSection() {
  const found = useResource(() => flowApi.quality(), [])
  const [open, setOpen] = useState<string | null>(null)
  const location = useLocation()

  useEffect(() => {
    if (found.data && location.hash === '#state-flows') {
      document.getElementById('state-flows')?.scrollIntoView({ block: 'start' })
    }
  }, [found.data, location.hash])

  if (found.error) return <ErrorNotice error={found.error} />
  const rows = found.data ?? []
  if (rows.length === 0) return null
  const off = rows.reduce((sum, one) => sum + one.off, 0)

  return (
    <section id="state-flows" className="scroll-mt-4 space-y-3">
      <h2 className="flex items-center gap-2 text-base font-medium">
        <Route className="text-muted-foreground size-4" />
        상태 흐름
        {off > 0 && <Badge variant="secondary">{off.toLocaleString()}</Badge>}
      </h2>
      <p className="text-muted-foreground text-sm">
        선택 속성이 정한 걸음 밖으로 바뀐 것(최근 30일)입니다. 수는 내가 볼 수 있는 객체로 센
        것입니다.
      </p>
      <ul className="divide-y rounded-md border text-sm">
        {rows.map((row) => {
          const id = row.flow.id ?? ''
          return (
            <li key={id}>
              <button
                type="button"
                className="hover:bg-muted/60 flex w-full items-start gap-2 px-3 py-2 text-left"
                aria-expanded={open === id}
                onClick={() => setOpen((before) => (before === id ? null : id))}
              >
                {open === id ? (
                  <ChevronDown className="mt-0.5 size-4 shrink-0" />
                ) : (
                  <ChevronRight className="mt-0.5 size-4 shrink-0" />
                )}
                <span className="min-w-0 flex-1 space-y-0.5">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">
                      {row.flow.type_label} · {row.flow.property_label}
                    </span>
                    <Badge variant={row.flow.mode === 'block' ? 'destructive' : 'secondary'}>
                      {MODE_LABELS[row.flow.mode]}
                    </Badge>
                  </span>
                  <span className="text-muted-foreground block text-xs">
                    변경 {row.changes.toLocaleString()}건 · 흐름 밖 {row.off.toLocaleString()}건
                    {row.overrides > 0 && ` · 관리자 사유 ${row.overrides.toLocaleString()}건`}
                    {row.paths.length > 0 &&
                      ` — ${row.paths.map((one) => `${one.label} ${one.count}`).join(' · ')}`}
                  </span>
                </span>
              </button>
              {open === id && <FlowDetail row={row} />}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
