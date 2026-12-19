/**
 * 상태 흐름 정하기 · 수정(ADR 0121) — 선택 속성 하나의 「어느 값에서 어느 값으로」 를 표로 고른다.
 *
 * 줄은 지금 값, 열은 바꿀 값이다. 칸 하나가 걸음이다(「개발 → 시험」). 처음 값은 만들 때 · 빈 값에서
 * 처음 정할 때 쓸 수 있는 값이다(비우면 아무 값).
 *
 * **새 흐름은 미리 본 뒤에만 저장한다** — 지난 90일의 수정에 이 흐름을 대어 흐름 밖이 몇 건이었고
 * 막기였다면 몇 건이 거절됐을지를 먼저 보인다. 있는 흐름을 막기로 바꿀 때는 경고만으로 둔 뒤의
 * 흐름 밖 변경(길 · 토큰마다)을 먼저 보인다 — 그 토큰이 사내 스크립트 · AI 면 막기 뒤에 거절된다.
 *
 * 타입에 행동(2단계)이 있으면 걸음마다 「그 행동으로만」 을 정한다 — 그 걸음은 행동을 실행할 때만
 * 흐름 안이다(손으로 수정하면 흐름 밖).
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'

import { actionApi } from '@/modules/actions/api'
import type { ObjectAction } from '@/modules/actions/api'
import { MODE_LABELS, flowApi } from '@/modules/flows/api'
import type { FlowDeletePlan, FlowImpact, FlowMode, FlowStep, StateFlow } from '@/modules/flows/api'
import type { PropertyDef } from '@/modules/ontology/api'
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
import { Label } from '@/shared/components/ui/label'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

interface FlowEditDialogProps {
  typeSlug: string
  typeLabel: string
  /** 흐름을 둘 수 있는 속성 — 값 하나를 고르는 선택 속성 중 아직 흐름이 없는 것(새 흐름일 때). */
  candidates: PropertyDef[]
  /** 있는 흐름을 수정할 때. */
  flow?: StateFlow
  onClose: () => void
  onSaved: () => void
}

const stepKey = (from: string, to: string) => `${from}\u0000${to}`

/**
 * 삭제 확인의 말 — 함께 삭제되는 기록의 수를 세었으면 그 수를 넣는다(ADR 0121 §3 「삭제 확인에 그
 * 수」). 수를 모르면(세는 중 · 못 셈) 무엇이 삭제되는지만 말한다.
 */
export function deleteMessage(plan: FlowDeletePlan | null): string {
  if (!plan) {
    return '이 흐름과 그 변경 기록(흐름 밖 변경 · 머문 날의 근거)을 삭제합니다. 객체의 값은 그대로입니다.'
  }
  if (plan.changes === 0) {
    return '이 흐름을 삭제합니다. 쌓인 변경 기록은 없습니다. 객체의 값은 그대로입니다.'
  }
  return `이 흐름과 그 변경 기록 ${plan.changes.toLocaleString()}건(흐름 밖 변경 ${plan.off.toLocaleString()}건 · 머문 날의 근거)을 삭제합니다. 객체의 값은 그대로입니다.`
}

