/**
 * 통계 설정 — **패널과 따로 산다.**
 *
 * 축·차트 종류를 들고 있는 쪽은 목록 화면이다(뷰를 불러오면 그 뷰의 축으로 열려야
 * 하고, 저장할 때는 지금 축이 함께 담겨야 하니까). 그런데 그 형과 기본값이
 * `SummaryPanel` 안에 있으면, 목록 화면이 패널을 **정적으로** 가져오게 된다 —
 * `lazy()` 로 감싼 것이 무색해지고 차트 라이브러리가 목록을 열 때마다 함께 내려온다
 * (rolldown 이 `INEFFECTIVE_DYNAMIC_IMPORT` 로 알려 준다).
 *
 * 그래서 **그림이 없는 이 조각만** 따로 둔다. 여기에는 값만 있고 import 는 하나뿐이다.
 */

import type { ChartKind } from '@/shared/charts'

export interface SummarySettings {
  groupBy: string
  /** 두 번째 축. 비면 계열이 하나다. */
  splitBy: string
  metric: string
  metricField: string | null
  /** 비면 **서버의 규칙**(`chart_hint` — 날짜 축은 꺾은선, 세부 기준 값이 많으면 히트맵)을 따른다. */
  chart: ChartKind | 'heatmap' | 'box' | 'scatter' | ''
  /** 원값 그림이 쓰는 숫자 칸 — 상자는 x 하나, 산점도는 x·y 둘. */
  x: string
  y: string
  stacked: boolean
  /**
   * desc(큰 값부터) · asc(작은 값부터) · key(키 순 — 날짜는 시간순, 최근 기간부터). 비면 서버가
   * 정한다 — 날짜 축은 시간순, 나머지는 큰 값부터(ADR 0113).
   */
  order: string
  /** 날짜 축의 기간 단위(day · week · month · quarter · year). 비우면 해. */
  grain: string
}

export const DEFAULT_SUMMARY: SummarySettings = {
  groupBy: 'status',
  splitBy: '',
  metric: 'count',
  metricField: null,
  chart: '',
  x: '',
  y: '',
  stacked: false,
  order: '',
  grain: '',
}

export const GRAINS: { value: string; label: string }[] = [
  { value: 'day', label: '일' },
  { value: 'week', label: '주' },
  { value: 'month', label: '월' },
  { value: 'quarter', label: '분기' },
  { value: 'year', label: '해' },
]

export const ORDER_LABELS: Record<string, string> = {
  desc: '큰 값부터',
  asc: '작은 값부터',
  key: '시간순',
}

/** 서버의 통계가 받는 값 — 주소에서 읽을 때 이것만 받는다. */
const METRIC_VALUES = ['count', 'sum', 'avg', 'min', 'max']
const ORDER_VALUES = ['desc', 'asc', 'key']

/**
 * 주소의 통계 설정(`group_by` · `split_by` · `metric` · `metric_field` · `order` · `grain`) —
 * 기본 위에 덮어쓴다. MCP 답의 화면 주소(`group=1&group_by=…`)가 싣고 온다: 안 읽으면 답은 등급별인데
 * 연 화면은 상태별이다. 그림 종류는 주소에 없다(기본 그대로). 고를 것이 정해진 값(metric · order ·
 * grain)은 **모르는 값이면 기본으로** — 손으로 고친 주소 · 다른 판의 주소일 수 있다. 기준 칸은 타입마다
 * 달라 여기서 못 가린다(서버가 거절하면 패널이 그 말을 적는다).
 */
export function summaryFromParams(params: URLSearchParams): SummarySettings {
  const pick = (key: string) => params.get(key)?.trim() ?? ''
  const metric = pick('metric')
  const order = pick('order')
  const grain = pick('grain')
  return {
    ...DEFAULT_SUMMARY,
    groupBy: pick('group_by') || DEFAULT_SUMMARY.groupBy,
    splitBy: pick('split_by'),
    metric: METRIC_VALUES.includes(metric) ? metric : DEFAULT_SUMMARY.metric,
    metricField: pick('metric_field') || null,
    order: ORDER_VALUES.includes(order) ? order : DEFAULT_SUMMARY.order,
    grain: GRAINS.some((one) => one.value === grain) ? grain : DEFAULT_SUMMARY.grain,
  }
}
