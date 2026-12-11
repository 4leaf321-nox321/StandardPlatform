/**
 * 분석 이름 하나 → 그 보기(ADR 0014). 분석 탭 · 부서 홈의 저장한 분석 · 남긴 결과(ADR 0119)가
 * 같은 것을 부른다 — 고르는 표를 셋이 따로 두면 새 분석을 더할 때 한 자리만 빠진다.
 *
 * 그림 도구(plotly)가 무거워 이것을 부르는 쪽은 `lazy` 로 받는다.
 */

import type { ComponentType } from 'react'

import type { Metric, ReadOptions } from '@/modules/metrics/api'
import { AssocView } from '@/modules/metrics/analysis/AssocView'
import { ChangesView } from '@/modules/metrics/analysis/ChangesView'
import { ControlView } from '@/modules/metrics/analysis/ControlView'
import { CoverageView } from '@/modules/metrics/analysis/CoverageView'
import { CutinView } from '@/modules/metrics/analysis/CutinView'
import { ForecastView } from '@/modules/metrics/analysis/ForecastView'
import { GroupsView } from '@/modules/metrics/analysis/GroupsView'
import { LifeView } from '@/modules/metrics/analysis/LifeView'
import { LogitView } from '@/modules/metrics/analysis/LogitView'
import { ParetoView } from '@/modules/metrics/analysis/ParetoView'
import { ProfileView } from '@/modules/metrics/analysis/ProfileView'
import { RatioView } from '@/modules/metrics/analysis/RatioView'
import { RecurrenceView } from '@/modules/metrics/analysis/RecurrenceView'
import { SprtView } from '@/modules/metrics/analysis/SprtView'
import type { AnalysisViewProps } from '@/modules/metrics/analysis/SprtView'

const VIEWS: Record<string, ComponentType<AnalysisViewProps>> = {
  pareto: ParetoView,
  life: LifeView,
  forecast: ForecastView,
  control: ControlView,
  changes: ChangesView,
  sprt: SprtView,
  ratio: RatioView,
  groups: GroupsView,
  cutin: CutinView,
  coverage: CoverageView,
  recurrence: RecurrenceView,
  profile: ProfileView,
  logit: LogitView,
  assoc: AssocView,
}

export interface RecipeViewProps {
  recipe: string
  metric: Metric
  read: ReadOptions
  initial?: Record<string, string>
}

export function RecipeView({ recipe, metric, read, initial }: RecipeViewProps) {
  const View = VIEWS[recipe]
  if (!View) return <p className="text-muted-foreground text-sm">모르는 분석입니다: {recipe}</p>
  return <View metric={metric} read={read} initial={initial} />
}

export default RecipeView
