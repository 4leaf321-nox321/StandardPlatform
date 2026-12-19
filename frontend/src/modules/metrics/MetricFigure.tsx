/**
 * 문서 속 **살아 있는 지표 그림**(ADR 0118) — 본문의 `![캡션](metric:<slug>?split=…&d.<기준>=…)`.
 *
 * 장표 · 보고 문서에 지표 그림을 캡처로 붙이면 붙인 날부터 낡는다. 그래서 그림 대신 **물음**
 * (지표 · 선 나누기 · 거르기 · 기간)을 본문에 적고, 문서를 열 때마다 **보는 사람의 부서 범위로
 * 지금 값을** 센다 — 같은 문서도 보는 사람에 따라 수가 다를 수 있고, 그래서 계산 시각과 「지표
 * 열기」 를 늘 함께 단다.
 *
 * - 인자: `split`(선 나누기) · `d.<기준>=<값>`(거르기, 빈 값은 「(비어 있음)」) · `period_from` ·
 *   `period_to`(`YYYY-MM-DD`, 끝은 앞까지) · `composition=true`(구성비) · `periods`(끝에서 몇 기간
 *   — 기본 12, 1 ~ 120). 모르는 인자는 그림에 쓰지 않고 그 이름을 적는다.
 * - **옛 판에서 열어도 지금 값이다**(`past`) — 그 판을 쓴 때의 값이 아니라는 말을 단다.
 * - 읽지 못하면(없는 지표 · 가려진 지표 · 없는 기준) 캡션과 서버의 말을 적는다 — 문서는 선다.
 * - **본문은 남이 적은 글이다**(2026-12-19 점검 C5) — slug 가 서버의 꼴이 아니면 부르지 않고
 *   「읽을 수 없습니다」 를 적는다(`%2F` · `%3F` 를 푼 slug 로 `/api/health` 를 부르게 할 수 있었다).
 *   받은 답은 추이의 모양인지 보고 그리며, 그래도 그리다 멈추면 이 그림 자리만 까닭을 적는다.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'

import { metricsApi } from '@/modules/metrics/api'
import type { MetricSeries } from '@/modules/metrics/api'
import { seriesRows } from '@/modules/metrics/MetricHomeWidget'
import { Chart } from '@/shared/charts'
import { ErrorBoundary } from '@/shared/components/ErrorBoundary'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'
import { copyText } from '@/shared/lib/clipboard'
import { shownDateTime } from '@/shared/lib/datetime'
import { SLUG_RE } from '@/shared/lib/ids'

/** 문서 속 지표 그림이 끝에서 그리는 기간 수 — 홈 위젯과 같다. */
export const FIGURE_PERIODS = 12
const PERIODS_MAX = 120
const KNOWN = new Set(['split', 'period_from', 'period_to', 'composition', 'periods'])

export interface MetricSource {
  slug: string
  split?: string
  filters: Record<string, string | null>
  period_from?: string
  period_to?: string
  composition: boolean
  periods: number
  /** 그림에 쓰지 않은 인자 이름 — 말없이 빼지 않고 적는다. */
  unknown: string[]
}

/**
 * 그림 주소가 지표 그림이면 그 물음 — 아니면 null. **slug 가 꼴에 맞는지는 그림(`MetricFigure`)이
 * 부르기 전에 본다** — 꼴이 틀린 표시(빈 slug · 못 푸는 `%` · `/` · `?` 가 든 slug)도 지표 그림이라,
 * 캡션만 남기지 않고 「읽을 수 없습니다」 로 선다.
 */
