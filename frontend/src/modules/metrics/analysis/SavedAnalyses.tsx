/**
 * 저장한 분석(ADR 0118) — 분석 탭에서 본 인자를 이름 붙여 두고, 부서와 함께 쓰고, 다시 연다.
 *
 * 대책 효과(전후 비교의 적용일 · 모델 거르기)나 클레임 예측의 보증 기간을 매번 다시 고르면 같은
 * 물음에 회의마다 다른 인자로 답하게 된다. **결과는 저장하지 않는다** — 열면 분석 탭이 그 인자로
 * 지금 셀에서 다시 센다(보는 사람의 부서로). 저장하는 인자는 지금 결과의 화면 주소에서 읽는다 —
 * 서버가 화면이 다시 여는 이름으로만 지은 것이라, 저장한 것을 열면 지금 본 화면이 그대로 선다.
 *
 * 줄마다의 메뉴(ADR 0119) — 그때의 답이 필요하면 「결과 남기기」, 부서가 늘 보는 것이면 「홈
 * 게시」, 순차 검정 · 관리도 · 변화점이면 그 인자 그대로 「경보 저장」, 보고 문서에 지금 값으로
 * 넣으려면 「문서용 표시 복사」.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { BookmarkPlus, MoreHorizontal, TriangleAlert } from 'lucide-react'

import type { AlertRecipe, Metric, SavedAnalysis } from '@/modules/metrics/api'
import { metricsApi } from '@/modules/metrics/api'
import { AlertSave } from '@/modules/metrics/analysis/AlertSave'
import { KeepResultDialog, KeptResultsDialog } from '@/modules/metrics/analysis/KeptResults'
import { CopiedMarker, embedMarker, useMarkerCopy } from '@/modules/objects/DocEmbeds'
import { OwnerWorkspacePicker } from '@/modules/workspaces/OwnerWorkspacePicker'
import { useAuth } from '@/shared/auth/AuthContext'
import { defaultOwnerWorkspace, isAnyManager } from '@/shared/auth/roles'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/shared/components/ui/dropdown-menu'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'

/** 분석 화면 주소 → (분석, 인자). `tab` · `recipe` 는 인자가 아니다. */
export function analysisOf(
  link: string | null | undefined,
): { recipe: string; params: Record<string, string> } | null {
  if (!link) return null
  const search = new URLSearchParams(link.split('?')[1] ?? '')
  const recipe = search.get('recipe')
  if (search.get('tab') !== 'analysis' || !recipe) return null
  const params: Record<string, string> = {}
  search.forEach((value, key) => {
    if (key !== 'tab' && key !== 'recipe') params[key] = value
  })
  return { recipe, params }
}

/** 경보를 걸 수 있는 분석(ADR 0016) — 「새로 나온 것」 의 뜻이 서는 셋. */
const ALERT_RECIPES: readonly string[] = ['sprt', 'control', 'changes']

/** 줄 아래의 작은 표시 — 홈 · 남긴 결과 · 내 경보. */
export function savedBadges(row: SavedAnalysis): string[] {
  const out: string[] = []
  if (row.on_home) out.push('홈 게시')
  if (row.kept) out.push(`남긴 결과 ${row.kept}`)
  if (row.alerts) out.push(`내 경보 ${row.alerts}`)
  return out
}

export interface SavedAnalysesProps {
  metric: Metric
  /** 지금 보는 분석 — 이름과, 그 결과가 알린 화면 주소(아직 결과가 없으면 null). */
  current: { recipe: string; label: string; link: string | null } | null
}

