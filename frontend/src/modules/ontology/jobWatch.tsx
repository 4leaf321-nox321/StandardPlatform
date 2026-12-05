/**
 * 창이 작업을 기다리는 것 — 키 변경 · 종류 변경 · 옮기기 창이 함께 쓴다.
 *
 * 값이 많으면 이 창들은 작업을 세우고 끝날 때까지 1.5초마다 묻는다. 전에는 기다리는 중에도 Esc ·
 * X · 바깥 클릭으로 창이 닫혔고, 닫힌 뒤에도 묻기가 작업이 끝날 때까지 이어졌다(끝나면 사라진
 * 창에 결과를 쓰려 했다). 그래서:
 *
 * - **닫히면(언마운트) 묻기를 멈춘다** — `jobsApi.waitFor` 의 `signal`. 작업은 서버에서 계속 돈다.
 * - **기다리는 동안은 창이 안 닫힌다**(부르는 쪽이 `busy` 로 막는다). 대신 「작업 화면에서 계속
 *   보기」 가 묻기를 멈추고 창을 닫은 뒤 「작업」 화면의 그 작업(`/jobs?job=<번호>`)으로 간다 —
 *   계획 작업이면 거기서 적용하고, 적용 작업이면 거기서 끝을 본다.
 */

import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { jobsApi } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'
import { Button } from '@/shared/components/ui/button'

export function useJobWatch() {
  const controller = useRef<AbortController | null>(null)
  /** 지금 기다리는 작업 — 없으면 null. */
  const [running, setRunning] = useState<string | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  /** 작업이 끝날 때까지 — 멈추면(`stop` · 언마운트) `AbortError` 로 던진다. */
  async function wait(id: string, onTick?: (job: Job) => void): Promise<Job> {
    const mine = new AbortController()
    controller.current = mine
    setRunning(id)
    try {
      return await jobsApi.waitFor(id, onTick, undefined, undefined, mine.signal)
    } finally {
      if (controller.current === mine) setRunning(null)
    }
  }

  return {
    running,
    wait,
    /** 묻기를 멈춘다 — 작업은 취소하지 않는다. */
    stop: () => controller.current?.abort(),
    /** 멈춰서 끝난 것인가 — 그때는 오류를 보이지 않는다(창은 이미 닫혔다). */
    stopped: () => controller.current?.signal.aborted ?? false,
  }
}

/** 기다리는 작업을 「작업」 화면에 맡기고 창을 닫는 단추 — 기다리는 동안 「취소」 자리에 선다. */
export function ContinueInJobs({ job, onLeave }: { job: string; onLeave: () => void }) {
  return (
    <Button variant="outline" asChild>
      <Link to={`/jobs?job=${encodeURIComponent(job)}`} onClick={onLeave}>
        작업 화면에서 계속 보기
      </Link>
    </Button>
  )
}