/** 흐름 밖 변경의 길별 수 · 토큰 · 예 — 미리 보기와 「막기로 바꾸기 전」 이 같이 쓴다. */
export function ImpactSummary({
  impact,
  typeSlug,
  since,
}: {
  impact: FlowImpact
  typeSlug: string
  since?: string | null
}) {
  return (
    <div className="bg-muted/40 space-y-2 rounded-md border p-3 text-sm">
      <p className="font-medium">
        {since
          ? `${shownDateTime(since)} 부터 변경 ${impact.total.toLocaleString()}건 중 흐름 밖 ${impact.off.toLocaleString()}건`
          : `지난 ${impact.days}일의 수정 ${impact.total.toLocaleString()}건 중 흐름 밖 ${impact.off.toLocaleString()}건`}
        {impact.off > 0 && (
          <span className="text-muted-foreground font-normal">
            {' '}
            — 막기였다면 거절됐을 것 {impact.blocked.toLocaleString()}건
          </span>
        )}
      </p>
      {impact.paths.length > 0 && (
        <ul className="text-muted-foreground flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
          {impact.paths.map((one) => (
            <li key={`${one.path}-${one.by_token}`}>
              {one.label} {one.count.toLocaleString()}건{one.blocked ? '' : '(적기만)'}
            </li>
          ))}
        </ul>
      )}
      {impact.tokens.length > 0 && (
        <p className="text-amber-700 dark:text-amber-400">
          토큰(AI · 스크립트)으로 흐름 밖 수정:{' '}
          {impact.tokens.map((one) => `${one.actor} ${one.count}건`).join(' · ')} — 막기로 바꾸면 이
          수정은 거절됩니다.
        </p>
      )}
      {impact.samples.length > 0 && (
        <ul className="text-muted-foreground list-inside list-disc text-xs">
          {impact.samples.slice(0, 5).map((one) => (
            <li key={`${one.object_id}-${one.at}`}>
              <Link to={`/o/${typeSlug}/${one.object_id}`} className="hover:underline">
                {one.label}
              </Link>{' '}
              {one.before ?? '(비어 있음)'} → {one.after ?? '(비어 있음)'} · {one.kind_label} ·{' '}
              {one.path_label}
              {one.by_token ? ' · 토큰' : ''} · {one.actor}
            </li>
          ))}
        </ul>
      )}
      {impact.note && <p className="text-amber-700 dark:text-amber-400">{impact.note}</p>}
    </div>
  )
}