export function SavedAnalyses({ metric, current }: SavedAnalysesProps) {
  const listed = useResource(() => metricsApi.savedAnalyses(metric.slug), [metric.slug])
  const [saving, setSaving] = useState(false)
  const [removing, setRemoving] = useState<SavedAnalysis | null>(null)
  const [keeping, setKeeping] = useState<SavedAnalysis | null>(null)
  const [viewing, setViewing] = useState<SavedAnalysis | null>(null)
  const [alerting, setAlerting] = useState<SavedAnalysis | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const marker = useMarkerCopy()
  const found = analysisOf(current?.link)
  // 다른 분석의 결과가 남긴 주소로는 저장하지 않는다 — 고르개를 옮긴 직후 한순간.
  const savable = found !== null && found.recipe === current?.recipe
  const rows = listed.data ?? []

  return (
    <section className="space-y-2" aria-label="저장한 분석">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">저장한 분석</h3>
        <Button
          size="sm"
          variant="outline"
          disabled={!savable}
          title={savable ? undefined : '분석 결과가 표시된 뒤 저장할 수 있습니다'}
          onClick={() => setSaving(true)}
        >
          <BookmarkPlus className="mr-1 size-4" aria-hidden />
          분석 저장
        </Button>
      </div>
      <ErrorNotice error={listed.error ?? error} />
      {marker.shown && (
        <CopiedMarker
          marker={marker.shown.marker}
          copied={marker.shown.copied}
          kind="analysis"
          personal={marker.shown.personal}
        />
      )}
      {rows.length === 0 ? (
        <p className="text-muted-foreground text-xs">
          아직 없습니다. 분석 인자를 선택한 뒤 「분석 저장」 을 클릭하면 다음에 같은 인자로 다시
          엽니다.
        </p>
      ) : (
        <ul className="space-y-1 text-sm">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-start gap-x-2 gap-y-0.5">
              <Link to={row.link} className="font-medium hover:underline">
                {row.name}
              </Link>
              <span className="text-muted-foreground text-xs leading-5">
                {[
                  row.recipe_label,
                  row.workspace_label ? `${row.workspace_label} 함께` : '내 것',
                  row.mine ? '' : row.owner_label,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
              {savedBadges(row).length > 0 && (
                <span className="text-xs leading-5 text-sky-700 dark:text-sky-400">
                  {savedBadges(row).join(' · ')}
                </span>
              )}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="size-5"
                    aria-label={`「${row.name}」 메뉴`}
                  >
                    <MoreHorizontal className="size-3.5" aria-hidden />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem
                    disabled={row.problem !== null}
                    onSelect={() => setKeeping(row)}
                  >
                    결과 남기기
                  </DropdownMenuItem>
                  <DropdownMenuItem disabled={!row.kept} onSelect={() => setViewing(row)}>
                    남긴 결과 보기{row.kept ? ` (${row.kept})` : ''}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onSelect={() =>
                      marker.copy(
                        embedMarker('analysis', row.name, metric.slug, row.id),
                        !row.workspace_slug,
                      )
                    }
                  >
                    문서용 표시 복사
                  </DropdownMenuItem>
                  {ALERT_RECIPES.includes(row.recipe) && (
                    <DropdownMenuItem
                      disabled={row.problem !== null}
                      onSelect={() => setAlerting(row)}
                    >
                      경보 저장
                    </DropdownMenuItem>
                  )}
                  {row.can_pin && (
                    <DropdownMenuItem
                      onSelect={() => {
                        setError(null)
                        const done = row.on_home
                          ? metricsApi.unpinSavedAnalysis(metric.slug, row.id)
                          : metricsApi.pinSavedAnalysis(metric.slug, row.id)
                        done
                          .then(() => listed.reload())
                          .catch((caught: unknown) =>
                            setError(
                              caught instanceof Error ? caught : new Error('알 수 없는 오류'),
                            ),
                          )
                      }}
                    >
                      {row.on_home
                        ? `${row.workspace_label ?? '부서'} 홈 게시 해제`
                        : `${row.workspace_label ?? '부서'} 홈 게시`}
                    </DropdownMenuItem>
                  )}
                  {row.can_edit && (
                    <>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem
                        className="text-destructive"
                        onSelect={() => setRemoving(row)}
                      >
                        삭제
                      </DropdownMenuItem>
                    </>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
              {row.description && (
                <p className="text-muted-foreground w-full text-xs">{row.description}</p>
              )}
              {row.problem && (
                <p className="flex w-full items-start gap-1 text-xs text-amber-700 dark:text-amber-400">
                  <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                  지표 정의가 바뀌어 이 인자가 맞지 않습니다 — {row.problem}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
      {saving && found && current && (
        <SaveAnalysisDialog
          metric={metric}
          recipe={found.recipe}
          recipeLabel={current.label}
          params={found.params}
          onClose={() => setSaving(false)}
          onSaved={() => {
            setSaving(false)
            listed.reload()
          }}
        />
      )}
      {keeping && (
        <KeepResultDialog
          metric={metric}
          saved={keeping}
          onClose={() => setKeeping(null)}
          onKept={() => {
            setKeeping(null)
            listed.reload()
          }}
        />
      )}
      {viewing && (
        <KeptResultsDialog
          metric={metric}
          saved={viewing}
          onClose={() => setViewing(null)}
          onChanged={() => listed.reload()}
        />
      )}
      {alerting && (
        <AlertSave
          metric={metric}
          recipe={alerting.recipe as AlertRecipe}
          params={alerting.params}
          saved={{ id: alerting.id, name: alerting.name }}
          onClose={() => {
            setAlerting(null)
            listed.reload()
          }}
        />
      )}
      <ConfirmDialog
        open={removing !== null}
        title="저장한 분석 삭제"
        description={
          removing?.workspace_label
            ? `「${removing.name}」 을 삭제합니다 — ${removing.workspace_label} 사람 모두의 목록과 홈에서 사라지고, 남긴 결과도 함께 삭제됩니다. 이 분석에서 만든 경보는 그대로 돕니다.`
            : `「${removing?.name ?? ''}」 을 삭제합니다. 남긴 결과도 함께 삭제됩니다. 이 분석에서 만든 경보는 그대로 돕니다.`
        }
        confirmLabel="삭제"
        destructive
        onConfirm={async () => {
          if (removing) await metricsApi.removeSavedAnalysis(metric.slug, removing.id)
          listed.reload()
        }}
        onClose={() => setRemoving(null)}
      />
    </section>
  )
}

interface SaveAnalysisDialogProps {
  metric: Metric
  recipe: string
  recipeLabel: string
  params: Record<string, string>
  onClose: () => void
  onSaved: () => void
}

function SaveAnalysisDialog({
  metric,
  recipe,
  recipeLabel,
  params,
  onClose,
  onSaved,
}: SaveAnalysisDialogProps) {
  const { user } = useAuth()
  // 함께 쓸 부서 — 내가 관리자인 부서 중에서(저장된 뷰와 같은 규칙).
  const [workspace, setWorkspace] = useState(() => defaultOwnerWorkspace(user, null))
  const canShare = isAnyManager(user) && workspace !== null
  const [name, setName] = useState(`${metric.label} · ${recipeLabel}`)
  const [description, setDescription] = useState('')
  const [share, setShare] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const count = Object.keys(params).length

  async function save() {
    setBusy(true)
    setError(null)
    try {
      await metricsApi.saveAnalysis(metric.slug, {
        name: name.trim(),
        description: description.trim(),
        recipe,
        params,
        workspace_slug: share ? workspace : null,
      })
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>분석 저장</DialogTitle>
          <DialogDescription>
            지금 보는 「{recipeLabel}」 의 인자 {count}개를 이름 붙여 둡니다. 결과는 저장하지
            않습니다 — 열 때마다 지금 기록으로 다시 계산합니다.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim()) void save()
          }}
        >
          <div className="space-y-1">
            <Label htmlFor="saved-analysis-name">이름</Label>
            <Input
              id="saved-analysis-name"
              autoFocus
              value={name}
              maxLength={120}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="saved-analysis-description">설명</Label>
            <Textarea
              id="saved-analysis-description"
              value={description}
              maxLength={1000}
              rows={2}
              placeholder="언제 · 무엇에 쓰는 분석인가 — 「대책 회의에서 매달」 처럼"
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>
          {canShare ? (
            <div className="space-y-2">
              <label className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4"
                  checked={share}
                  onChange={(event) => setShare(event.target.checked)}
                />
                <span>
                  <span className="font-medium">부서와 함께 쓰기</span>
                  <span className="text-muted-foreground block text-xs">
                    부서 사람 모두의 목록에 표시됩니다. 삭제하는 것은 부서 관리자만.
                  </span>
                </span>
              </label>
              {share && (
                <OwnerWorkspacePicker
                  className="w-full"
                  value={workspace}
                  onChange={setWorkspace}
                />
              )}
            </div>
          ) : (
            <p className="text-muted-foreground text-xs">
              내 것으로 저장됩니다. 부서와 함께 사용하는 분석은 부서 관리자가 저장합니다.
            </p>
          )}
          <ErrorNotice error={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
            <Button type="submit" disabled={busy || !name.trim()}>
              저장
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
