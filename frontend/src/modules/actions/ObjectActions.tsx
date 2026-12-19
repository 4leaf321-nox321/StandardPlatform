/**
 * 객체 상세의 「행동」(ADR 0121 2단계) — 이 객체에서 할 수 있는 정해진 변경 묶음과 실행 기록.
 *
 * 행동마다 단추 하나 — 못 하면 비활성화하고 까닭을 보인다. 실행 창은 입력을 받고 「미리 보기」 로
 * 무엇이 바뀌는지(전 → 후 · 관계 · 알림 받을 사람 수 · 경고)를 먼저 보인 뒤에만 「실행」 이
 * 활성화된다 — 입력을 바꾸면 다시 미리 보기로 돌아간다. 행동이 없으면 띄우지 않는다.
 */

import { Zap } from 'lucide-react'
import { useMemo, useState } from 'react'

import { actionApi, inputDefs, shownValue } from '@/modules/actions/api'
import type { ActionResult, AvailableAction } from '@/modules/actions/api'
import { FlowWarningsNotice } from '@/modules/flows/ObjectFlows'
import { PropertyFields } from '@/modules/objects/PropertyFields'
import type { PropertyValues } from '@/modules/objects/PropertyFields'
import { RuleWarningsNotice } from '@/modules/rules/RuleWarningsNotice'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

interface ObjectActionsProps {
  objectId: string
  /** 객체가 바뀌면(저장 · 실행) 다시 묻는다 — 「실행할 수 있을 때」 가 지금 값으로 선다. */
  version?: string
  /** 실행한 뒤 — 상세를 다시 읽는다. */
  onDone: () => void
}