export function metricSource(src: string): MetricSource | null {
  const found = /^metric:([^?]*)(?:\?([\s\S]*))?$/.exec(src.trim())
  if (!found) return null
  let slug: string
  try {
    slug = decodeURIComponent(found[1])
  } catch {
    // 못 푸는 `%` 는 그대로 둔다 — 꼴(`SLUG_RE`)에 안 맞아 그림이 「읽을 수 없습니다」 를 적는다.
    slug = found[1]
  }
  const search = new URLSearchParams(found[2] ?? '')
  const filters: Record<string, string | null> = {}
  const unknown: string[] = []
  search.forEach((value, key) => {
    if (key.startsWith('d.') && key.length > 2) filters[key.slice(2)] = value === '' ? null : value
    else if (!KNOWN.has(key)) unknown.push(key)
  })
  const asked = Number(search.get('periods'))
  return {
    slug,
    split: search.get('split') || undefined,
    filters,
    period_from: search.get('period_from') || undefined,
    period_to: search.get('period_to') || undefined,
    composition: search.get('composition') === 'true',
    periods: Number.isInteger(asked) && asked >= 1 ? Math.min(asked, PERIODS_MAX) : FIGURE_PERIODS,
    unknown,
  }
}

interface FigureProps {
  source: MetricSource
  alt?: string
  /** 옛 판을 보는 중 — 그림은 그래도 지금 값이다. */
  past?: boolean
}

/** 까닭 줄에 싣는 slug — 본문에 적힌 그대로라 비었거나 길 수 있다. */
function shownSlug(slug: string): string {
  if (!slug) return '(비어 있음)'
  return slug.length > 40 ? `${slug.slice(0, 40)}…` : slug
}

/**
 * 지표 그림 하나 — **이 그림이 그리다 멈춰도 그 자리만 까닭을 적는다**(경계를 그림마다 두른다).
 * slug 가 서버의 꼴이 아니면 부르지 않는다 — 경로에 그대로 붙으면 다른 API 를 부른다.
 */
export function MetricFigure({ source, alt, past = false }: FigureProps) {
  return (
    <ErrorBoundary
      resetKey={JSON.stringify(source)}
      fallback={(error) => (
        <span className="text-muted-foreground my-3 block rounded-md border border-dashed p-3 text-xs">
          지표 「{shownSlug(source.slug)}」 를 표시하지 못했습니다 —{' '}
          {error.message || String(error)}
        </span>
      )}
    >
      {SLUG_RE.test(source.slug) ? (
        <LiveFigure source={source} alt={alt} past={past} />
      ) : (
        <span className="my-3 block rounded-md border p-3" data-testid="metric-figure">
          <span className="mb-2 block font-medium">{alt || '지표 그림'}</span>
          <span className="text-muted-foreground block text-xs">
            지표 「{shownSlug(source.slug)}」 를 읽을 수 없습니다 — 표시의 지표 slug 는 소문자로
            시작하는 영문 · 숫자 · 밑줄 32자 이내여야 합니다.
          </span>
        </span>
      )}
    </ErrorBoundary>
  )
}

/** 추이의 답인가 — 그리기 전에 모양을 본다. 이름(글자) · 선의 목록, 선마다 이름 · 점의 목록, 점마다
 *  기간(글자). */
function isSeries(value: unknown): value is MetricSeries {
  const found = value as { label?: unknown; lines?: unknown } | null
  const lines = found?.lines
  return (
    typeof found?.label === 'string' &&
    Array.isArray(lines) &&
    lines.every(
      (line: { label?: unknown; points?: unknown } | null) =>
        typeof line?.label === 'string' &&
        Array.isArray(line.points) &&
        line.points.every(
          (point: { period?: unknown } | null) => typeof point?.period === 'string',
        ),
    )
  )
}

