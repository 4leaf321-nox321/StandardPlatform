/**
 * 분석 보기들이 함께 쓰는 것 — 주의 목록 · 방법 줄 · 수 표기.
 *
 * **주의는 숫자보다 먼저, 서버의 말 그대로.** 「외삽한 값」 「열린 기간을 뺐다」 「일부 부서만
 * 보인다」 는 숫자를 어떻게 읽을지를 바꾼다 — 화면이 고쳐 쓰거나 접어 두면 그 판단이 사라진다.
 */

import { createContext, useContext, useEffect, useMemo } from 'react'
import { Link } from 'react-router-dom'

import type { Drill, ReadOptions } from '@/modules/metrics/api'
import { metricsApi } from '@/modules/metrics/api'
import type { AnalysisHeader, Caveat } from '@/modules/metrics/analysis/types'
import { dataThroughParts, drillHref, shownNumber } from '@/modules/metrics/metricDrill'
import { shownDateTime } from '@/shared/lib/datetime'

/** 뺀 기록의 이름 — 서버 `excluded` 의 열쇠. 전작 것은 「전작:」 을 붙인다. */
const EXCLUDED_LABELS: Record<string, string> = {
  missing_denominator: '분모 없음',
  open_denominator: '판매가 덜 들어온 달',
  open_cohort: '닫히지 않은 코호트',
  open_cells: '아직 들어오는 경과',
  inconsistent_denominator: '기록이 대수보다 많음',
  beyond_max_age: '경과 상한 밖',
  beyond_reference: '전작이 안 닿은 경과',
  empty: '값이 빈 기록',
  open: '열린 부분군',
}

export function excludedLabel(key: string): string {
  if (key.startsWith('reference_')) return `전작: ${excludedLabel(key.slice(10))}`
  return EXCLUDED_LABELS[key] ?? key
}

/** 몫 · 비율을 %로 — 소수 자리는 크기에 맞춰. */
export function percent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return `${(value * 100).toLocaleString('ko-KR', { maximumFractionDigits: digits })}%`
}

export function interval(band: number[] | null | undefined, digits = 2): string {
  if (!band || band.length < 2) return '—'
  return `${shownNumber(band[0], digits)} ~ ${shownNumber(band[1], digits)}`
}

export function CaveatList({ caveats }: { caveats: Caveat[] }) {
  if (caveats.length === 0) return null
  return (
    <ul className="space-y-1" aria-label="주의">
      {caveats.map((one) => (
        <li
          key={one.code}
          className={
            one.level === 'warn'
              ? 'rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100'
              : 'text-muted-foreground text-xs'
          }
        >
          {one.message}
          {one.count !== null && one.count > 0 && ` (${shownNumber(one.count)})`}
        </li>
      ))}
    </ul>
  )
}

/** 분석 보기가 지금 결과의 화면 주소를 분석 탭에 알리는 길(`AnalysisMeta`). */
export const AnalysisLinkContext = createContext<((link: string | null) => void) | null>(null)

/**
 * 남긴 결과(ADR 0119) — 이것이 있으면 보기는 서버에 묻지 않고 이 응답을 그린다. 남긴 결과를
 * 그리는 법을 보기마다 따로 두면 남긴 것만 다르게 보이고, 보기를 고칠 때 한쪽만 고쳐진다.
 * 인자를 고르는 칸은 남긴 결과를 여는 쪽이 끈다(`fieldset disabled`) — 바꿔도 같은 답이 선다.
 */
export const KeptResultContext = createContext<unknown>(undefined)

/** 분석 보기가 답을 받는 길 — 보통은 서버에, 남긴 결과를 열었으면 그것을. */
export function useAnalysisFetch(): typeof metricsApi.analysis {
  const kept = useContext(KeptResultContext)
  return useMemo(
    () =>
      kept === undefined ? metricsApi.analysis : <T,>(): Promise<T> => Promise.resolve(kept as T),
    [kept],
  )
}

/**
 * 방법 · 계산 시각 · 최종 반영 기간(원천 최종 반영 기간이 다르면 그것도) · 보이는 몫 · 뺀 것 — 같은
 * 물음의 답이 왜 달라졌는지 가를 줄. 미반영 구간의 경고와 원천 하나의 수집 이상은 주의
 * (`data_gap` · `source_issue`)가 이미 말하므로 여기서 다시 쓰지 않는다.
 */
export function AnalysisMeta({ result }: { result: AnalysisHeader }) {
  // 지금 보는 결과의 화면 주소를 분석 탭에 알린다 — 「분석 저장」 이 그 인자를 그대로 저장한다
  // (ADR 0118). 보기마다 제 인자를 따로 내보내게 하면 열네 보기 중 하나를 고칠 때 저장만
  // 어긋난다. 주소는 서버가 화면이 다시 여는 이름으로만 지었다(`metrics/links.py`).
  const report = useContext(AnalysisLinkContext)
  useEffect(() => {
    report?.(result.link ?? null)
  }, [report, result.link])
  const parts: string[] = [result.method]
  parts.push(
    result.computed_at ? `계산 시각 ${shownDateTime(result.computed_at)}` : '아직 안 셌습니다',
  )
  if (result.stale) parts.push('오래됨')
  parts.push(...dataThroughParts(result))
  if (result.visible_share !== null && result.visible_share < 0.999)
    parts.push(`보이는 몫 ${percent(result.visible_share, 0)}`)
  const excluded = Object.entries(result.excluded)
  if (excluded.length > 0)
    parts.push(
      `뺀 기록: ${excluded.map(([key, value]) => `${excludedLabel(key)} ${shownNumber(value)}`).join(', ')}`,
    )
  return <p className="text-muted-foreground text-xs">{parts.join(' · ')}</p>
}

export function DrillLink({ drill, count }: { drill: Drill; count: number }) {
  return (
    <Link to={drillHref(drill)} className="whitespace-nowrap hover:underline">
      {shownNumber(count)}건 보기
      {drill.partial.length > 0 && (
        <span title={`조건으로 못 적은 축: ${drill.partial.join(', ')}`}> ≈</span>
      )}
    </Link>
  )
}

/** 한 줄 숫자 묶음 — 이름 위, 값 아래. */
export function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded border px-3 py-2" title={hint}>
      <div className="text-muted-foreground text-xs">{label}</div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
    </div>
  )
}

/**
 * 저장한 인자 → (보기의 읽기, 보기의 처음 인자). 거르기 `d.<기준>` 과 기간은 상세 화면이 보기에
 * 건네는 읽기로, 나머지는 보기가 고르는 인자로 — 분석 탭이 주소를 여는 규칙과 같다
 * (`MetricDetailPage` 의 `opened`).
 */
export function savedRead(params: Record<string, string>): {
  read: ReadOptions
  initial: Record<string, string>
} {
  const filters: Record<string, string | null> = {}
  const initial: Record<string, string> = {}
  for (const [key, value] of Object.entries(params)) {
    if (key.startsWith('d.')) filters[key.slice(2)] = value === '' ? null : value
    else initial[key] = value
  }
  return {
    read: {
      filters,
      period_from: initial.period_from || undefined,
      period_to: initial.period_to || undefined,
    },
    initial,
  }
}
