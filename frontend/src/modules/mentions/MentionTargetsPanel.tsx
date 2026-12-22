/**
 * 문서 속 이름 찾기(ADR 0122) — **어느 축 타입의 어느 이름을 문서에서 찾을지 고르는 자리.**
 * 온톨로지 › 찾기 설정의 한 절이다(시스템 관리자, ADR 0125).
 *
 * - 축 타입만(부품 · 모델 · 공정 같은 기준 목록) — 기록은 이름이 문장이라 고를 수 없다.
 * - 찾을 이름 — 식별자 · 이름 · 별칭. 「기타 · 공통」 처럼 흔한 말이 이름인 타입은 식별자만.
 * - 저장하면 곧 모든 문서를 다시 찾고, 선택을 해제한 타입의 확인 전은 지운다(정한 것은 남는다).
 * - 찾는 동안은 3초마다 다시 읽어 진행을 보인다.
 */

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { NAME_KINDS, NAME_LABEL, mentionApi } from '@/modules/mentions/api'
import type { NameKind, ScanJob, TargetsState } from '@/modules/mentions/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

type Draft = Record<string, { enabled: boolean; names: NameKind[] }>

function draftOf(state: TargetsState): Draft {
  return Object.fromEntries(
    state.types.map((one) => [one.slug, { enabled: one.enabled, names: one.names }]),
  )
}

function JobLine({ job, running }: { job: ScanJob; running: boolean }) {
  const link = (
    <Link to={`/jobs?job=${job.id}`} className="ml-1 underline-offset-4 hover:underline">
      작업 화면에서 보기
    </Link>
  )
  if (running) {
    return (
      <p className="text-muted-foreground text-sm">
        {job.status === 'queued' ? '찾기 대기 중입니다' : '찾는 중입니다'} —{link}
      </p>
    )
  }
  if (job.status === 'failed') {
    return (
      <p className="rounded-md border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
        마지막 찾기가 실패했습니다 — {job.error ?? '사유가 기록되지 않았습니다'}. 한 시간 뒤에 다시
        실행합니다.{link}
      </p>
    )
  }
  if (job.status === 'cancelled') {
    return (
      <p className="text-muted-foreground text-sm">
        마지막 찾기가 취소되었습니다 — 한 시간 뒤에 다시 찾습니다.{link}
      </p>
    )
  }
  const result = job.result ?? {}
  return (
    <p className="text-muted-foreground text-sm tabular-nums">
      마지막 찾기 {job.finished_at ? shownDateTime(job.finished_at) : ''}
      {job.full && ' (전부)'} — 문서 {Number(result.documents ?? 0).toLocaleString()}편 · 찾은 이름{' '}
      {Number(result.found ?? 0).toLocaleString()}
      {Number(result.left ?? 0) > 0 &&
        ` · 남은 ${Number(result.left).toLocaleString()}편은 다음 차례에`}
      {link}
    </p>
  )
}