function LiveFigure({ source, alt, past = false }: FigureProps) {
  const key = JSON.stringify(source)
  const series = useResource(
    () =>
      metricsApi
        .series(source.slug, {
          split: source.split,
          filters: source.filters,
          period_from: source.period_from,
          period_to: source.period_to,
          composition: source.composition,
        })
        .then((found) => {
          if (!isSeries(found)) throw new Error('지표 추이가 아닌 답을 받았습니다.')
          return found
        }),
    [key],
  )
  const data = series.data
  const opened = data?.link ?? `/metrics/${encodeURIComponent(source.slug)}?tab=series`
  const title = alt || data?.label || source.slug

  return (
    <span className="my-3 block rounded-md border p-3" data-testid="metric-figure">
      <span className="mb-2 flex items-baseline justify-between gap-2">
        <span className="font-medium">{title}</span>
        <Link to={opened} className="text-xs whitespace-nowrap underline underline-offset-4">
          지표 열기
        </Link>
      </span>
      {series.error ? (
        <span className="text-muted-foreground block text-xs">
          지표 「{source.slug}」 를 읽을 수 없습니다 — {series.error.message}
        </span>
      ) : !data ? (
        <span className="text-muted-foreground block h-[220px] text-xs">불러오는 중…</span>
      ) : (
        <Chart
          kind="line"
          data={seriesRows(data, source.periods)}
          x="name"
          series={data.lines.map((line) => ({ key: line.label }))}
          height={220}
          title={title}
          emptyText="아직 센 값이 없습니다."
        />
      )}
      <span className="text-muted-foreground mt-1 block text-xs">
        {[
          data?.computed_at ? `계산 시각 ${shownDateTime(data.computed_at)}` : null,
          '보는 사람의 부서 범위로 센 지금 값',
          source.unknown.length > 0 ? `그림에 쓰지 않은 인자: ${source.unknown.join(', ')}` : null,
        ]
          .filter(Boolean)
          .join(' · ')}
      </span>
      {past && (
        <span className="mt-1 block text-xs text-amber-700 dark:text-amber-400">
          지난 판을 보는 중이지만 이 그림은 지금 값입니다 — 이 판을 쓴 때의 값이 아닙니다.
        </span>
      )}
    </span>
  )
}

/** 지금 고른 추이를 문서 본문의 지표 그림 표시로 — 「추이」 탭의 복사 단추가 쓴다. 캡션의 `[` ·
 * `]` 는 뺀다(마크다운 그림 꼴을 깬다). */
export function figureMarker(
  label: string,
  slug: string,
  opts: {
    split?: string
    filters?: Record<string, string | null>
    period_from?: string
    period_to?: string
    composition?: boolean
  },
): string {
  const params = new URLSearchParams()
  if (opts.split) params.set('split', opts.split)
  for (const [name, value] of Object.entries(opts.filters ?? {})) {
    params.set(`d.${name}`, value ?? '')
  }
  if (opts.period_from) params.set('period_from', opts.period_from)
  if (opts.period_to) params.set('period_to', opts.period_to)
  if (opts.composition) params.set('composition', 'true')
  const query = params.toString()
  const caption = label.replace(/[[\]\n]/g, ' ').trim()
  return `![${caption}](metric:${encodeURIComponent(slug)}${query ? `?${query}` : ''})`
}

/** 「문서용 그림 표시 복사」 — 문서 본문에 붙이면 그 자리에 이 추이가 지금 값으로 그려진다. 복사가
 * 막힌 브라우저에서는 표시를 글자로 보여 손으로 복사하게 한다. */
export function CopyFigureMarker({ marker }: { marker: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'manual'>('idle')
  return (
    <span className="flex flex-wrap items-center gap-2 text-xs">
      <Button
        size="sm"
        variant="outline"
        onClick={() => {
          // http 로 직접 볼 때는 `navigator.clipboard` 가 없다 — 옛 방식까지 쓰는 공용 복사로.
          copyText(marker)
            .then(() => setState('copied'))
            .catch(() => setState('manual'))
        }}
      >
        문서용 그림 표시 복사
      </Button>
      {state === 'copied' && (
        <span className="text-muted-foreground">
          복사했습니다 — 문서 본문에 붙여넣으면 이 추이가 지금 값으로 표시됩니다.
        </span>
      )}
      {state === 'manual' && (
        <Input
          readOnly
          aria-label="문서용 그림 표시"
          className="h-8 w-96 font-mono text-xs"
          value={marker}
          onFocus={(event) => event.currentTarget.select()}
        />
      )}
    </span>
  )
}
