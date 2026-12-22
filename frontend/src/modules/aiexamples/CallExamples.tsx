/**
 * 관리 › 서버 › AI 활용의 「AI 호출 예시」(ADR 0111) — 사람이 맞다고 한 「질문 → 호출」 목록.
 *
 * 저장은 AI 가 대화에서 사람의 확인 뒤에 한다(MCP `call_example_save`). 여기서는 무엇이 쌓였는지
 * 보고, 「이 질문이면」 에 질문을 넣어 AI 가 받을 예시와 점수를 그대로 보고, 틀리거나 낡은 것을
 * 삭제한다. 낡음(가리키는 타입이 지금 없음)은 AI 가 본뜨지 않는다.
 */

import { useState } from 'react'

import { callExamplesApi } from '@/modules/aiexamples/api'
import type { CallExample } from '@/modules/aiexamples/api'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

function argsText(args: Record<string, unknown>): string {
  const text = JSON.stringify(args)
  return text.length > 240 ? `${text.slice(0, 240)}…` : text
}

function ExampleRow({
  example,
  onRemove,
}: {
  example: CallExample
  onRemove: (example: CallExample) => void
}) {
  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="min-w-0 font-medium">{example.question}</p>
        <div className="flex shrink-0 items-center gap-2">
          {example.score !== null && (
            <Badge variant="secondary">
              {example.by === '뜻' ? '뜻' : '글자'} {example.score.toFixed(2)}
            </Badge>
          )}
          <Button size="sm" variant="outline" onClick={() => onRemove(example)}>
            삭제
          </Button>
        </div>
      </div>
      <ol className="space-y-1 text-sm">
        {example.calls.map((call, index) => (
          <li key={index} className="min-w-0 font-mono text-xs break-all">
            <span className="text-muted-foreground">{index + 1}.</span> {call.tool}
            <span className="text-muted-foreground">{argsText(call.args)}</span>
          </li>
        ))}
      </ol>
      {example.note && <p className="text-sm">요령: {example.note}</p>}
      {example.stale.length > 0 && (
        <p className="text-destructive text-sm">
          낡음 — {example.stale.join(' · ')}. AI 는 이 예시를 본뜨지 않습니다 — 삭제하거나 새로
          저장하세요.
        </p>
      )}
      <p className="text-muted-foreground text-xs">
        {example.saved_by_label ?? '(삭제된 계정)'} · {shownDateTime(example.saved_at)}
        {!example.meaning && ' · 뜻으로 찾기 전(글자가 겹치는 질문만 찾습니다)'}
      </p>
    </li>
  )
}

export function CallExamples() {
  const [asked, setAsked] = useState('')
  const [draft, setDraft] = useState('')
  const list = useResource(() => callExamplesApi.list(asked), [asked])
  const [removing, setRemoving] = useState<CallExample | null>(null)
  const [busy, setBusy] = useState(false)
  const [refreshed, setRefreshed] = useState<string | null>(null)
  const [failed, setFailed] = useState<Error | null>(null)

  const data = list.data
  const missing = data?.items.some((one) => !one.meaning) ?? false

  async function refresh() {
    setBusy(true)
    setFailed(null)
    try {
      const done = await callExamplesApi.refresh()
      setRefreshed(
        done.problem
          ? `다시 계산하지 못했습니다 — ${done.problem}`
          : `예시 ${done.done}개의 뜻을 다시 계산했습니다.`,
      )
      list.reload()
    } catch (caught) {
      setFailed(caught as Error)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-base font-semibold">AI 호출 예시</h2>
        <p className="text-muted-foreground text-sm">
          사람이 맞다고 확인한 「질문 → 호출」 입니다. 비슷한 질문이 오면 MCP 가 이 호출을 예시로 AI
          에게 돌려줍니다 — AI 는 도구 · 주소 · 조건의 짜임을 본뜨고 값만 바꿉니다. 저장은 AI 와
          대화하다 답이 맞으면 「이 질문을 예시로 저장해」 라고 말하면 AI 가 합니다(시스템
          관리자만). 예시는 이 설치의 모든 AI 가 받으니 틀린 것은 바로 삭제하세요.
        </p>
      </div>

      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          setAsked(draft.trim())
        }}
      >
        <label htmlFor="call-example-ask" className="text-sm">
          이 질문이면
        </label>
        <Input
          id="call-example-ask"
          className="max-w-md min-w-0 flex-1"
          value={draft}
          maxLength={300}
          placeholder="예: 작년 국가별 접수 수"
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button type="submit" size="sm">
          찾기
        </Button>
        {asked && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => {
              setDraft('')
              setAsked('')
            }}
          >
            전체 보기
          </Button>
        )}
      </form>

      <ErrorNotice error={failed ?? list.error} />
      {refreshed && <p className="text-sm">{refreshed}</p>}

      {data && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span className="text-muted-foreground">
              {asked
                ? `AI 가 받을 예시 ${data.total}개(${data.how === '뜻' ? '뜻으로' : '글자로'} 찾음)`
                : `저장된 예시 ${data.saved}개 / ${data.limit}개까지`}
            </span>
            {!asked && missing && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => void refresh()}>
                뜻 다시 계산
              </Button>
            )}
          </div>
          {data.problem && asked && <p className="text-muted-foreground text-sm">{data.problem}</p>}
          {data.items.length === 0 ? (
            <p className="text-muted-foreground text-sm">
              {asked
                ? '비슷한 예시가 없습니다 — AI 는 평소대로 풉니다.'
                : '아직 저장된 예시가 없습니다.'}
            </p>
          ) : (
            <ul className="divide-y rounded-md border">
              {data.items.map((one) => (
                <ExampleRow key={one.id} example={one} onRemove={setRemoving} />
              ))}
            </ul>
          )}
        </div>
      )}

      <ConfirmDialog
        open={removing !== null}
        title="호출 예시를 삭제합니다"
        description={
          <>
            「{removing?.question}」 — 이 예시는 더 이상 AI 에게 가지 않습니다. 감사 기록에
            남습니다.
          </>
        }
        confirmLabel="삭제"
        destructive
        onConfirm={async () => {
          if (removing) await callExamplesApi.remove(removing.id)
          setRemoving(null)
          list.reload()
        }}
        onClose={() => setRemoving(null)}
      />
    </section>
  )
}
