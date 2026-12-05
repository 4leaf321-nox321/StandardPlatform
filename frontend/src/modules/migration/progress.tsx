/**
 * 이관 화면의 작업 기다리기 — 진행률 한 줄과, **화면을 떠나면 묻기를 멈추는** 기다림.
 *
 * 작업은 서버에서 계속 돈다(떠난다고 취소하지 않는다) — 진행 줄의 「작업 화면에서 보기」 가 그
 * 작업을 다시 찾는 길이다.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { Link } from 'react-router-dom'

import { isAbortError, jobsApi, STUCK_MS } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'

/**
 * 작업을 끝까지 기다린다. 화면이 닫히면 묻기를 멈추고 `null` 을 돌려준다(오류가 아니다).
 *
 * `running` 은 기다리는 동안의 작업(진행률), `stuck` 은 워커가 안 집어 가는 듯한 상태다.
 */
export function useJobFollower() {
  const controller = useRef<AbortController | null>(null)
  const [running, setRunning] = useState<Job | null>(null)
  const [stuck, setStuck] = useState(false)

  useEffect(() => {
    const live = new AbortController()
    controller.current = live
    return () => live.abort()
  }, [])

  const follow = useCallback(async (started: Job): Promise<Job | null> => {
    const signal = controller.current?.signal
    setRunning(started)
    setStuck(false)
    const since = Date.now()
    try {
      return await jobsApi.waitFor(
        started.id,
        (job) => {
          setRunning(job)
          setStuck(job.status === 'queued' && Date.now() - since > STUCK_MS)
        },
        undefined,
        undefined,
        signal,
      )
    } catch (caught) {
      if (isAbortError(caught)) return null
      throw caught
    } finally {
      setRunning(null)
      setStuck(false)
    }
  }, [])

  return { running, stuck, follow }
}

/** 도는 작업의 한 줄 — 단계 · 몇 / 몇, 그리고 작업 화면으로 가는 링크. */
export function JobProgressLine({
  job,
  stuck,
  label,
}: {
  job: Job
  stuck: boolean
  label: string
}) {
  const { stage, done, total } = job.progress
  const text =
    job.status === 'queued'
      ? stuck
        ? '대기 중 — 작업 워커가 실행되고 있지 않을 수 있습니다. 「내 활동 › 작업」 에서 확인하세요.'
        : '대기 중 — 작업 워커를 기다립니다.'
      : total > 0
        ? `${stage || label} ${done.toLocaleString()} / ${total.toLocaleString()}`
        : `${stage || label}…`
  return (
    <p className="text-muted-foreground flex flex-wrap items-center gap-2 text-sm" role="status">
      <Loader2 className="size-3.5 animate-spin" />
      <span className="tabular-nums">
        {label}: {text}
      </span>
      <Link to={`/jobs?job=${job.id}`} className="text-primary underline-offset-4 hover:underline">
        작업 화면에서 보기
      </Link>
    </p>
  )
}