export function FlowEditDialog({
  typeSlug,
  typeLabel,
  candidates,
  flow,
  onClose,
  onSaved,
}: FlowEditDialogProps) {
  const [propertyKey, setPropertyKey] = useState(flow?.property_key ?? candidates[0]?.key ?? '')
  const property = candidates.find((one) => one.key === propertyKey)
  const options = flow?.options ?? property?.enum_options ?? []
  /** 걸음의 행동(2단계) — 칸의 선택을 해제했다 다시 선택해도 그 걸음의 행동은 그대로 둔다. */
  const [actions, setActions] = useState<Map<string, string>>(
    () =>
      new Map(
        (flow?.steps ?? [])
          .filter((one) => one.action)
          .map((one) => [stepKey(one.from, one.to), one.action ?? '']),
      ),
  )
  // 시스템 관리자만 행동을 본다 — 못 읽으면 걸음마다 행동을 정하는 칸이 서지 않을 뿐이다.
  const choices = useResource(
    () => actionApi.list(typeSlug).catch((): ObjectAction[] => []),
    [typeSlug],
  )
  const [steps, setSteps] = useState<Set<string>>(
    () => new Set((flow?.steps ?? []).map((one) => stepKey(one.from, one.to))),
  )
  const [initial, setInitial] = useState<Set<string>>(() => new Set(flow?.initial ?? []))
  const [mode, setMode] = useState<FlowMode>(flow?.mode ?? 'warn')
  const [preview, setPreview] = useState<FlowImpact | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [deleting, setDeleting] = useState(false)
  // 삭제를 묻는 동안 — 함께 삭제되는 기록의 수를 센다. 세는 동안은 삭제하지 않는다(수를 보기 전에
  // 누르지 않게). 못 세면 무엇이 삭제되는지만 말하고 삭제는 막지 않는다.
  const doomed = useResource(
    () => (deleting && flow?.id ? flowApi.deletePlan(flow.id) : Promise.resolve(null)),
    [deleting, flow?.id],
  )
  // 막기로 바꾸려는 있는 흐름 — 경고만으로 둔 뒤의 흐름 밖 변경을 먼저 본다.
  const toBlock = Boolean(flow?.id) && flow?.mode === 'warn' && mode === 'block'
  const since = useResource(
    () => (toBlock && flow?.id ? flowApi.impact(flow.id) : Promise.resolve(null)),
    [toBlock, flow?.id],
  )

  function changed<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value)
      setPreview(null)
    }
  }

  function toggle(from: string, to: string) {
    changed(setSteps)(
      (() => {
        const next = new Set(steps)
        const key = stepKey(from, to)
        if (next.has(key)) next.delete(key)
        else next.add(key)
        return next
      })(),
    )
  }

  function chooseAction(key: string, action: string) {
    const next = new Map(actions)
    if (action) next.set(key, action)
    else next.delete(key)
    changed(setActions)(next)
  }

  function toggleInitial(value: string) {
    const next = new Set(initial)
    if (next.has(value)) next.delete(value)
    else next.add(value)
    changed(setInitial)(next)
  }

  function body(): { steps: FlowStep[]; initial: string[]; mode: FlowMode } {
    const chosen: FlowStep[] = []
    for (const from of options) {
      for (const to of options) {
        const key = stepKey(from, to)
        if (from !== to && steps.has(key)) {
          const action = actions.get(key)
          chosen.push(action ? { from, to, action } : { from, to })
        }
      }
    }
    return { steps: chosen, initial: options.filter((one) => initial.has(one)), mode }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      if (flow?.id) {
        await flowApi.update(flow.id, body())
        onSaved()
        return
      }
      const input = { type_slug: typeSlug, property_key: propertyKey, ...body() }
      if (!preview) {
        setPreview((await flowApi.preview(input)).impact)
        return
      }
      await flowApi.create(input)
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!flow?.id) return
    setError(null)
    setBusy(true)
    try {
      await flowApi.remove(flow.id)
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      setBusy(false)
    }
  }

  const label = flow?.property_label ?? property?.label ?? ''
  const actionRows = choices.data ?? []
  const actionNames = new Map(actionRows.map((one) => [one.key, one.label]))
  const chosenSteps = options.flatMap((from) =>
    options.filter((to) => from !== to && steps.has(stepKey(from, to))).map((to) => ({ from, to })),
  )
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <form className="space-y-4" onSubmit={submit}>
          <DialogHeader>
            <DialogTitle>
              {flow ? `상태 흐름 수정 — ${typeLabel} · ${label}` : `상태 흐름 추가 — ${typeLabel}`}
            </DialogTitle>
            <DialogDescription>
              줄은 지금 값, 열은 바꿀 값입니다. 선택한 칸만 걸음이 되고, 그 밖의 변경은 「흐름 밖
              변경」 으로 기록됩니다.
            </DialogDescription>
          </DialogHeader>

          {!flow && (
            <div className="space-y-1.5">
              <Label htmlFor="flow-property">속성</Label>
              <select
                id="flow-property"
                className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
                value={propertyKey}
                onChange={(event) => {
                  changed(setPropertyKey)(event.target.value)
                  setSteps(new Set())
                  setInitial(new Set())
                }}
              >
                {candidates.map((one) => (
                  <option key={one.key} value={one.key}>
                    {one.label} ({one.key})
                  </option>
                ))}
              </select>
            </div>
          )}

          {options.length < 2 ? (
            <p className="text-muted-foreground text-sm">
              선택할 값이 둘 이상인 선택 속성에만 상태 흐름을 둡니다.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="text-sm">
                <caption className="text-muted-foreground mb-1 text-left text-xs">
                  지금 값(줄) → 바꿀 값(열)
                </caption>
                <thead>
                  <tr>
                    <th scope="col" className="px-2 py-1" />
                    {options.map((to) => (
                      <th key={to} scope="col" className="px-2 py-1 font-medium">
                        {to}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {options.map((from) => (
                    <tr key={from} className="border-t">
                      <th scope="row" className="px-2 py-1 text-left font-medium">
                        {from}
                      </th>
                      {options.map((to) => (
                        <td key={to} className="px-2 py-1 text-center">
                          {from === to ? (
                            <span className="text-muted-foreground">—</span>
                          ) : (
                            <input
                              type="checkbox"
                              className="size-4"
                              aria-label={`${from} → ${to}`}
                              checked={steps.has(stepKey(from, to))}
                              onChange={() => toggle(from, to)}
                            />
                          )}
                          {actions.get(stepKey(from, to)) && steps.has(stepKey(from, to)) && (
                            <span className="text-muted-foreground block text-[10px]">
                              행동으로만
                            </span>
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {options.length >= 2 &&
            (actionRows.length > 0 || actions.size > 0) &&
            chosenSteps.length > 0 && (
              <fieldset className="space-y-1 text-sm">
                <legend className="font-medium">걸음마다 행동</legend>
                <ul className="grid gap-1 sm:grid-cols-2">
                  {chosenSteps.map(({ from, to }) => {
                    const key = stepKey(from, to)
                    const current = actions.get(key) ?? ''
                    return (
                      <li key={key} className="flex items-center gap-2">
                        <span className="w-32 shrink-0 truncate">
                          {from} → {to}
                        </span>
                        <select
                          aria-label={`${from} → ${to} 행동`}
                          className="border-input bg-background h-8 min-w-0 flex-1 rounded-md border px-2 text-sm"
                          value={current}
                          onChange={(event) => chooseAction(key, event.target.value)}
                        >
                          <option value="">어느 길로나</option>
                          {current && !actionNames.has(current) && (
                            <option value={current}>행동 「{current}」 로만</option>
                          )}
                          {actionRows.map((one) => (
                            <option key={one.key} value={one.key}>
                              행동 「{one.label}」 로만{one.is_active ? '' : '(비활성)'}
                            </option>
                          ))}
                        </select>
                      </li>
                    )
                  })}
                </ul>
                <p className="text-muted-foreground text-xs">
                  행동으로만 가는 걸음은 그 행동을 실행할 때만 흐름 안입니다 — 손으로 수정하면 흐름
                  밖으로 기록되고, 막기면 거절됩니다.
                </p>
              </fieldset>
            )}

          {options.length >= 2 && (
            <fieldset className="space-y-1 text-sm">
              <legend className="font-medium">처음 값</legend>
              <div className="flex flex-wrap gap-3">
                {options.map((one) => (
                  <label key={one} className="flex cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={initial.has(one)}
                      onChange={() => toggleInitial(one)}
                    />
                    {one}
                  </label>
                ))}
              </div>
              <p className="text-muted-foreground text-xs">
                만들 때 · 빈 값에서 처음 정할 때 쓸 수 있는 값입니다. 선택하지 않으면 아무 값이나
                됩니다.
              </p>
            </fieldset>
          )}

          <fieldset className="space-y-1 text-sm">
            <legend className="font-medium">방식</legend>
            <div className="flex flex-wrap gap-4">
              {(['warn', 'block'] as const).map((one) => (
                <label key={one} className="flex cursor-pointer items-center gap-1.5">
                  <input
                    type="radio"
                    name="flow-mode"
                    checked={mode === one}
                    onChange={() => changed(setMode)(one)}
                  />
                  {MODE_LABELS[one]}
                </label>
              ))}
            </div>
            <p className="text-muted-foreground text-xs">
              경고만은 흐름 밖 변경도 받고 기록합니다. 막기는 사람 · AI 의 수정을 거절합니다(그
              객체의 관리자는 화면의 수정에서 사유를 적고 저장합니다 — 만들기 · 일괄 수정은 사유로
              넘지 않습니다). 복원 · 병합 · 파일 가져오기 · 묶음 · 데이터 소스 · 이관은 막지 않고
              기록만 합니다. 새 흐름은 경고만으로 두고, 기록을 본 뒤 막기로 바꾸기를 권합니다.
            </p>
          </fieldset>

          {toBlock && since.data && (
            <ImpactSummary impact={since.data} typeSlug={typeSlug} since={flow?.mode_since} />
          )}
          {preview && <ImpactSummary impact={preview} typeSlug={typeSlug} />}
          {error && <ErrorNotice error={error} />}

          {deleting && (
            <div className="border-destructive/40 space-y-2 rounded-md border p-3 text-sm">
              <p>{deleteMessage(doomed.stale ? null : doomed.data)}</p>
              {doomed.error && <ErrorNotice error={doomed.error} />}
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setDeleting(false)}
                  disabled={busy}
                >
                  취소
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={remove}
                  disabled={busy || doomed.loading}
                >
                  삭제
                </Button>
              </div>
            </div>
          )}

          <DialogFooter className="gap-2 sm:justify-between">
            <div>
              {flow?.id && !deleting && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setDeleting(true)}
                  disabled={busy}
                >
                  삭제…
                </Button>
              )}
            </div>
            <div className="flex gap-2">
              <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
                취소
              </Button>
              <Button type="submit" disabled={busy || options.length < 2 || !propertyKey}>
                {flow || preview ? '저장' : '미리 보기'}
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
