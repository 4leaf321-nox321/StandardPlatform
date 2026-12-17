/**
 * 「데이터 규칙으로 저장」(ADR 0120) — 목록에 건 조건을 「이것에 맞는 객체가 있으면 안 된다」 로
 * 저장한다. 저장하면 밤마다 세고, 새로 선 위반을 알림 받는 사람에게 알린다.
 *
 * **미리 보기를 본 뒤에만 저장한다** — 지금 몇 건이 맞는지 · 예 · 주의(범위의 절반이 넘게 맞으면
 * 조건이 거꾸로일 수 있다)를 먼저 보인다. 이름 · 조건 · 범위를 바꾸면 미리 보기를 다시 한다.
 * 전사 규칙은 시스템 관리자, 부서 규칙은 그 부서 관리자가 만든다.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { Condition } from '@/modules/objects/api'
import { ruleApi } from '@/modules/rules/api'
import type { DataRule, DataRuleInput, DataRulePreview, RuleSeverity } from '@/modules/rules/api'
import { OwnerWorkspacePicker } from '@/modules/workspaces/OwnerWorkspacePicker'
import { useAuth } from '@/shared/auth/AuthContext'
import { defaultOwnerWorkspace, isSystemAdmin } from '@/shared/auth/roles'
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
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'

interface SaveRuleDialogProps {
  typeSlug: string
  /** 목록에 걸린 조건 — 상태 거르기는 조건 한 줄로 바꿔 넘긴다. */
  conditions: Condition[]
  /** 검색어가 걸려 있었나 — 규칙에는 담기지 않는다고 알린다. */
  droppedQuery: string
  homeWorkspace?: string | null
  onClose: () => void
  onSaved: (rule: DataRule) => void
}

export function SaveRuleDialog({
  typeSlug,
  conditions,
  droppedQuery,
  homeWorkspace = null,
  onClose,
  onSaved,
}: SaveRuleDialogProps) {
  const { user } = useAuth()
  const admin = isSystemAdmin(user)
  const [name, setName] = useState('')
  const [basis, setBasis] = useState('')
  const [severity, setSeverity] = useState<RuleSeverity>('warning')
  // 부서 관리자는 자기 부서 규칙만 — 시스템 관리자는 전사가 기본이다.
  const [company, setCompany] = useState(admin)
  const [workspace, setWorkspace] = useState(() => defaultOwnerWorkspace(user, homeWorkspace))
  const [preview, setPreview] = useState<DataRulePreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const body: DataRuleInput = {
    type_slug: typeSlug,
    name: name.trim(),
    conditions,
    basis: basis.trim(),
    severity,
    workspace_slug: company ? null : workspace,
  }
  const ready = body.name !== '' && (company || workspace !== null)

  /** 무엇이든 바꾸면 미리 본 것이 아니다 — 다시 미리 본다. */
  function changed<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value)
      setPreview(null)
    }
  }

  async function run(step: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await step()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>데이터 규칙으로 저장</DialogTitle>
          <DialogDescription>
            목록의 조건 {conditions.length}개에 <strong>맞는 객체가 있으면 위반</strong>입니다.
            저장하면 밤마다 확인하고, 새로 생긴 위반을 알림으로 보냅니다 — 첫 확인은 기준선이라 이미
            있던 위반은 알리지 않습니다.
            {droppedQuery && ` 검색어 「${droppedQuery}」 는 규칙에 담기지 않습니다.`}
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!ready || busy) return
            if (preview) {
              void run(async () => {
                const done = await ruleApi.create(body)
                if (done.rule) onSaved(done.rule)
              })
            } else {
              void run(async () => setPreview(await ruleApi.preview(body)))
            }
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="rule-name">이름</Label>
            <Input
              id="rule-name"
              autoFocus
              value={name}
              placeholder="「양산 단계인데 규격서가 없는 부품」 처럼"
              onChange={(event) => changed(setName)(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="rule-basis">근거</Label>
            <Textarea
              id="rule-basis"
              rows={2}
              value={basis}
              placeholder="규정 · 문서의 몇 장 — 위반을 본 사람이 왜 안 되는지 압니다"
              onChange={(event) => changed(setBasis)(event.target.value)}
            />
          </div>
          <fieldset className="flex flex-wrap gap-4 text-sm">
            <legend className="sr-only">심각도</legend>
            {(['warning', 'info'] as const).map((one) => (
              <label key={one} className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="radio"
                  name="rule-severity"
                  checked={severity === one}
                  onChange={() => changed(setSeverity)(one)}
                />
                {one === 'warning' ? '경고' : '주의'}
              </label>
            ))}
          </fieldset>
          <div className="space-y-2 text-sm">
            {admin && (
              <label className="flex cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  className="size-4"
                  checked={company}
                  onChange={(event) => changed(setCompany)(event.target.checked)}
                />
                <span>
                  <span className="font-medium">전사 규칙</span>
                  <span className="text-muted-foreground block text-xs">
                    모든 객체를 확인합니다. 해제하면 선택한 부서가 소유한 객체만 확인합니다.
                  </span>
                </span>
              </label>
            )}
            {!company && (
              <OwnerWorkspacePicker
                className="w-full"
                value={workspace}
                onChange={changed(setWorkspace)}
              />
            )}
          </div>

          {preview && (
            <div className="bg-muted/40 space-y-2 rounded-md border p-3 text-sm">
              <p>
                <span className="text-muted-foreground">범위</span> {preview.scope}
                <br />
                <span className="text-muted-foreground">조건</span> {preview.summary}
              </p>
              {/* 다 세지 못했으면(큰 타입 — 읽기 상한) 수를 비우고 그 까닭은 notes 가 말한다. */}
              {preview.matching !== null && (
                <p className="font-medium">
                  지금 맞는 객체 {preview.matching.toLocaleString()}건
                  {preview.total_objects !== null && (
                    <span className="text-muted-foreground font-normal">
                      {' '}
                      / 범위 {preview.total_objects.toLocaleString()}건
                    </span>
                  )}
                </p>
              )}
              {preview.sample.length > 0 && (
                <ul className="text-muted-foreground list-inside list-disc text-xs">
                  {preview.sample.slice(0, 5).map((one) => (
                    <li key={one.id}>
                      <Link to={`/o/${one.type_slug}/${one.id}`} className="hover:underline">
                        {one.label}
                      </Link>
                    </li>
                  ))}
                  {preview.matching !== null && preview.matching > 5 && (
                    <li>외 {(preview.matching - 5).toLocaleString()}건</li>
                  )}
                </ul>
              )}
              {preview.notes.map((note) => (
                <p key={note} className="text-amber-700 dark:text-amber-400">
                  {note}
                </p>
              ))}
            </div>
          )}

          {error && <ErrorNotice error={error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
            <Button type="submit" disabled={busy || !ready}>
              {preview ? '저장' : '미리 보기'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
