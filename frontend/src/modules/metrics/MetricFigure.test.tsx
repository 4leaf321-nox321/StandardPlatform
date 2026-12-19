/**
 * 문서 속 살아 있는 지표 그림(ADR 0118) — **본문에는 물음을 적고, 열 때마다 보는 사람의 범위로
 * 지금 값을 그리며, 계산 시각 · 「지표 열기」 를 늘 단다. 지난 판에서 열어도 지금 값이라고
 * 밝히고, 못 읽으면 문서는 선 채 그 까닭을 적는다.**
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const metricsApi = vi.hoisted(() => ({ series: vi.fn() }))
/** 그림 도구가 그리다 멈춘 때를 흉내 낸다. */
const chart = vi.hoisted(() => ({ broken: false }))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/shared/charts', () => ({
  Chart: ({ data }: { data: unknown[] }) => {
    if (chart.broken) throw new Error('그림 도구가 멈췄습니다')
    return <div>그림 {data.length}기간</div>
  },
}))

import { figureMarker, metricSource } from '@/modules/metrics/MetricFigure'
import { MarkdownView } from '@/modules/objects/MarkdownView'

function series(extra: Record<string, unknown> = {}) {
  return {
    slug: 'cases',
    label: '월 인입',
    measure: 'count',
    denominator: null,
    computed_at: '2026-12-08T02:30:00+09:00',
    link: '/metrics/cases?tab=series&split=symptom',
    lines: [
      {
        key: null,
        label: '소음',
        points: Array.from({ length: 20 }, (_, i) => ({
          period: `2025-${String((i % 12) + 1).padStart(2, '0')}-0${Math.floor(i / 12) + 1}`,
          label: `${i}`,
          count: i,
          value: i,
          ratio: null,
          closed: true,
        })),
      },
    ],
    ...extra,
  }
}

function show(body: string, past = false) {
  render(
    <MemoryRouter>
      <MarkdownView body={body} photos={[]} past={past} />
    </MemoryRouter>,
  )
}

describe('문서 속 지표 그림', () => {
  beforeEach(() => {
    metricsApi.series.mockReset()
  })

  it('표시를 읽고, 추이 탭의 복사 표시와 왕복한다', () => {
    const marker = figureMarker('월 [인입]', 'cases', {
      split: 'symptom',
      filters: { base_model: 'A 60', factory: null },
      period_from: '2026-01-01',
      composition: true,
    })
    expect(marker.startsWith('![월  인입 ](metric:cases?split=symptom')).toBe(false)
    expect(marker).toMatch(/^!\[월 {2}인입\]\(metric:cases\?split=symptom&/)
    const src = marker.slice(marker.indexOf('(') + 1, -1)
    expect(metricSource(src)).toEqual({
      slug: 'cases',
      split: 'symptom',
      filters: { base_model: 'A 60', factory: null },
      period_from: '2026-01-01',
      period_to: undefined,
      composition: true,
      periods: 12,
      unknown: [],
    })
    expect(metricSource('metric:cases?periods=500&shape=pie')).toMatchObject({
      periods: 120,
      unknown: ['shape'],
    })
    expect(metricSource('photo:abc')).toBeNull()
  })

  it('보는 사람의 범위로 지금 값을 그리고 계산 시각 · 지표 열기를 단다', async () => {
    metricsApi.series.mockResolvedValue(series())
    show('# 보고\n\n![증상별 월 인입](metric:cases?split=symptom&d.base_model=A60&periods=6)\n')
    expect(await screen.findByText('그림 6기간')).toBeInTheDocument()
    expect(metricsApi.series).toHaveBeenCalledWith('cases', {
      split: 'symptom',
      filters: { base_model: 'A60' },
      period_from: undefined,
      period_to: undefined,
      composition: false,
    })
    expect(screen.getByText('증상별 월 인입')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '지표 열기' })).toHaveAttribute(
      'href',
      '/metrics/cases?tab=series&split=symptom',
    )
    expect(
      screen.getByText(/계산 시각 .* · 보는 사람의 부서 범위로 센 지금 값/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/지난 판을 보는 중/)).toBeNull()
    // 그림만 선 문단은 <p> 안에 두지 않는다(블록이라).
    expect(screen.getByTestId('metric-figure').closest('p')).toBeNull()
  })

  it('지난 판에서도 지금 값이라고 밝히고, 못 읽으면 까닭을 적는다', async () => {
    metricsApi.series.mockImplementation(() => Promise.reject(new Error('없는 지표입니다: gone')))
    show('![사라진 지표](metric:gone)', true)
    expect(
      await screen.findByText(/지표 「gone」 를 읽을 수 없습니다 — 없는 지표입니다/),
    ).toBeInTheDocument()
    expect(screen.getByText(/지난 판을 보는 중이지만 이 그림은 지금 값입니다/)).toBeInTheDocument()
  })
})

