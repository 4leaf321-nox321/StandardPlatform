/**
 * 본문에서 찾은 이름(ADR 0122) — 문서 아래. 링크 없이 적힌 객체 이름을 「확인 전」 으로 보이고
 * 「연결」 · 「아님」 을 정한다. 본문은 고치지 않는다.
 *
 * - 적힌 모양마다 묶는다 — 같은 말이 여러 객체에 맞으면(「N10」 이 모델과 판매 모델에) 한 묶음에
 *   객체가 여럿이고, 맞는 하나를 연결한다.
 * - 「모두 연결」 — 같은 말에 맞은 다른 객체가 없는 확인 전만.
 * - 정한 것은 접어 둔다(「정한 것 N」) — 「되돌리기」 는 다시 확인 전.
 * - 정하기 · 찾기가 실패해도 목록을 다시 읽는다 — 서버는 하나라도 안 되면 아무것도 저장하지
 *   않으므로, 그 사이 워커가 지운 줄이 목록에 남아 있으면 「모두 연결」 이 매번 같은 오류로 막혔다.
 * - 「지금 찾기」 는 그 문서 하나를 찾는 **작업**을 넣고 끝날 때까지 기다렸다가 다시 읽는다 — 서버는
 *   요청 안에서 찾지 않는다(큰 본문 하나가 웹 프로세스를 묶었다). 화면을 떠나면 기다리기만 멈춘다.
 *   기다리는 동안 막는 것은 「지금 찾기」 하나다 — 「연결」 · 「아님」 은 그대로 정한다. 작업이 오래
 *   대기 중이면(워커가 다른 작업을 실행하는 중이거나 멈춤) 그렇다고 말하고, 2분이 지나면 기다리기를
 *   그만둔다(작업은 대기열에 남는다).
 * - 확인 전이 한 문서의 상한에 닿았으면 서버의 안내(`notes`)를 표시한다.
 * - 이름을 찾을 타입이 없으면 시스템 관리자에게만 한 줄 안내, 다른 사람에게는 아무것도 없다.
 */

import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { isAbortError, JobStalledError, jobsApi, STUCK_MS } from '@/modules/jobs/api'
import { MATCH_LABEL, STATUS_LABEL, mentionApi } from '@/modules/mentions/api'
import type { DocumentNames as Names, NameLink, NameStatus } from '@/modules/mentions/api'
import { useOptionalAuth } from '@/shared/auth/AuthContext'
import { isSystemAdmin } from '@/shared/auth/roles'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/** 표기 차이를 무시한 적힌 모양 — 「BT2041」 과 「BT-2041」 을 한 묶음으로. */
function surfaceKey(row: NameLink): string {
  return (row.surfaces[0] ?? '')
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, '')
}

