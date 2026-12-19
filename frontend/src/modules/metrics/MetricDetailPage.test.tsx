/**
 * 지표 상세가 지키는 것 — **셀마다 목록 조건으로 돌아가고, 계산 시각을 숨기지 않는다.**
 */

import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { Metric, MetricCohort, MetricTable, ReadHeader } from '@/modules/metrics/api'

const metricsApi = vi.hoisted(() => ({
  get: vi.fn(),
  values: vi.fn(),
  series: vi.fn(),
  cohort: vi.fn(),
  dims: vi.fn(),
  runs: vi.fn(),
  analysis: vi.fn(),
  alerts: vi.fn(),
  savedAnalyses: vi.fn(() => Promise.resolve([])),
}))
vi.mock('@/modules/metrics/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/metrics/api')>()),
  metricsApi,
}))
vi.mock('@/shared/charts', () => ({ Chart: () => <div>차트</div> }))
// 검증 표시(ADR 0118)는 제 시험이 따로 본다 — 여기서는 요청을 보내지 않게.
vi.mock('@/modules/checks/DefinitionCheckBadge', () => ({ DefinitionCheckBadge: () => null }))
vi.mock('@/shared/charts/LazyPlot', () => ({ LazyPlot: () => <div>히트맵</div> }))

/** 늦게 불러오는 탭을 기다리는 시간 — 시험 전체가 한꺼번에 돌면 기본 1초로는 모자라다. */
const LAZY_WAIT = 10_000

const METRIC: Metric = {
  id: 'm1',
  slug: 'cases_monthly',
  label: '월별 인입',
  description: '',
  source_type_slug: 'svc_case',
  source_type_label: '시장 서비스',
  spec: {
    measure: 'count',
    time: { address: 'properties.received', grain: 'month' },
    cohort: { address: 'properties.sold', grain: 'month' },
    dimensions: [{ name: 'symptom', address: 'properties.symptom' }],
    filters: [],
    denominator: { metric: 'sales', on: [], time: 'cohort', per: 100 },
    settle_days: 30,
  },
  interval_hours: 24,
  is_active: true,
  overlap: false,
  measure_label: '건수',
  grain: 'month',
  cohort_grain: 'month',
  dims: [
    {
      name: 'symptom',
      address: 'properties.symptom',
      label: '증상',
      kind: 'enum',
      multi: false,
      grain: null,
    },
  ],
  broken: null,
  current_run_id: 'r1',
  last_run_at: '2026-10-04T02:30:00+09:00',
  last_status: 'ok',
  last_error: null,
  cells: 12,
  stale: false,
  analyses: [],
  insights_off: false,
  insights_scanned_at: null,
  created_at: '2026-10-01T00:00:00+09:00',
  updated_at: '2026-10-01T00:00:00+09:00',
}

const HEADER: ReadHeader = {
  slug: 'cases_monthly',
  label: '월별 인입',
  measure: 'count',
  measure_label: '건수',
  grain: 'month',
  cohort_grain: 'month',
  settle_days: 30,
  computed_at: '2026-10-04T02:30:00+09:00',
  watermark: '2026-10-04T02:30:00+09:00',
  stale: false,
  overlap: false,
  unbucketed: 1,
  unbucketed_cohort: 0,
  negative_age: 0,
  truncated: false,
  denominator: {
    metric: 'sales',
    label: '판매 대수',
    measure: 'sum',
    measure_label: '합계',
    time: 'cohort',
    per: 100,
    missing: 0,
    truncated: false,
  },
}

