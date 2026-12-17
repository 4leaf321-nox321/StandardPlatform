/**
 * 저장된 뷰 — **조건을 이름 붙여 두고, 부서와 함께 쓴다.**
 *
 * 부서 뷰가 먼저, 내 뷰가 뒤에 선다. 지금 조건을 저장하면 내 것이 되고, 부서 관리자는
 * 「부서와 함께 쓰기」 를 켤 수 있다. 전사 뷰는 여기 없다 — 타입 정의의 `list_view`
 * 가 그 자리라서, 여기까지 두면 「어느 것이 기본이지」 를 아무도 답 못 한다.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Bookmark,
  BookmarkPlus,
  Check,
  ClipboardCopy,
  House,
  ShieldAlert,
  Trash2,
  Users,
} from 'lucide-react'

import { viewApi } from '@/modules/objects/api'
import { CopiedMarker, embedMarker, useMarkerCopy } from '@/modules/objects/DocEmbeds'
import type { Condition, SavedView, SavedViewQuery, SavedViewSummary } from '@/modules/objects/api'
import { SaveRuleDialog } from '@/modules/rules/SaveRuleDialog'
import { useAuth } from '@/shared/auth/AuthContext'
import { OwnerWorkspacePicker } from '@/modules/workspaces/OwnerWorkspacePicker'
import { defaultOwnerWorkspace, isAnyManager } from '@/shared/auth/roles'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/shared/components/ui/dropdown-menu'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'

interface ViewPickerProps {
  typeSlug: string
  /** 지금 걸린 것 — 저장할 내용. */
  current: SavedViewQuery
  /** 지금 통계 설정. 펼쳐 두고 저장하면 **기준까지 담긴다.** 안 펼쳤으면 null. */
  summary?: SavedViewSummary | null
  /** 지금 적용된 뷰(있으면). 조건을 손대면 호스트가 null 로 되돌린다. */
  activeId: string | null
  onApply: (view: SavedView) => void
  onClear: () => void
  /** 부서와 함께 쓸 때의 기본 부서 — 홈에서 왔으면 그 부서(`home=`). */
  homeWorkspace?: string | null
}