export function MentionTargetsPanel() {
  const state = useResource(() => mentionApi.targets(), [])
  const [draft, setDraft] = useState<Draft | null>(null)
  const [shown, setShown] = useState<TargetsState | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<Error | null>(null)

  const data = shown ?? state.data
  const running = Boolean(data?.running)
  const reload = state.reload
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => {
      setShown(null)
      reload()
    }, 3000)
    return () => window.clearInterval(timer)
  }, [running, reload])

  if (!data) {
    return (
      <section className="space-y-2">
        <h2 className="text-base font-semibold">문서 속 이름 찾기</h2>
        <ErrorNotice error={state.error} />
      </section>
    )
  }

  const saved = draftOf(data)
  const current = draft ?? saved
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(saved)
  const missingNames = Object.values(current).some((one) => one.enabled && one.names.length === 0)

  function change(slug: string, next: { enabled: boolean; names: NameKind[] }) {
    setDraft({ ...current, [slug]: next })
  }

  async function act(work: () => Promise<TargetsState | null>) {
    setBusy(true)
    setFailed(null)
    try {
      const next = await work()
      if (next) setShown(next)
      else {
        setShown(null)
        reload()
      }
      setDraft(null)
    } catch (caught) {
      setFailed(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  const save = () =>
    act(() =>
      mentionApi.saveTargets(
        Object.entries(current)
          .filter(([slug, one]) => JSON.stringify(one) !== JSON.stringify(saved[slug]))
          .map(([slug, one]) => ({ type_slug: slug, enabled: one.enabled, names: one.names })),
      ),
    )

  return (
    <section className="space-y-3" aria-label="문서 속 이름 찾기">
      <h2 className="text-base font-semibold">문서 속 이름 찾기</h2>
      <p className="text-muted-foreground text-sm">
        문서 본문에 <b>링크 없이 적힌 객체 이름</b>을 찾습니다 — 회의록에 「BT2041 팽창」 이라고만
        적혀 있어도 부품 「BT-2041」 을 찾아 문서 아래 「본문에서 찾은 이름」 과 검토함의 「문서 속
        이름」 에 「확인 전」 으로 표시하고, 사람이 「연결」 하면 그 부품의 「이 객체를 언급한
        문서」 에 표시합니다. 본문은 수정하지 않습니다. 붙임표 · 띄어쓰기 · 대소문자 차이와 끝의
        조사는 무시합니다. 문서를 저장하면 1분 안에, 하루 한 번은 모든 문서를 다시 찾습니다.
      </p>

      <ErrorNotice error={failed ?? state.error} />

      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-sm">
          <thead className="text-muted-foreground text-xs">
            <tr className="border-b">
              <th className="w-12 px-3 py-2 text-center font-normal">선택</th>
              <th className="px-3 py-2 text-left font-normal">타입</th>
              <th className="px-3 py-2 text-left font-normal">찾을 이름</th>
              <th className="px-3 py-2 text-right font-normal">객체</th>
              <th className="px-3 py-2 text-right font-normal">확인 전</th>
              <th className="px-3 py-2 text-right font-normal">연결</th>
              <th className="px-3 py-2 text-right font-normal">아님</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {data.types.map((one) => {
              const mine = current[one.slug] ?? { enabled: false, names: NAME_KINDS }
              return (
                <tr key={one.slug}>
                  <td className="px-3 py-2 text-center">
                    <input
                      type="checkbox"
                      className="size-4"
                      aria-label={`${one.label} 선택`}
                      checked={mine.enabled}
                      disabled={busy}
                      onChange={() => change(one.slug, { ...mine, enabled: !mine.enabled })}
                    />
                  </td>
                  <td className="px-3 py-2">{one.label}</td>
                  <td className="px-3 py-2">
                    <span className="flex flex-wrap gap-3">
                      {NAME_KINDS.map((kind) => (
                        <label key={kind} className="flex items-center gap-1 text-xs">
                          <input
                            type="checkbox"
                            className="size-3.5"
                            aria-label={`${one.label} ${NAME_LABEL[kind]}`}
                            checked={mine.names.includes(kind)}
                            disabled={busy || !mine.enabled}
                            onChange={() =>
                              change(one.slug, {
                                ...mine,
                                names: mine.names.includes(kind)
                                  ? mine.names.filter((name) => name !== kind)
                                  : NAME_KINDS.filter(
                                      (name) => name === kind || mine.names.includes(name),
                                    ),
                              })
                            }
                          />
                          {NAME_LABEL[kind]}
                        </label>
                      ))}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {one.objects.toLocaleString()}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">{one.open.toLocaleString()}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {one.linked.toLocaleString()}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {one.dismissed.toLocaleString()}
                  </td>
                </tr>
              )
            })}
            {data.types.length === 0 && (
              <tr>
                <td colSpan={7} className="text-muted-foreground px-3 py-3 text-center">
                  축 타입이 없습니다.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {missingNames && (
        <p className="text-sm text-amber-800 dark:text-amber-300">
          선택한 타입마다 찾을 이름(식별자 · 이름 · 별칭)을 하나 이상 선택하세요.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy || !dirty || missingNames} onClick={() => void save()}>
          저장
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy || running || !data.types.some((one) => one.enabled)}
          onClick={() =>
            void act(async () => {
              await mentionApi.scanAll()
              return null
            })
          }
        >
          지금 전부 찾기
        </Button>
        <span className="text-muted-foreground text-xs tabular-nums">
          문서 {data.documents.toLocaleString()}편 · 찾을 차례 {data.pending.toLocaleString()}편
        </span>
      </div>
      {(data.running ?? data.last) && (
        <JobLine job={(data.running ?? data.last)!} running={Boolean(data.running)} />
      )}
    </section>
  )
}