const TABLE: MetricTable = {
  ...HEADER,
  dims: ['symptom'],
  by: ['period'],
  total_count: 3,
  total_value: 3,
  cells: [
    {
      dims: { symptom: '소음' },
      labels: { symptom: '소음' },
      period: '2026-02-01',
      period_label: '2026-02',
      cohort: null,
      cohort_label: null,
      age: null,
      count: 2,
      value_count: 0,
      sum: null,
      min: null,
      max: null,
      avg: null,
      value: 2,
      ratio: 2.5,
      denominator: 80,
      closed: true,
      drill: {
        type_slug: 'svc_case',
        params: {
          'f.symptom.eq': '소음',
          'f.received.gte': '2026-02-01',
          'f.received.lt': '2026-03-01',
        },
        partial: [],
      },
    },
  ],
}

const COHORT: MetricCohort = {
  ...HEADER,
  cumulative: true,
  ages: [0, 1],
  rows: [
    {
      cohort: '2026-01-01',
      label: '2026-01',
      denominator: 100,
      cells: [
        {
          age: 0,
          count: 1,
          value: 1,
          cumulative: 1,
          ratio: 1,
          closed: true,
          drill: { type_slug: 'svc_case', params: { 'f.sold.gte': '2026-01-01' }, partial: [] },
        },
        {
          age: 1,
          count: 1,
          value: 1,
          cumulative: 2,
          ratio: 2,
          closed: true,
          drill: { type_slug: 'svc_case', params: { 'f.sold.gte': '2026-01-01' }, partial: [] },
        },
      ],
    },
  ],
}

