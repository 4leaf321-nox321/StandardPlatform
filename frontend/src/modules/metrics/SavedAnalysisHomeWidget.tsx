/**
 * 부서 홈에 올린 **저장한 분석** 하나(ADR 0119) — 그 인자로 보는 사람의 범위로 지금 센다.
 *
 * 「대책 효과」 「클레임 예측」 처럼 부서가 회의마다 보는 분석을 홈에 두면, 분석 탭에서 인자를
 * 다시 고르지 않고 열자마자 같은 물음의 지금 답을 본다. 남긴 결과가 아니라 지금 값이다 — 그때의
 * 답은 분석 탭의 「남긴 결과 보기」 에서 본다.
 *
 * 분석 보기는 넓어서 두 칸을 다 쓴다. 메뉴(앞으로 · 뒤로 · 홈 게시 해제)는 뷰 · 지표 위젯과 같다
 * — 자리는 한 줄에서 센다.
 */

import { Suspense, lazy, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, ChevronUp, Loader2, MoreHorizontal, X } from 'lucide-react'

import { metricsApi } from '@/modules/metrics/api'
import type { HomeAnalysis, HomeWidget } from '@/modules/objects/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { TypeIcon } from '@/shared/components/TypeIcon'
import { Button } from '@/shared/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/shared/components/ui/dropdown-menu'

const SavedAnalysisBody = lazy(() => import('@/modules/metrics/analysis/SavedAnalysisBody'))

interface Props {
  widget: HomeWidget & { analysis: HomeAnalysis }
  showWorkspace?: boolean
  canEdit?: boolean
  index?: number
  total?: number
  onChanged?: () => void
}

export function SavedAnalysisHomeWidget({
  widget,
  showWorkspace = false,
  canEdit = false,
  index = 0,
  total = 1,
  onChanged,
}: Props) {
  const { analysis } = widget
  const [busy, setBusy] = useState(false)
  const [failedEdit, setFailedEdit] = useState<Error | null>(null)

  function act(run: () => Promise<unknown>) {
    setBusy(true)
    setFailedEdit(null)
    run()
      .then(() => onChanged?.())
      .catch((caught: unknown) =>
        setFailedEdit(caught instanceof Error ? caught : new Error('알 수 없는 오류')),
      )
      .finally(() => setBusy(false))
  }
  const place = (position: number) =>
    act(() => metricsApi.pinSavedAnalysis(analysis.metric_slug, analysis.id, position))

  return (
    <section className="rounded-md border p-4 lg:col-span-2" aria-label={analysis.name}>
      <div className="mb-1 flex items-center gap-2">
        <TypeIcon name={widget.icon} className="shrink-0" />
        <Link
          to={analysis.link}
          className="min-w-0 flex-1 truncate text-sm font-medium hover:underline"
        >
          {analysis.name}
        </Link>
        <span className="text-muted-foreground shrink-0 text-xs">
          {showWorkspace ? `${widget.workspace_name} · 저장한 분석` : '저장한 분석'}
        </span>
        {canEdit && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="size-7" aria-label="위젯 메뉴">
                <MoreHorizontal className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {index > 0 && (
                <DropdownMenuItem disabled={busy} onSelect={() => place(index - 1)}>
                  <ChevronUp className="mr-1 size-3.5" />
                  앞으로
                </DropdownMenuItem>
              )}
              {index < total - 1 && (
                <DropdownMenuItem disabled={busy} onSelect={() => place(index + 1)}>
                  <ChevronDown className="mr-1 size-3.5" />
                  뒤로
                </DropdownMenuItem>
              )}
              {/* 저장한 분석은 안 지운다 — 홈에서만 내린다. */}
              <DropdownMenuItem
                disabled={busy}
                onSelect={() =>
                  act(() => metricsApi.unpinSavedAnalysis(analysis.metric_slug, analysis.id))
                }
              >
                <X className="mr-1 size-3.5" />홈 게시 해제
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
      <p className="text-muted-foreground mb-3 text-xs">
        <Link to={`/metrics/${analysis.metric_slug}`} className="hover:underline">
          {analysis.metric_label}
        </Link>
        {` · ${analysis.recipe_label} · 지금 값`}
        {analysis.description && ` — ${analysis.description}`}
      </p>

      <ErrorNotice error={failedEdit} className="mb-2" />

      <Suspense
        fallback={
          <div className="text-muted-foreground flex h-24 items-center justify-center">
            <Loader2 className="size-4 animate-spin" />
          </div>
        }
      >
        <SavedAnalysisBody
          metricSlug={analysis.metric_slug}
          recipe={analysis.recipe}
          params={analysis.params}
        />
      </Suspense>
    </section>
  )
}