export function ObjectActions({ objectId, version, onDone }: ObjectActionsProps) {
  const found = useResource(() => actionApi.ofObject(objectId), [objectId, version])
  const runs = useResource(() => actionApi.objectRuns(objectId), [objectId, version])
  const [open, setOpen] = useState<AvailableAction | null>(null)
  const [done, setDone] = useState<ActionResult | null>(null)
  const rows = found.data ?? []
  if (rows.length === 0) return null
  const blocked = rows.filter((one) => !one.can_run && one.why)
  const records = runs.data ?? []

  return (
    <section className="space-y-3 rounded-md border p-4">
      <h2 className="flex items-center gap-2 text-sm font-medium">
        <Zap className="text-muted-foreground size-4" />
        행동
      </h2>
      <div className="flex flex-wrap gap-2">
        {rows.map((one) => (
          <Button
            key={one.key}
            type="button"
            size="sm"
            variant="outline"
            disabled={!one.can_run}
            title={one.can_run ? one.description || one.effects_text.join(' · ') : one.why}
            onClick={() => {
              setDone(null)
              setOpen(one)
            }}
          >
            {one.label}
          </Button>
        ))}
      </div>
      {blocked.length > 0 && (
        <ul className="text-muted-foreground space-y-0.5 text-xs">
          {blocked.map((one) => (
            <li key={one.key}>
              {one.label} — {one.why}
            </li>
          ))}
        </ul>
      )}
      {done && <ActionDone result={done} />}
      {records.length > 0 && (
        <details className="text-xs">
          <summary className="text-muted-foreground cursor-pointer">
            실행 기록 {records.length.toLocaleString()}건
          </summary>
          <ul className="text-muted-foreground mt-1 space-y-0.5">
            {records.slice(0, 10).map((one) => (
              <li key={one.id}>
                <span className="text-foreground">{one.action_label}</span> · {one.actor}
                {one.via === 'token' ? ' · 토큰' : ''} · {shownDateTime(one.at)}
                {(one.result.changes ?? []).length > 0 && (
                  <span className="block pl-3">
                    {(one.result.changes ?? [])
                      .map((change) => `${change.field}: ${shownValue(change.after)}`)
                      .join(' · ')}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {open && (
        <ActionRunDialog
          objectId={objectId}
          action={open}
          onClose={() => setOpen(null)}
          onDone={(result) => {
            setOpen(null)
            setDone(result)
            onDone()
          }}
        />
      )}
    </section>
  )
}

/** 실행한 뒤 — 무엇이 바뀌었나와, 저장 뒤의 경고(상태 흐름 밖 · 데이터 규칙). */
function ActionDone({ result }: { result: ActionResult }) {
  return (
    <div className="space-y-2">
      <Alert>
        <Zap className="size-4" />
        <AlertTitle>{result.message}</AlertTitle>
        <AlertDescription>
          <ResultLines result={result} />
        </AlertDescription>
      </Alert>
      <FlowWarningsNotice warnings={result.flow_warnings} />
      <RuleWarningsNotice warnings={result.rule_warnings} note={result.rule_warnings_note} />
    </div>
  )
}

/** 바뀌는(바뀐) 것 — 칸마다 전 → 후, 추가 · 해제한 관계, 알림 받는 사람 수. */
function ResultLines({ result }: { result: ActionResult }) {
  return (
    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-sm">
      {result.changes.map((one) => (
        <li key={`set-${one.field}`}>
          {one.label}: {shownValue(one.before)} → {shownValue(one.after)}
        </li>
      ))}
      {/* 못 보는 상대는 id 가 비어 여럿일 수 있다 — 열쇠는 차례로 가른다. */}
      {result.linked.map((one, index) => (
        <li key={`link-${one.relation}-${one.other_id ?? index}`}>
          관계 추가: {one.label} — {one.other_label}
        </li>
      ))}
      {result.unlinked.map((one, index) => (
        <li key={`unlink-${one.relation}-${one.other_id ?? index}`}>
          관계 해제: {one.label} — {one.other_label}
        </li>
      ))}
      {result.notified > 0 && <li>알림: {result.notified.toLocaleString()}명</li>}
      {result.notes.map((one) => (
        <li key={one}>{one}</li>
      ))}
    </ul>
  )
}

/** 빈 입력은 보내지 않는다 — 서버가 필수를 본다. */
function sent(values: PropertyValues): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(values).filter(([, value]) => value !== '' && value !== undefined),
  )
}

export function ActionRunDialog({
  objectId,
  action,
  onClose,
  onDone,
}: {
  objectId: string
  action: AvailableAction
  onClose: () => void
  onDone: (result: ActionResult) => void
}) {
  const defs = useMemo(() => inputDefs(action.inputs), [action.inputs])
  const [values, setValues] = useState<PropertyValues>({})
  const [preview, setPreview] = useState<ActionResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      if (!preview) {
        setPreview(await actionApi.preview(objectId, action.key, sent(values)))
        return
      }
      onDone(await actionApi.run(objectId, action.key, sent(values)))
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <form className="space-y-4" onSubmit={submit}>
          <DialogHeader>
            <DialogTitle>{action.label}</DialogTitle>
            <DialogDescription>
              {action.description || '정해 둔 변경을 한 번에 실행합니다.'} 미리 보기로 무엇이
              바뀌는지 본 뒤에 실행합니다.
            </DialogDescription>
          </DialogHeader>

          <div className="text-sm">
            <p className="text-muted-foreground text-xs">이 행동이 하는 일</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {action.effects_text.map((one) => (
                <li key={one}>{one}</li>
              ))}
            </ul>
          </div>

          {defs.length > 0 && (
            <PropertyFields
              defs={defs}
              values={values}
              disabled={busy}
              onChange={(next) => {
                setValues(next)
                setPreview(null)
              }}
            />
          )}

          {preview && (
            <div className="bg-muted/40 space-y-2 rounded-md border p-3 text-sm">
              <p className="font-medium">미리 보기 — 아직 아무것도 바뀌지 않았습니다</p>
              {preview.changes.length + preview.linked.length + preview.unlinked.length === 0 &&
              preview.notified === 0 ? (
                <p className="text-muted-foreground">바뀌는 값이 없습니다.</p>
              ) : (
                <ResultLines result={preview} />
              )}
              {preview.flow_warnings.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-amber-700 dark:text-amber-400">
                  {preview.flow_warnings.map((one) => (
                    <li key={one.property}>상태 흐름 밖 — {one.message}</li>
                  ))}
                </ul>
              )}
              {preview.rule_warnings.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-amber-700 dark:text-amber-400">
                  {preview.rule_warnings.map((one) => (
                    <li key={one.rule_id}>
                      실행하면 데이터 규칙 「{one.name}」 에 맞지 않게 됩니다({one.summary})
                    </li>
                  ))}
                </ul>
              )}
              {preview.rule_warnings_note && (
                <p className="text-muted-foreground text-xs">{preview.rule_warnings_note}</p>
              )}
            </div>
          )}
          {error && <ErrorNotice error={error} />}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
            <Button type="submit" disabled={busy}>
              {preview ? '실행' : '미리 보기'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