async function mount(
  path = '/metrics/cases_monthly',
  metric: Metric = METRIC,
  table: MetricTable = TABLE,
) {
  metricsApi.get.mockResolvedValue(metric)
  metricsApi.dims.mockResolvedValue({
    name: 'symptom',
    label: '증상',
    kind: 'enum',
    values: [{ value: '소음', label: '소음', count: 2 }],
    truncated: false,
  })
  metricsApi.values.mockResolvedValue(table)
  metricsApi.cohort.mockResolvedValue(COHORT)
  const { default: MetricDetailPage } = await import('@/modules/metrics/MetricDetailPage')
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/metrics/:slug" element={<MetricDetailPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('지표 상세', () => {
  it('표의 셀이 목록 조건으로 돌아가고 머리가 계산 시각을 말한다', async () => {
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await waitFor(() => expect(screen.getByText(/계산 시각/)).toBeInTheDocument())
    expect(screen.getByText(/날짜가 없거나 못 읽은 기록 1건/)).toBeInTheDocument()
    expect(metricsApi.values).toHaveBeenCalledWith(
      'cases_monthly',
      expect.objectContaining({ dims: ['symptom'], by: [] }),
    )
    const link = screen.getByRole('link', { name: /2건 보기/ })
    expect(link).toHaveAttribute(
      'href',
      '/o/svc_case?f.symptom.eq=%EC%86%8C%EC%9D%8C&f.received.gte=2026-02-01&f.received.lt=2026-03-01&year=all',
    )
    // 분모가 있으니 비율 열이 선다.
    expect(screen.getByText('2.5')).toBeInTheDocument()
  })

  it('머리가 최종 반영 기간을 적고, 미반영 구간이 있으면 경고를 따로 세운다', async () => {
    await mount('/metrics/cases_monthly', METRIC, {
      ...TABLE,
      data_through: '2026-05-01',
      source_through: '2026-07-01',
      own_gap: true,
      data_gap: true,
      denominator: { ...HEADER.denominator!, grain: 'month', data_through: '2026-09-01' },
    })
    await waitFor(() => expect(screen.getByText(/최종 반영 기간 2026-05/)).toBeInTheDocument())
    // 머리 한 줄에 분자 · 원천 · 분모의 것이 함께 선다(경고 줄도 원천 것을 말하므로 줄로 본다).
    const line = screen.getByText(/최종 반영 기간 2026-05/)
    expect(line).toHaveTextContent('원천 최종 반영 기간 2026-07')
    expect(line).toHaveTextContent('분모 최종 반영 기간 2026-09')
    expect(screen.getByRole('note')).toHaveTextContent(
      '2026-08 이후는 미반영 구간입니다(원천 최종 반영 기간 2026-07) — 이 구간의 0건 · 감소는 수집 지연 때문일 수 있으므로, 데이터 소스의 수집 현황을 확인해야 합니다.',
    )
  })

  it('원천 하나가 수집 실패면 미반영 구간이 아니어도 그 원천을 따로 말한다', async () => {
    await mount('/metrics/cases_monthly', METRIC, {
      ...TABLE,
      data_through: '2026-09-01',
      source_through: '2026-09-01',
      freshness: [
        {
          slug: 'erp',
          name: '가 ERP',
          kind: 'odata',
          type_slug: 'svc_case',
          interval_minutes: 60,
          last_success_at: null,
          last_run_at: '2026-11-07T03:00:00Z',
          failing: true,
          stale: false,
          active: true,
          catching_up: false,
        },
      ],
    })
    await waitFor(() => expect(screen.getByRole('note')).toBeInTheDocument())
    expect(screen.getByRole('note')).toHaveTextContent(
      '원천 「가 ERP」 수집 실패(최종 수집 시각 없음) — 해당 원천의 새 기록이 집계에 빠졌을 수 있습니다.',
    )
    // 원천 최종 반영 기간이 지표의 것과 같으면 따로 안 적는다.
    expect(screen.queryByText(/원천 최종 반영 기간/)).toBeNull()
  })

  it('머무는 기간이 있는 지표는 머리가 「최근 N기간의 합」 이라고 말한다', async () => {
    await mount('/metrics/cases_monthly', METRIC, {
      ...TABLE,
      stay: {
        periods: 24,
        periods_from: 'ref.country.warranty_months',
        periods_from_label: '국가 › 보증 기간',
      },
    })
    await waitFor(() =>
      expect(
        screen.getByText(/기간마다 최근 국가 › 보증 기간만큼\(최대 24기간\)의 합/),
      ).toBeInTheDocument(),
    )
  })

  it('조건 비율은 조건 건수를 그 목록으로 잇고 비율(%) 열을 세운다', async () => {
    // 분모 지표 없이 — 같은 기록 전체가 분모다. 「N건 보기」 는 셀의 전부, 조건 건수는 조건까지.
    const share: Metric = {
      ...METRIC,
      measure_label: '조건 비율',
      spec: {
        ...METRIC.spec,
        measure: 'share',
        share_when: [{ field: 'handling', op: 'eq', value: 'NTF' }],
        denominator: null,
      },
    }
    const cell = TABLE.cells[0]
    await mount('/metrics/cases_monthly', share, {
      ...TABLE,
      measure: 'share',
      measure_label: '조건 비율',
      cells: [
        {
          ...cell,
          count: 8,
          value: 2,
          ratio: 25,
          value_drill: {
            ...cell.drill,
            params: { ...cell.drill.params, 'f.handling.eq': 'NTF' },
          },
        },
      ],
    })
    await waitFor(() => expect(screen.getByText('비율(%)')).toBeInTheDocument())
    expect(screen.getByText('조건 건수')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /8건 보기/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /2건 보기/ }).getAttribute('href')).toContain(
      'f.handling.eq=NTF',
    )
    expect(screen.getByText('25')).toBeInTheDocument()
  })

  it('코호트 탭은 누적을 켜고 끄며 다시 묻는다', async () => {
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '코호트' }))
    await waitFor(() =>
      expect(metricsApi.cohort).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ cumulative: true }),
      ),
    )
    await waitFor(() => expect(screen.getByText('히트맵')).toBeInTheDocument())
    expect(screen.getByText('2026-01')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: /누적/ }))
    await waitFor(() =>
      expect(metricsApi.cohort).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ cumulative: false }),
      ),
    )
  })

  it('코호트 × 경과가 상한에서 잘렸으면 표시한 것과 전체 칸 수를 따로 경고한다', async () => {
    await mount()
    metricsApi.cohort.mockResolvedValue({
      ...COHORT,
      truncated: true,
      trimmed: {
        max_cells: 20000,
        cohorts_total: 1524,
        ages_total: 1516,
        dropped_cells: 1,
        dropped_count: 1,
      },
    })
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '코호트' }))
    await waitFor(() =>
      expect(screen.getByRole('note')).toHaveTextContent(
        '코호트 × 경과가 상한 20,000칸을 넘어 최근 코호트 1개 · 경과 2칸만 표시합니다(전체 코호트 1,524개 × 경과 1,516칸). 표시하지 않은 칸에 기록 1건이 있습니다',
      ),
    )
    // 실은 칸은 그대로 그린다.
    expect(screen.getByText('2026-01')).toBeInTheDocument()
    expect(screen.getByText('히트맵')).toBeInTheDocument()
  })

  it('추이의 기간이 상한을 넘었으면 어디부터 표시했는지와 그 앞의 기록 수를 따로 경고한다', async () => {
    const point = (period: string, count: number) => ({
      period,
      label: period.slice(0, 7),
      count,
      value: count,
      ratio: null,
      prev: null,
      yoy: null,
      closed: true,
      drill: { type_slug: 'svc_case', params: { 'f.received.gte': period }, partial: [] },
    })
    metricsApi.series.mockResolvedValue({
      ...HEADER,
      truncated: true,
      split: null,
      lines_truncated: false,
      lines: [
        {
          key: null,
          label: '전체',
          points: [point('2026-01-01', 4), point('2026-02-01', 5)],
        },
      ],
      trimmed: {
        max_periods: 10000,
        periods_total: 24312,
        shown_from: '2026-01-01',
        earliest: '0001-01-01',
        dropped_cells: 1,
        dropped_count: 1,
      },
    })
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '추이' }))
    await waitFor(() =>
      expect(screen.getByRole('note')).toHaveTextContent(
        '기간이 상한 10,000기간을 넘어 2026-01부터 표시합니다(전체 24,312기간). 그 앞의 기록 1건(가장 이른 기간 0001-01)은 표시하지 않았습니다',
      ),
    )
    // 그린 기간은 그대로 표에 선다.
    expect(screen.getByText('2026-02')).toBeInTheDocument()
  })

  it('그 뒤(2100년부터) 기간의 기록은 표시하지 않았다고 머리가 말한다 — 9999-12-31 하나', async () => {
    await mount()
    metricsApi.cohort.mockResolvedValue({ ...COHORT, later_count: 3, later_from: '2100-01-01' })
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '코호트' }))
    // 같은 화면의 다른 잘림 안내와 같은 말(용어집의 「표시」).
    await waitFor(() =>
      expect(
        screen.getByText(/그 뒤\(2100년부터\) 기록 3건은 표시하지 않았습니다/),
      ).toBeInTheDocument(),
    )
    // 행렬은 그대로 그린다.
    expect(screen.getByText('2026-01')).toBeInTheDocument()
  })

  it('계산 기록은 실패한 계산의 이유를 보여 준다 — 옛 값이 왜 그대로인지', async () => {
    metricsApi.runs.mockResolvedValue([
      {
        id: 'r2',
        job_id: 'j2',
        status: 'failed',
        watermark: null,
        started_at: '2026-10-04T02:30:00+09:00',
        finished_at: '2026-10-04T02:30:01+09:00',
        rows: 0,
        cells: 0,
        error: '[APP-METRICS-0003] 이 타입에 없는 칸입니다: nope',
        stats: {},
      },
      {
        id: 'r1',
        job_id: 'j1',
        status: 'ok',
        watermark: '2026-10-03T02:30:00+09:00',
        started_at: '2026-10-03T02:30:00+09:00',
        finished_at: '2026-10-03T02:30:20+09:00',
        rows: 2000000,
        cells: 5800,
        error: null,
        stats: { unbucketed: 12 },
      },
    ])
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '계산 기록' }))
    await waitFor(() => expect(metricsApi.runs).toHaveBeenCalledWith('cases_monthly'))
    expect(await screen.findByText('실패')).toBeInTheDocument()
    expect(screen.getByText(/이 타입에 없는 칸입니다/)).toBeInTheDocument()
    expect(screen.getByText('성공')).toBeInTheDocument()
    expect(screen.getByText('20초')).toBeInTheDocument()
    expect(screen.getByText('2,000,000')).toBeInTheDocument()
    expect(screen.getByText('5,800')).toBeInTheDocument()
  })

  it('구성비 — 표는 고른 기준의 몫 열을 세우고, 그동안 비율은 함께 안 본다', async () => {
    const cell = TABLE.cells[0]
    await mount('/metrics/cases_monthly', METRIC, {
      ...TABLE,
      composition: 'symptom',
      cells: [
        { ...cell, composition: 40 },
        {
          ...cell,
          dims: { symptom: '발열' },
          labels: { symptom: '발열' },
          count: 3,
          ratio: 3.75,
          composition: 60,
        },
      ],
    })
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('combobox', { name: '구성비(%)' }))
    await userEvent.click(await screen.findByRole('option', { name: '증상의 몫' }))
    await waitFor(() =>
      expect(metricsApi.values).toHaveBeenLastCalledWith(
        'cases_monthly',
        expect.objectContaining({ dims: ['symptom'], composition: 'symptom' }),
      ),
    )
    expect(await screen.findByRole('columnheader', { name: '구성비(%)' })).toBeInTheDocument()
    expect(screen.getByText('40')).toBeInTheDocument()
    expect(screen.getByText('60')).toBeInTheDocument()
    // 구성비는 건수의 몫 — 비율 열은 안 서고 「비율로 보기」 는 잠긴다.
    expect(screen.queryByText('3.75')).not.toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: '비율로 보기' })).toBeDisabled()
  })

  it('구성비 추이 — 선을 나누면 기간마다 100% 로 쌓고 칸이 그 기록으로 간다', async () => {
    const point = (period: string, count: number, composition: number) => ({
      period,
      label: period.slice(0, 7),
      count,
      value: count,
      ratio: null,
      prev: null,
      yoy: null,
      closed: true,
      drill: { type_slug: 'svc_case', params: { 'f.received.gte': period }, partial: [] },
      composition,
    })
    metricsApi.series.mockResolvedValue({
      ...HEADER,
      split: 'symptom',
      lines_truncated: false,
      composition: true,
      lines: [
        {
          key: '소음',
          label: '소음',
          points: [point('2026-01-01', 1, 25), point('2026-02-01', 3, 75)],
        },
        {
          key: '발열',
          label: '발열',
          points: [point('2026-01-01', 3, 75), point('2026-02-01', 1, 25)],
        },
      ],
    })
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '추이' }))
    const share = screen.getByRole('checkbox', { name: /구성비\(%\)/ })
    // 선을 나누지 않으면 몫이 없다.
    expect(share).toBeDisabled()
    await userEvent.click(screen.getByRole('combobox', { name: '선 나누기' }))
    await userEvent.click(await screen.findByRole('option', { name: '증상' }))
    await userEvent.click(screen.getByRole('checkbox', { name: /구성비\(%\)/ }))
    await waitFor(() =>
      expect(metricsApi.series).toHaveBeenLastCalledWith(
        'cases_monthly',
        expect.objectContaining({ split: 'symptom', composition: true }),
      ),
    )
    const table = await screen.findByRole('table', { name: '구성비 표' })
    expect(table).toHaveTextContent('소음(%)')
    expect(screen.getAllByRole('link', { name: '75' })[0]).toHaveAttribute(
      'href',
      '/o/svc_case?f.received.gte=2026-01-01&year=all',
    )
  })

  it('계산 기록은 그 계산이 쓴 규칙 판을 말한다 — 지난달과 왜 다른지', async () => {
    metricsApi.runs.mockResolvedValue([
      {
        id: 'r3',
        job_id: 'j3',
        status: 'ok',
        watermark: '2026-10-10T02:30:00+09:00',
        started_at: '2026-10-10T02:30:00+09:00',
        finished_at: '2026-10-10T02:30:05+09:00',
        rows: 10,
        cells: 6,
        error: null,
        stats: {},
        mode: 'full',
        note: '정의가 바뀌었다(또는 예전 판에서 센 셀이다)',
        rules: [
          {
            name: 'nature',
            fingerprint: '3fa9c2e1' + '0'.repeat(56),
            rules: 5,
            changed_at: '2026-10-09T14:02:00+09:00',
            changed_by: '홍길동',
          },
        ],
      },
    ])
    await mount()
    await waitFor(() => expect(screen.getByText('월별 인입')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('tab', { name: '계산 기록' }))
    expect(await screen.findByRole('columnheader', { name: '규칙 판' })).toBeInTheDocument()
    expect(screen.getByText(/nature 3fa9c2e1 · 규칙 5 · .*홍길동/)).toBeInTheDocument()
  })

  it('경보 알림의 링크는 그 분석을 그 거르기 · 인자로 연다', async () => {
    metricsApi.values.mockClear()
    metricsApi.analysis.mockResolvedValue({
      ...HEADER,
      recipe: 'control',
      method: '라니 u-관리도 v1',
      params: {},
      run_id: 'r1',
      caveats: [],
      excluded: {},
      visible_share: 1,
      axis: 'period',
      window: null,
      kind: 'u',
      per: 100,
      split: null,
      split_label: null,
      baseline_to: null,
      rules: [],
      charts: [],
      other_groups: 0,
    })
    await mount(
      '/metrics/cases_monthly?tab=analysis&recipe=control&axis=period&window=3&d.symptom=%EC%86%8C%EC%9D%8C',
      {
        ...METRIC,
        analyses: [
          { recipe: 'pareto', label: '파레토 · 집중도', ok: true, reason: null },
          { recipe: 'control', label: '관리도', ok: true, reason: null },
        ],
      },
    )
    // 분석 탭은 늦게 불러온다(그림 도구가 무겁다) — 시험 전체가 한꺼번에 돌 때는 1초를 넘긴다.
    await waitFor(
      () =>
        expect(metricsApi.analysis).toHaveBeenCalledWith(
          'cases_monthly',
          'control',
          { axis: 'period', window: '3', split: undefined, baseline_to: undefined },
          expect.objectContaining({ filters: { symptom: '소음' } }),
        ),
      { timeout: LAZY_WAIT },
    )
    expect(metricsApi.values).not.toHaveBeenCalled()
    expect(screen.getByRole('tab', { name: '분석' })).toHaveAttribute('aria-selected', 'true')
  })

  it('경보 탭의 「분석 열기」 는 같은 화면 안에서도 그 인자로 다시 연다', async () => {
    metricsApi.analysis.mockClear()
    metricsApi.analysis.mockResolvedValue({
      ...HEADER,
      recipe: 'changes',
      method: '변화점 v1',
      params: {},
      run_id: 'r1',
      caveats: [],
      excluded: {},
      visible_share: 1,
      axis: 'cohort',
      window: 6,
      kind: 'rate',
      per: 100,
      season_length: 12,
      seasonal: [],
      seasonal_p_value: null,
      dispersion: 1,
      penalty: null,
      min_segment: 3,
      changes: [],
      segments: [],
      points: [],
    })
    metricsApi.alerts.mockResolvedValue([
      {
        id: 'a1',
        metric: 'cases_monthly',
        metric_label: '월별 인입',
        name: '수준 변화',
        recipe: 'changes',
        recipe_label: '계절 · 변화점',
        params: { axis: 'cohort', window: '6' },
        is_active: true,
        last_checked_at: null,
        last_status: 'ok',
        last_error: null,
        events: 0,
        created_at: '2026-10-04T00:00:00+09:00',
        link: '/metrics/cases_monthly?tab=analysis&recipe=changes&axis=cohort&window=6',
      },
    ])
    await mount('/metrics/cases_monthly?tab=alerts', {
      ...METRIC,
      analyses: [{ recipe: 'changes', label: '계절 · 변화점', ok: true, reason: null }],
    })
    await userEvent.click(await screen.findByRole('link', { name: '분석 열기' }))
    await waitFor(
      () =>
        expect(metricsApi.analysis).toHaveBeenCalledWith(
          'cases_monthly',
          'changes',
          { axis: 'cohort', window: '6' },
          expect.anything(),
        ),
      { timeout: LAZY_WAIT },
    )
    expect(screen.getByRole('tab', { name: '분석' })).toHaveAttribute('aria-selected', 'true')
  })

  it('주소의 dims · by · split · cumulative 를 처음에 읽는다 — 지표 응답의 link 가 연 화면', async () => {
    // 표 — 빈 `dims` 는 「묶지 않음」, `by` 는 기간 · 코호트 하나만 읽는다.
    metricsApi.values.mockClear()
    await mount('/metrics/cases_monthly?dims=&by=period&period_from=2026-01-01')
    await waitFor(() =>
      expect(metricsApi.values).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ dims: [], by: ['period'], period_from: '2026-01-01' }),
      ),
    )
    cleanup()
    metricsApi.values.mockClear()
    await mount('/metrics/cases_monthly?tab=table&dims=symptom&by=age&composition=symptom')
    await waitFor(() =>
      expect(metricsApi.values).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ dims: ['symptom'], by: [], composition: 'symptom' }),
      ),
    )
    cleanup()
    // 추이 — 선 나누기와 구성비('true').
    metricsApi.series.mockClear()
    metricsApi.series.mockResolvedValue({
      ...HEADER,
      split: 'symptom',
      lines_truncated: false,
      composition: true,
      lines: [],
    })
    await mount('/metrics/cases_monthly?tab=series&split=symptom&composition=true')
    await waitFor(() =>
      expect(metricsApi.series).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ split: 'symptom', composition: true }),
      ),
    )
    cleanup()
    // 코호트 — 'false' 일 때만 누적을 끈다(화면의 기본은 누적).
    metricsApi.cohort.mockClear()
    await mount('/metrics/cases_monthly?tab=cohort&cumulative=false')
    await waitFor(() =>
      expect(metricsApi.cohort).toHaveBeenCalledWith(
        'cases_monthly',
        expect.objectContaining({ cumulative: false }),
      ),
    )
    expect(screen.getByRole('checkbox', { name: /누적/ })).not.toBeChecked()
    cleanup()
    // 분석이 연 화면에서는 같은 이름이 그 분석의 인자로도 간다(관리도의 split).
    metricsApi.analysis.mockClear()
    metricsApi.analysis.mockReturnValue(new Promise(() => {}))
    await mount('/metrics/cases_monthly?tab=analysis&recipe=control&split=symptom', {
      ...METRIC,
      analyses: [{ recipe: 'control', label: '관리도', ok: true, reason: null }],
    })
    await waitFor(
      () =>
        expect(metricsApi.analysis).toHaveBeenCalledWith(
          'cases_monthly',
          'control',
          expect.objectContaining({ split: 'symptom' }),
          expect.anything(),
        ),
      { timeout: LAZY_WAIT },
    )
  })

  it('경보 탭은 이 지표에 건 내 경보를 보인다', async () => {
    metricsApi.alerts.mockResolvedValue([])
    await mount('/metrics/cases_monthly?tab=alerts')
    await waitFor(() => expect(metricsApi.alerts).toHaveBeenCalledWith('cases_monthly'))
    expect(await screen.findByText('이 지표에 건 내 경보가 없습니다.')).toBeInTheDocument()
  })
})
