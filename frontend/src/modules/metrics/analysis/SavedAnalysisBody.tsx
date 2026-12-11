/**
 * 저장한 분석을 그 자리에서 지금 센다 — 부서 홈의 위젯 · 문서 속 분석 줄(ADR 0119)이 부른다.
 *
 * 보는 사람의 범위로 지금 셀에서 다시 센다(남긴 결과가 아니다). 그림 도구가 무거워 부르는 쪽이
 * `lazy` 로 받는다 — 그래서 기본 내보내기다.
 */

import { metricsApi } from '@/modules/metrics/api'
import { savedRead } from '@/modules/metrics/analysis/common'
import { RecipeView } from '@/modules/metrics/analysis/RecipeView'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { useResource } from '@/shared/hooks/useResource'

export interface SavedAnalysisBodyProps {
  metricSlug: string
  recipe: string
  params: Record<string, string>
}

export default function SavedAnalysisBody({ metricSlug, recipe, params }: SavedAnalysisBodyProps) {
  const metric = useResource(() => metricsApi.get(metricSlug), [metricSlug])
  if (metric.error) return <ErrorNotice error={metric.error} />
  if (!metric.data) return <p className="text-muted-foreground text-sm">불러오는 중…</p>
  const { read, initial } = savedRead(params)
  return <RecipeView recipe={recipe} metric={metric.data} read={read} initial={initial} />
}