describe('문서 속 지표 그림 — 본문의 표시 하나가 화면을 넘어뜨리지 않는다(2026-12-19 점검 C5)', () => {
  beforeEach(() => {
    metricsApi.series.mockReset()
    chart.broken = false
  })

  it('slug 가 서버의 꼴이 아닌 표시는 부르지 않고 「읽을 수 없습니다」 를 적는다', async () => {
    // 전에는 `%2F` · `%3F` 를 푼 slug 를 경로에 그대로 붙여 `/api/metrics/../health?/series`, 곧
    // `/api/health` 를 불렀고, 그 답을 추이로 그리다 객체 상세 화면 전체가 오류가 됐다.
    metricsApi.series.mockResolvedValue({ status: 'ok', version: 'v0.4.124' })
    show(
      '앞 문단\n\n![개요](metric:..%2Fhealth%3F)\n\n![](metric:Cases?split=x)\n\n' +
        '![](metric:%E0%A4%A)\n\n![](metric:)\n\n뒤 문단',
    )
    expect(
      await screen.findByText(
        '지표 「../health?」 를 읽을 수 없습니다 — 표시의 지표 slug 는 소문자로 시작하는 영문 · 숫자 · 밑줄 32자 이내여야 합니다.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('개요')).toBeInTheDocument()
    expect(screen.getByText(/^지표 「Cases」 를 읽을 수 없습니다/)).toBeInTheDocument()
    expect(screen.getByText(/^지표 「\(비어 있음\)」 를 읽을 수 없습니다/)).toBeInTheDocument()
    // 못 푸는 `%` 도 캡션만 남기지 않고 지표 그림 자리에 까닭을 적는다.
    expect(screen.getAllByText(/를 읽을 수 없습니다 — 표시의 지표 slug/)).toHaveLength(4)
    expect(screen.getByText('앞 문단')).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    expect(metricsApi.series).not.toHaveBeenCalled()
    // 열 지표가 없으니 「지표 열기」 도 달지 않는다.
    expect(screen.queryByRole('link', { name: '지표 열기' })).toBeNull()
  })

  it('추이가 아닌 답은 그리지 않고 까닭을 적는다', async () => {
    metricsApi.series.mockResolvedValue({ status: 'ok', version: 'v0.4.124' })
    show('![월 인입](metric:cases)\n\n뒤 문단')
    expect(
      await screen.findByText(
        '지표 「cases」 를 읽을 수 없습니다 — 지표 추이가 아닌 답을 받았습니다.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
  })

  it('그림 하나가 그리다 멈춰도 그 자리만 까닭을 적고 문서는 선다', async () => {
    chart.broken = true
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    metricsApi.series.mockResolvedValue(series())
    show('# 보고\n\n![월 인입](metric:cases)\n\n뒤 문단')
    expect(
      await screen.findByText('지표 「cases」 를 표시하지 못했습니다 — 그림 도구가 멈췄습니다'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '보고' })).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    quiet.mockRestore()
  })
})