export function ViewPicker({
  typeSlug,
  current,
  summary = null,
  activeId,
  onApply,
  onClear,
  homeWorkspace = null,
}: ViewPickerProps) {
  const views = useResource(() => viewApi.list(typeSlug), [typeSlug])
  const { user } = useAuth()
  const [saving, setSaving] = useState(false)
  /** 데이터 규칙으로 저장(ADR 0120) — 관리자만. 저장한 규칙의 이름은 안내 한 줄로. */
  const [ruling, setRuling] = useState(false)
  const [ruled, setRuled] = useState<string | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const marker = useMarkerCopy()
  const list = views.data ?? []
  const shared = list.filter((one) => one.workspace_slug)
  const mine = list.filter((one) => !one.workspace_slug)
  const active = list.find((one) => one.id === activeId) ?? null
  const hasSomething =
    current.q.trim() !== '' || current.conditions.length > 0 || Boolean(current.status)
  // 규칙은 조건만 담는다 — 상태 거르기는 조건 한 줄로, 검색어는 담지 않는다(알린다).
  const ruleConditions: Condition[] = [
    ...current.conditions,
    ...(current.status ? [{ field: 'status', op: 'eq' as const, value: current.status }] : []),
  ]

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button size="sm" variant={active ? 'secondary' : 'outline'} className="h-7">
            <Bookmark className="mr-1 size-3.5" />
            {active ? active.name : '뷰'}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64">
          {shared.length > 0 && (
            <>
              <DropdownMenuLabel className="text-muted-foreground text-xs">
                부서와 함께
              </DropdownMenuLabel>
              {shared.map((one) => (
                <DropdownMenuItem key={one.id} onSelect={() => onApply(one)}>
                  <Users className="text-muted-foreground mr-1 size-3.5" />
                  <span className="flex-1 truncate">{one.name}</span>
                  {one.id === activeId && <Check className="size-3.5" />}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
            </>
          )}
          {mine.length > 0 && (
            <>
              <DropdownMenuLabel className="text-muted-foreground text-xs">내 것</DropdownMenuLabel>
              {mine.map((one) => (
                <DropdownMenuItem key={one.id} onSelect={() => onApply(one)}>
                  <span className="flex-1 truncate">{one.name}</span>
                  {one.id === activeId && <Check className="size-3.5" />}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
            </>
          )}
          {list.length === 0 && !views.loading && (
            <DropdownMenuLabel className="text-muted-foreground text-xs font-normal">
              저장된 뷰가 없습니다. 조건을 걸고 저장하세요.
            </DropdownMenuLabel>
          )}
          <DropdownMenuItem disabled={!hasSomething} onSelect={() => setSaving(true)}>
            <BookmarkPlus className="mr-1 size-3.5" />
            지금 조건을 뷰로 저장…
          </DropdownMenuItem>
          {active && (
            <DropdownMenuItem onSelect={onClear}>뷰 해제 — 조건 전부 삭제</DropdownMenuItem>
          )}
          {/* 「이 조건에 맞는 것이 있으면 안 된다」 로 저장 — 밤마다 확인한다(ADR 0120). */}
          {isAnyManager(user) && (
            <DropdownMenuItem
              disabled={ruleConditions.length === 0}
              onSelect={() => {
                setRuled(null)
                setRuling(true)
              }}
            >
              <ShieldAlert className="mr-1 size-3.5" />
              지금 조건을 데이터 규칙으로 저장…
            </DropdownMenuItem>
          )}
          {/* **부서 뷰만 홈에 오른다.** 개인 뷰를 부서 홈에 붙이면 같은 화면을 보는
              사람마다 다른 것이 뜨고, 그때 「내 홈에는 왜 그게 없지」 를 아무도 설명
              하지 못한다. */}
          {active?.can_edit && active.workspace_slug && (
            <DropdownMenuItem
              onSelect={() => {
                setError(null)
                viewApi
                  .update(typeSlug, active.id, { on_home: active.home_order === null })
                  .then(() => views.reload())
                  .catch((caught: unknown) =>
                    setError(caught instanceof Error ? caught : new Error('알 수 없는 오류')),
                  )
              }}
            >
              <House className="mr-1 size-3.5" />
              {active.home_order === null ? '부서 홈 게시' : '부서 홈 게시 해제'}
            </DropdownMenuItem>
          )}
          {/* 보고 문서에 이 뷰를 지금 값으로 넣는 줄(ADR 0119) — 개인 뷰는 만든 사람만 본다. */}
          {active && (
            <DropdownMenuItem
              onSelect={() =>
                marker.copy(
                  embedMarker('view', active.name, typeSlug, active.id),
                  !active.workspace_slug,
                )
              }
            >
              <ClipboardCopy className="mr-1 size-3.5" />
              문서용 표시 복사
            </DropdownMenuItem>
          )}
          {active?.can_edit && (
            <DropdownMenuItem
              className="text-destructive"
              onSelect={() => {
                setError(null)
                viewApi
                  .remove(typeSlug, active.id)
                  .then(() => {
                    views.reload()
                    onClear()
                  })
                  .catch((caught: unknown) =>
                    setError(caught instanceof Error ? caught : new Error('알 수 없는 오류')),
                  )
              }}
            >
              <Trash2 className="mr-1 size-3.5" />「{active.name}」 삭제
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      {error && <ErrorNotice error={error} className="basis-full" />}
      {marker.shown && (
        <span className="basis-full">
          <CopiedMarker
            marker={marker.shown.marker}
            copied={marker.shown.copied}
            kind="view"
            personal={marker.shown.personal}
          />
        </span>
      )}
      {ruled && (
        <p className="text-muted-foreground basis-full text-xs">
          데이터 규칙 「{ruled}」 을 저장했습니다 — 위반은{' '}
          <Link to="/quality#data-rules" className="underline">
            데이터 품질
          </Link>
          에서 확인합니다.
        </p>
      )}
      {ruling && (
        <SaveRuleDialog
          typeSlug={typeSlug}
          conditions={ruleConditions}
          droppedQuery={current.q.trim()}
          homeWorkspace={homeWorkspace}
          onClose={() => setRuling(false)}
          onSaved={(rule) => {
            setRuling(false)
            setRuled(rule.name)
          }}
        />
      )}
      {saving && (
        <SaveViewDialog
          typeSlug={typeSlug}
          query={current}
          summary={summary}
          homeWorkspace={homeWorkspace}
          onClose={() => setSaving(false)}
          onSaved={(view) => {
            setSaving(false)
            views.reload()
            onApply(view)
          }}
        />
      )}
    </>
  )
}

interface SaveViewDialogProps {
  typeSlug: string
  query: SavedViewQuery
  summary: SavedViewSummary | null
  homeWorkspace: string | null
  onClose: () => void
  onSaved: (view: SavedView) => void
}

function SaveViewDialog({
  typeSlug,
  query,
  summary,
  homeWorkspace,
  onClose,
  onSaved,
}: SaveViewDialogProps) {
  const { user } = useAuth()
  // 함께 쓸 부서 — **내가 관리자인 부서 중에서.** 대표 소속만 보던 때는 대표 소속에서 멤버뿐인
  // B 의 관리자에게 「함께 쓰기」 가 아예 안 섰다(2026-10-08). 홈 게시와 같은 규칙이다.
  const [myWorkspace, setMyWorkspace] = useState(() =>
    defaultOwnerWorkspace(user, homeWorkspace),
  )
  const canShare = isAnyManager(user) && myWorkspace !== null
  const [name, setName] = useState('')
  const [share, setShare] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  async function save() {
    setBusy(true)
    setError(null)
    try {
      const view = await viewApi.create(typeSlug, {
        name: name.trim(),
        query,
        workspace_slug: share ? myWorkspace : null,
        summary,
      })
      onSaved(view)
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
          <DialogTitle>뷰로 저장</DialogTitle>
          <DialogDescription>
            지금 걸린 조건 {query.conditions.length}개{query.q ? `와 검색어 「${query.q}」` : ''}를
            이름 붙여 둡니다. 열·정렬은 타입 정의를 따릅니다.
            {summary?.group_by &&
              ' 통계 기준도 함께 담깁니다 — 불러오면 그림까지 그대로 표시됩니다.'}
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim()) void save()
          }}
        >
          <Input
            autoFocus
            value={name}
            placeholder="뷰 이름 — 「영남 공급사, 점수 80 미만」 처럼"
            onChange={(event) => setName(event.target.value)}
          />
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
                    부서 사람 모두의 목록에 표시됩니다. 수정하고 삭제하는 것은 부서 관리자만.
                  </span>
                </span>
              </label>
              {share && (
                <OwnerWorkspacePicker
                  className="w-full"
                  value={myWorkspace}
                  onChange={setMyWorkspace}
                />
              )}
            </div>
          ) : (
            <p className="text-muted-foreground text-xs">
              내 것으로 저장됩니다. 부서와 함께 사용하는 뷰는 부서 관리자가 만듭니다.
            </p>
          )}
          {error && <ErrorNotice error={error} />}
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