/** 확인 전을 적힌 모양마다 — 처음 나온 차례(서버가 정한 줄 차례)를 지킨다. */
export function groupBySurface(rows: NameLink[]): NameLink[][] {
  const groups = new Map<string, NameLink[]>()
  for (const row of rows) {
    const key = surfaceKey(row)
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  return [...groups.values()]
}

/**
 * 「지금 찾기」 의 작업 — 도는 중(또는 막 넣음) · 오래 대기 중 · 기다리기를 그만둠(작업은 대기열에
 * 남음).
 */
type ScanWait = 'idle' | 'running' | 'queued' | 'stalled'

const QUEUED_TEXT =
  '찾는 작업이 대기 중입니다 — 작업 워커가 다른 작업을 실행하는 중이거나 실행되고 있지 않을 수 있습니다'

const SCAN_TEXT: Record<Exclude<ScanWait, 'idle'>, string> = {
  running: '찾는 중입니다 — 끝나면 바로 표시됩니다',
  queued: QUEUED_TEXT,
  stalled: `${QUEUED_TEXT}. 작업은 대기열에 남아 차례가 되면 찾습니다(「내 활동 › 작업」 에서 확인하세요)`,
}

function scannedText(data: Names): string {
  if (data.scanned_revision === null) return '아직 찾지 않았습니다 — 1분 안에 찾습니다'
  if (data.scanned_revision !== data.revision)
    return `판 ${data.revision} 은 1분 안에 다시 찾습니다(찾아 본 판 ${data.scanned_revision})`
  const at = data.scanned_at ? ` · ${shownDateTime(data.scanned_at)}` : ''
  return `판 ${data.scanned_revision} 에서 찾음${at}`
}

export function DocumentNames({
  objectId,
  docKey,
  revision,
}: {
  objectId: string
  docKey: string
  /** 문서의 지금 판 — 저장하면 다시 읽는다. */
  revision: number
}) {
  const auth = useOptionalAuth()
  const names = useResource(
    () => mentionApi.ofDocument(objectId, docKey),
    [objectId, docKey, revision],
  )
  const [busy, setBusy] = useState(false)
  const [scan, setScan] = useState<ScanWait>('idle')
  const [failed, setFailed] = useState<Error | null>(null)
  const [showDecided, setShowDecided] = useState(false)
  /** 「지금 찾기」 의 작업을 기다리는 것 — 화면을 떠나면 멈춘다(작업은 서버에서 마저 돈다). */
  const watching = useRef<AbortController | null>(null)
  useEffect(() => () => watching.current?.abort(), [])
  const data = names.data
  if (!data) return null

  if (!data.enabled && data.rows.length === 0) {
    if (!isSystemAdmin(auth?.user)) return null
    return (
      <p className="text-muted-foreground text-xs">
        본문에 링크 없이 적힌 객체 이름은 찾지 않습니다 —{' '}
        <Link to="/admin/ontology/search#mentions" className="underline">
          온톨로지 › 찾기 설정
        </Link>
        의 「문서 속 이름 찾기」 에서 타입을 선택하면 찾습니다.
      </p>
    )
  }
  if (data.rows.length === 0 && !data.can_scan) return null

  const open = data.rows.filter((row) => row.status === 'open')
  const decided = data.rows.filter((row) => row.status !== 'open')
  // 한 번에 200줄까지(서버의 한도) — 나머지는 다음 「모두 연결」 에서.
  const easy = open.filter((row) => row.can_decide && row.rivals.length === 0).slice(0, 200)

  async function run(work: () => Promise<unknown>) {
    setBusy(true)
    setFailed(null)
    try {
      await work()
    } catch (caught) {
      setFailed(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
      // 실패해도 다시 읽는다 — 문서를 고친 뒤 워커가 다시 찾으며 지운 확인 전 줄이 목록에 남아
      // 있으면, 그 줄 하나 때문에 몇 번을 눌러도 같은 404 로 아무것도 저장되지 않았다.
      names.reload()
    }
  }

  const decide = (rows: NameLink[], status: NameStatus) =>
    run(() => mentionApi.decide(rows.map((row) => ({ id: row.id, status }))))

  /**
   * 작업을 넣고 끝나기를 기다린다 — 실패 · 취소면 그 까닭을 보인다. 「연결」 · 「아님」 의 `busy` 는
   * 쥐지 않는다(전에는 기다리는 내내 최대 2분 그 단추들이 비활성화됐다). 2분 넘게 대기면 워커가
   * 다른 긴 작업을 실행하는 중일 수도 있어 오류가 아니라 대기 중이라고 말한다.
   */
  async function scanNow() {
    const mine = new AbortController()
    watching.current = mine
    setScan('running')
    setFailed(null)
    let next: ScanWait = 'idle'
    try {
      const started = await mentionApi.scan(objectId, docKey)
      if (started.job) {
        const since = Date.now()
        const done = await jobsApi.waitFor(
          started.job.id,
          (job) =>
            setScan(
              job.status === 'queued' && Date.now() - since > STUCK_MS ? 'queued' : 'running',
            ),
          undefined,
          undefined,
          mine.signal,
        )
        if (done.status !== 'done')
          throw new Error(
            done.error ?? (done.status === 'cancelled' ? '취소됐습니다.' : '찾지 못했습니다.'),
          )
      }
    } catch (caught) {
      // 화면을 떠났다 — 작업은 서버에서 마저 돈다.
      if (isAbortError(caught)) return
      if (caught instanceof JobStalledError) next = 'stalled'
      else setFailed(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    }
    if (mine.signal.aborted) return
    setScan(next)
    names.reload()
  }

  const waiting = scan === 'running' || scan === 'queued'

  return (
    <section aria-label="본문에서 찾은 이름" className="space-y-2 border-t pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold">본문에서 찾은 이름</h3>
        {open.length > 0 && <Badge variant="secondary">확인 전 {open.length}</Badge>}
        <span className="text-muted-foreground text-xs tabular-nums">
          {scan === 'idle' ? scannedText(data) : SCAN_TEXT[scan]}
        </span>
        <span className="ml-auto flex gap-1">
          {easy.length > 1 && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => void decide(easy, 'linked')}
            >
              모두 연결 ({easy.length})
            </Button>
          )}
          {data.can_scan && (
            <Button size="sm" variant="ghost" disabled={waiting} onClick={() => void scanNow()}>
              지금 찾기
            </Button>
          )}
        </span>
      </div>
      {data.rows.length > 0 && (
        <p className="text-muted-foreground text-xs">
          링크 없이 적힌 객체 이름입니다 — 「연결」 하면 그 객체의 「이 객체를 언급한 문서」 에
          표시되고, 「아님」 이면 다시 묻지 않습니다. 본문은 그대로입니다.
        </p>
      )}
      {data.notes.map((note) => (
        <p key={note} className="text-muted-foreground text-xs">
          {note}
        </p>
      ))}
      <ErrorNotice error={failed} />

      {data.rows.length === 0 && (
        <p className="text-muted-foreground text-sm">찾은 이름이 없습니다.</p>
      )}
      {open.length > 0 && (
        <ul className="divide-y rounded-md border text-sm">
          {groupBySurface(open).map((rows) => (
            <li key={rows[0].id} className="space-y-1.5 px-3 py-2">
              <p className="text-xs">
                <span className="font-medium">「{rows[0].surfaces[0]}」</span>{' '}
                <span className="text-muted-foreground">{rows[0].snippet}</span>
              </p>
              {rows.length > 1 && (
                <p className="text-xs text-amber-800 dark:text-amber-300">
                  같은 말이 객체 {rows.length}개에 맞습니다 — 문장을 보고 맞는 것을 연결하고
                  나머지는 「아님」 으로 정하세요.
                </p>
              )}
              {rows.map((row) => (
                <div key={row.id} className="flex flex-wrap items-center gap-2">
                  <Link
                    to={`/o/${row.target.type_slug}/${row.target.id}`}
                    className="font-medium underline-offset-4 hover:underline"
                  >
                    {row.target.label}
                  </Link>
                  <span className="text-muted-foreground text-xs">
                    {row.target.type_label} · {MATCH_LABEL[row.matched] ?? row.matched} · 본문에{' '}
                    {row.count}번
                  </span>
                  {row.can_decide && (
                    <span className="ml-auto flex gap-1">
                      <Button
                        size="sm"
                        disabled={busy}
                        onClick={() => void decide([row], 'linked')}
                      >
                        연결
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => void decide([row], 'dismissed')}
                      >
                        아님
                      </Button>
                    </span>
                  )}
                </div>
              ))}
            </li>
          ))}
        </ul>
      )}

      {decided.length > 0 && (
        <div className="space-y-1">
          <Button size="sm" variant="ghost" onClick={() => setShowDecided(!showDecided)}>
            정한 것 {decided.length}
          </Button>
          {showDecided && (
            <ul className="divide-y rounded-md border text-sm">
              {decided.map((row) => (
                <li key={row.id} className="flex flex-wrap items-center gap-2 px-3 py-1.5">
                  <Badge variant={row.status === 'linked' ? 'secondary' : 'outline'}>
                    {STATUS_LABEL[row.status]}
                  </Badge>
                  <span className="text-muted-foreground text-xs">「{row.surfaces[0]}」 →</span>
                  <Link
                    to={`/o/${row.target.type_slug}/${row.target.id}`}
                    className="underline-offset-4 hover:underline"
                  >
                    {row.target.label}
                  </Link>
                  {row.decided_by && (
                    <span className="text-muted-foreground text-xs">
                      {row.decided_by}
                      {row.decided_at && ` · ${shownDateTime(row.decided_at)}`}
                    </span>
                  )}
                  {row.can_decide && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="ml-auto"
                      disabled={busy}
                      onClick={() => void decide([row], 'open')}
                    >
                      되돌리기
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
