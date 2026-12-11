/**
 * 틀 편집의 **지표 그림 영역**(ADR 0119) — 지표 하나와 그 물음을 고른다.
 *
 * - **주제로 거를 기준** — 그 지표의 기준 중 **주제 타입을 가리키는 것**만 고를 수 있다(값이 주제
 *   객체다). 비우면 장표마다 같은 그림(그 지표 전체)이다.
 * - **선 나누기** · **고정 거르기** · **기간 수** — 문서 속 지표 그림과 같은 인자.
 *
 * 그림의 값은 장표를 여는 사람의 범위로 그때 센다 — 저장하는 것은 물음뿐이다. 서버가 저장할 때
 * 지표 · 기준을 다시 세워 본다.
 */

import { Plus, Trash2 } from 'lucide-react'

import { metricsApi } from '@/modules/metrics/api'
import type { Metric } from '@/modules/metrics/api'
import type { AreaDef } from '@/modules/slides/api'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'
import { useResource } from '@/shared/hooks/useResource'

const NONE = '__none__'
/** 값 「(비어 있음)」 — 거르기에서는 빈 글자로 보낸다. */
const EMPTY_VALUE = '__empty__'
export const METRIC_PERIODS_MAX = 120
const FILTERS_MAX = 10

export function MetricAreaSource({
  area,
  subjectType,
  onChange,
}: {
  area: AreaDef
  subjectType: string
  onChange: (patch: Partial<AreaDef>) => void
}) {
  const metrics = useResource(() => metricsApi.list(), [])
  const metric = (metrics.data ?? []).find((one) => one.slug === area.metric_slug)
  const dims = metric?.dims ?? []
  const toSubject = dims.filter((one) => subjectType && one.target === subjectType)
  const filters = Object.entries(area.metric_filters ?? {})
  const unused = dims.filter(
    (one) => one.name !== area.metric_subject && !(one.name in (area.metric_filters ?? {})),
  )

  function setFilters(next: [string, string][]) {
    onChange({ metric_filters: Object.fromEntries(next) })
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <Label>지표</Label>
          <Select
            value={area.metric_slug ?? undefined}
            onValueChange={(next) =>
              onChange({
                metric_slug: next,
                metric_subject: subjectDefault(metrics.data, next, subjectType),
                metric_split: null,
                metric_filters: {},
              })
            }
          >
            <SelectTrigger className="h-8 w-64" aria-label="지표">
              <SelectValue placeholder={metrics.data ? '선택하세요' : '불러오는 중…'} />
            </SelectTrigger>
            <SelectContent>
              {(metrics.data ?? []).map((one) => (
                <SelectItem key={one.slug} value={one.slug}>
                  {one.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {metric && (
          <>
            <div className="space-y-1">
              <Label>주제로 거를 기준</Label>
              <Select
                value={area.metric_subject ?? NONE}
                onValueChange={(next) => onChange({ metric_subject: next === NONE ? null : next })}
              >
                <SelectTrigger className="h-8 w-56" aria-label="주제로 거를 기준">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>주제로 거르지 않음</SelectItem>
                  {toSubject.map((one) => (
                    <SelectItem key={one.name} value={one.name}>
                      {one.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label>선 나누기</Label>
              <Select
                value={area.metric_split ?? NONE}
                onValueChange={(next) => onChange({ metric_split: next === NONE ? null : next })}
              >
                <SelectTrigger className="h-8 w-48" aria-label="선 나누기">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>나누지 않음(합계 한 줄)</SelectItem>
                  {dims.map((one) => (
                    <SelectItem key={one.name} value={one.name}>
                      {one.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor={`${area.key}-periods`}>기간 수</Label>
              <Input
                id={`${area.key}-periods`}
                type="number"
                min={1}
                max={METRIC_PERIODS_MAX}
                value={area.metric_periods ?? 12}
                onChange={(event) =>
                  onChange({
                    metric_periods: Math.min(
                      METRIC_PERIODS_MAX,
                      Math.max(1, Number(event.target.value) || 1),
                    ),
                  })
                }
                className="h-8 w-20"
              />
            </div>
          </>
        )}
      </div>
      {metric && subjectType && toSubject.length === 0 && (
        <p className="text-muted-foreground text-xs">
          이 지표에는 주제 타입을 가리키는 기준이 없어 장표마다 같은 그림(지표 전체)이 들어갑니다.
        </p>
      )}
      {metric && (
        <div className="space-y-1">
          <Label>고정 거르기</Label>
          {filters.map(([name, value]) => (
            <FilterRow
              key={name}
              metric={metric}
              name={name}
              value={value}
              onChange={(next) =>
                setFilters(filters.map((one) => (one[0] === name ? [name, next] : one)))
              }
              onRemove={() => setFilters(filters.filter((one) => one[0] !== name))}
            />
          ))}
          {unused.length > 0 && filters.length < FILTERS_MAX && (
            <Select onValueChange={(name) => setFilters([...filters, [name, '']])} value="">
              <SelectTrigger className="h-8 w-48" aria-label="거르기 더하기">
                <Plus className="size-3" />
                <SelectValue placeholder="거르기 더하기" />
              </SelectTrigger>
              <SelectContent>
                {unused.map((one) => (
                  <SelectItem key={one.name} value={one.name}>
                    {one.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        </div>
      )}
      <p className="text-muted-foreground text-xs">
        그림의 값은 장표를 여는 사람의 부서 범위로 그때 셉니다 — 같은 장표도 보는 사람에 따라 수가
        다를 수 있습니다. pptx 에는 내보낸 사람의 범위로 센 차트가 들어갑니다.
      </p>
    </div>
  )
}

/** 지표를 고르면 주제 타입을 가리키는 기준이 하나뿐일 때 그것을 미리 고른다. */
export function subjectDefault(
  metrics: Metric[] | null | undefined,
  slug: string,
  subjectType: string,
): string | null {
  const found = (metrics ?? []).find((one) => one.slug === slug)
  const toSubject = (found?.dims ?? []).filter((one) => subjectType && one.target === subjectType)
  return toSubject.length === 1 ? toSubject[0].name : null
}

function FilterRow({
  metric,
  name,
  value,
  onChange,
  onRemove,
}: {
  metric: Metric
  name: string
  value: string
  onChange: (next: string) => void
  onRemove: () => void
}) {
  const values = useResource(() => metricsApi.dims(metric.slug, name), [metric.slug, name])
  const label = metric.dims.find((one) => one.name === name)?.label ?? name
  return (
    <div className="flex items-center gap-2">
      <span className="w-32 truncate text-sm">{label}</span>
      <Select
        value={value === '' ? EMPTY_VALUE : value}
        onValueChange={(next) => onChange(next === EMPTY_VALUE ? '' : next)}
      >
        <SelectTrigger className="h-8 w-56" aria-label={`${label} 값`}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={EMPTY_VALUE}>(비어 있음)</SelectItem>
          {(values.data?.values ?? [])
            .filter((one) => one.value !== null && one.value !== '')
            .map((one) => (
              <SelectItem key={one.value} value={one.value as string}>
                {one.label}
              </SelectItem>
            ))}
          {value !== '' && !(values.data?.values ?? []).some((one) => one.value === value) && (
            <SelectItem value={value}>{value}</SelectItem>
          )}
        </SelectContent>
      </Select>
      <Button
        size="sm"
        variant="ghost"
        className="h-8"
        onClick={onRemove}
        aria-label={`${label} 거르기 빼기`}
      >
        <Trash2 className="size-3" />
      </Button>
    </div>
  )
}
