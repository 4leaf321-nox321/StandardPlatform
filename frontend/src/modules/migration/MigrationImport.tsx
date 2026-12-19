/**
 * 데이터 이관 — 가져오기(ADR 0104). 꾸러미를 업로드하면 계획 작업이 되고, 계획(절마다 몇 건 ·
 * 정의 · 번호 충돌 · 오류 · 경고)을 읽은 뒤 이 설치에 없는 부서를 지정해 적용한다.
 *
 * - **적용은 미리 본 그 계획대로만** — 계획의 지문(`fingerprint`)을 싣는다. 보낸 지문이 계획과
 *   다르면 서버가 409(MIGRATION-0012)로, 그 사이 이 설치가 바뀌었으면 적용 작업이
 *   MIGRATION-0008 로 실패한다 — 어느 쪽이든 그 말과 「다시 미리 보기」 를 보이고 적용을 잠근다.
 * - **부서 맞춤표는 새 객체에만 쓰인다** — 이미 있는 객체의 소유 부서는 바뀌지 않는다. 기본은
 *   「맞추지 않음」(안 보냄 — 새 객체는 전역)이고, 부서를 선택하면 그 slug 를 보낸다. `null`(전역)
 *   은 안 보낸 것과 같아져 보내지 않는다. 선택한 부서에 같은 식별자(식별자 범위가 부서인 타입)가
 *   이미 있으면 적용 작업이 MIGRATION-0014 로 실패한다 — 맞춤표를 바꿔 다시 적용한다.
 * - **이 설치에 없는 열람 제한이 있으면 확인을 받는다**(ADR 0112) — 꾸러미를 낸 인스턴스에서 가려
 *   둔 타입 · 칸이 이 설치에는 제한이 없어 적용하면 모두에게 보인다. 확인 창이 그 목록을 보이고,
 *   「열람 제한 없이 적용합니다 — …」 를 선택해야 「적용」 을 클릭할 수 있다(서버의
 *   `scripts/migration.py` 는 `--accept-missing-restrictions`).
 * - **올리기 상한을 넘는 꾸러미는 보내지 않는다** — 서버의 상한(`/api/jobs/kinds`)과 미리 견주고,
 *   서버가 413 을 내도 같은 안내(서버의 `scripts/migration.py`)를 보인다.
 * - 계획 작업의 번호를 주소(`?plan=`)에 둔다 — 화면을 떠났다 돌아와도 같은 계획을 읽어 적용한다
 *   (떠나면 기다림은 멈추지만 작업은 서버에서 계속 돈다).
 */

import { useEffect, useRef, useState } from 'react'
import { FileUp, Play, RotateCcw } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'

import { jobsApi } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'
import { shownLimit } from '@/modules/files/limit'
import {
  applyResultOf,
  bytesText,
  CLI_IMPORT,
  isMigrationError,
  MIGRATION_PLAN_KIND,
  migrationApi,
  migrationPlanOf,
  PLAN_SECTIONS,
  restrictionText,
  SECTION_LABEL,
} from '@/modules/migration/api'
import type { MigrationApplyResult, MigrationPlan } from '@/modules/migration/api'
import { MigrationApplyView, MigrationPlanView } from '@/modules/migration/MigrationPlanView'
import { JobProgressLine, useJobFollower } from '@/modules/migration/progress'
import { workspaceApi } from '@/modules/workspaces/api'
import { ApiError } from '@/shared/api/client'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { SearchablePicker } from '@/shared/components/SearchablePicker'
import { Button } from '@/shared/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'
import { useResource } from '@/shared/hooks/useResource'

/** 피커의 「맞추지 않음」 — 맞춤표에 적지 않는다(새 객체는 전역, 이미 있는 객체는 그대로). */
const KEEP = '__keep__'
const KEEP_LABEL = '맞추지 않음 — 새 객체는 전역, 이미 있는 객체는 그대로'

/** 선택한 부서에 같은 식별자의 객체가 이미 있다 — 적용 작업이 MIGRATION-0014 로 실패한다. */
const CLASH_HINT =
  '부서 맞춤표에서 다른 부서를 선택하거나 「맞추지 않음」(전역)으로 둔 뒤 다시 「적용」 을 클릭하세요.'

/** 꾸러미의 새 객체 둘이 부서 맞춤 뒤 같은 자리에 같은 식별자로 간다 — 적용 작업이 MIGRATION-0016 으로
 *  실패한다. 둘 중 하나를 다른 부서로 맞춰야 한다. */
const SAME_KEY_HINT =
  '이 설치에 없는 부서 둘을 같은 부서로 맞추면 같은 식별자의 객체가 둘이 됩니다 — 부서 맞춤표에서 서로 다른 부서를 선택한 뒤 다시 「적용」 을 클릭하세요.'

/** 꾸러미가 이 설치보다 새 판이다 — 계획 작업이 MIGRATION-0005 로 실패한다. */
const NEWER_HINT =
  '이 설치를 먼저 같은 판 이상으로 갱신하세요 — 갱신한 뒤 같은 꾸러미를 다시 업로드합니다.'

/** 확인 창에 다 적는 열람 제한의 상한 — 나머지는 수로(계획의 경고가 앞의 몇 개를 적는다). */
const RESTRICTIONS_SHOWN = 30

/**
 * 이 설치에 없는 열람 제한(ADR 0112) — 적용하면 이 객체 · 칸이 이 설치의 모두에게 보인다. 적용한
 * 뒤에 제한을 추가해도 그 사이 나간 것은 돌아오지 않으므로, 선택해야 「적용」 을 클릭할 수 있다.
 */
function MissingRestrictions({
  plan,
  accepted,
  onAccepted,
}: {
  plan: MigrationPlan
  accepted: boolean
  onAccepted: (value: boolean) => void
}) {
  const gaps = plan.missingRestrictions
  const shown = gaps.slice(0, RESTRICTIONS_SHOWN)
  return (
    <div
      className="border-destructive/40 bg-destructive/5 space-y-1 rounded border p-2"
      aria-label="이 설치에 없는 열람 제한"
    >
      <p className="text-destructive font-medium">
        이 설치에 없는 열람 제한 {gaps.length.toLocaleString()}개 — 적용하면 아래 객체 · 칸이 이
        설치의 모두에게 보입니다.
      </p>
      <ul className="list-disc space-y-0.5 pl-5">
        {/* 차례를 key 에 넣는다 — 값 규칙은 같은 칸 · 같은 값으로 부서만 다르게(또는 똑같이)
            여럿 둘 수 있어 규칙의 칸만으로는 겹친다. 이 목록은 다시 늘어놓지 않는다. */}
        {shown.map((one, at) => (
          <li key={`${at}:${one.type}:${one.kind}:${one.key}`}>
            {restrictionText(one)}
            {one.workspaces.length > 0 && (
              <span className="text-muted-foreground">
                {' '}
                (볼 수 있던 부서: {one.workspaces.join(' · ')})
              </span>
            )}
            {one.newType && (
              <span className="text-muted-foreground"> — 이 설치에 아직 없는 타입</span>
            )}
          </li>
        ))}
      </ul>
      {gaps.length > shown.length && (
        <p className="text-muted-foreground">
          외 {(gaps.length - shown.length).toLocaleString()}개
        </p>
      )}
      <p className="text-muted-foreground">
        적용한 뒤에 열람 제한을 추가해도 그 사이 화면 · 코어 API · 코어 구독으로 나간 것은 되돌릴 수
        없습니다. 가리려면 취소하고 정의 › 「열람 제한」 에서 먼저 추가한 뒤 다시 미리 보세요 — 이
        설치에 아직 없는 타입은 꾸러미의 definitions.json 을 정의 가져오기로 먼저 가져온 뒤
        추가합니다.
      </p>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          className="mt-0.5 size-4"
          checked={accepted}
          onChange={(event) => onAccepted(event.target.checked)}
        />
        <span>열람 제한 없이 적용합니다 — 이 객체 · 칸이 모두에게 보이는 것을 확인했습니다.</span>
      </label>
    </div>
  )
}

function failure(job: Job, fallback: string): Error {
  return new Error(job.error ?? (job.status === 'cancelled' ? '취소됐습니다.' : fallback))
}

function asError(caught: unknown): Error {
  return caught instanceof Error ? caught : new Error('알 수 없는 오류')
}

export function MigrationImport() {
  const [params, setParams] = useSearchParams()
  const workspaces = useResource(() => workspaceApi.options(), [])
  const [file, setFile] = useState<File | null>(null)
  const [maxBytes, setMaxBytes] = useState<number | null>(null)
  const [planJob, setPlanJob] = useState<Job | null>(null)
  const [plan, setPlan] = useState<MigrationPlan | null>(null)
  /** 이 설치에 없는 부서마다 새 객체를 넣을 부서 — 값이 `KEEP` 이면 적지 않는다(전역). */
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<'load' | 'plan' | 'apply' | null>(null)
  const [error, setError] = useState<Error | null>(null)
  /** 올리기 상한을 넘었다 — 서버 명령의 안내를 함께 보인다. */
  const [tooLarge, setTooLarge] = useState(false)
  /** 오류 곁에 둘 할 일 — 꾸러미가 이 설치보다 새 판이면 「먼저 갱신」. */
  const [hint, setHint] = useState<string | null>(null)
  /** 미리 본 계획대로 적용할 수 없다 — 지문이 다름(409 MIGRATION-0012) · 그 사이 바뀜(0008). */
  const [changed, setChanged] = useState<Error | null>(null)
  const [confirming, setConfirming] = useState(false)
  /** 이 설치에 없는 열람 제한이 모두에게 보이는 것을 확인했다 — 확인 창을 열 때마다 다시 묻는다. */
  const [openAccepted, setOpenAccepted] = useState(false)
  const [applyJob, setApplyJob] = useState<Job | null>(null)
  const [applied, setApplied] = useState<MigrationApplyResult | null>(null)
  const { running, stuck, follow } = useJobFollower()
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let live = true
    jobsApi
      .kinds()
      .then((kinds) => {
        const found = kinds.find((one) => one.name === MIGRATION_PLAN_KIND)?.max_file_bytes
        if (live && found) setMaxBytes(found)
      })
      .catch(() => {
        // 못 물었으면 견주지 않는다 — 넘으면 서버가 413 으로 거절하고 같은 안내가 선다.
      })
    return () => {
      live = false
    }
  }, [])

  /** 주소의 `?plan=` — 떠났다 돌아온 계획을 다시 읽는다(처음 한 번). */
  const linked = useRef(params.get('plan'))
  useEffect(() => {
    const id = linked.current
    if (!id) return
    linked.current = null
    void (async () => {
      setBusy('load')
      try {
        const found = await jobsApi.get(id)
        if (found.kind !== MIGRATION_PLAN_KIND) {
          setError(new Error('이 주소의 작업은 이관 꾸러미의 계획이 아닙니다.'))
          return
        }
        await settlePlan(found)
      } catch (caught) {
        setError(asError(caught))
      } finally {
        setBusy(null)
      }
    })()
    // 처음 한 번만 — settlePlan 은 매 렌더 새로 만들어지지만 하는 일은 같다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function clearPlan() {
    setPlan(null)
    setPlanJob(null)
    setMapping({})
    setChanged(null)
    setApplyJob(null)
    setApplied(null)
  }

  async function settleApply(started: Job) {
    setApplyJob(started)
    const finished = await follow(started)
    if (!finished) return
    setApplyJob(finished)
    if (finished.status !== 'done') {
      if (isMigrationError(finished.error, 8)) {
        setChanged(failure(finished, ''))
      } else {
        setError(failure(finished, '적용이 끝나지 않았습니다.'))
        if (isMigrationError(finished.error, 14)) setHint(CLASH_HINT)
        if (isMigrationError(finished.error, 16)) setHint(SAME_KEY_HINT)
      }
      return
    }
    setApplied(
      applyResultOf(finished.result) ?? {
        sections: [],
        warnings: [],
        recompute: null,
        snapshotId: null,
      },
    )
  }

  async function settlePlan(started: Job) {
    setPlanJob(started)
    const finished = await follow(started)
    if (!finished) return
    setPlanJob(finished)
    const got = migrationPlanOf(finished.result)
    if (finished.status !== 'done' || !got) {
      // 작업의 오류 글이 곧 까닭이다(`[코드] 말`) — 모르는 형식 · 새 판 · 깨진 꾸러미.
      setError(
        failure(finished, '계획을 세우지 못했습니다 — 작업의 결과가 계획의 모양이 아닙니다.'),
      )
      if (isMigrationError(finished.error, 5)) setHint(NEWER_HINT)
      return
    }
    setPlan(got)
    setMapping(
      Object.fromEntries(
        got.workspaces.filter((one) => !one.target).map((one) => [one.slug, KEEP]),
      ),
    )
    // 이미 적용한(또는 적용 중인) 계획 — 그 적용의 결과를 보인다. 다시 적용하지 않는다.
    if (finished.applied_by) await settleApply(await jobsApi.get(finished.applied_by))
  }

  async function preview() {
    if (!file || busy) return
    setError(null)
    setHint(null)
    setTooLarge(false)
    if (maxBytes !== null && file.size > maxBytes) {
      setTooLarge(true)
      setError(
        new Error(
          `꾸러미가 업로드 상한을 넘습니다(${bytesText(file.size)} — 상한 ${shownLimit(maxBytes)}).`,
        ),
      )
      return
    }
    clearPlan()
    setBusy('plan')
    try {
      const started = await migrationApi.importPackage(file)
      setParams(
        (before) => {
          const next = new URLSearchParams(before)
          next.set('plan', started.id)
          return next
        },
        { replace: true },
      )
      await settlePlan(started)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 413) setTooLarge(true)
      setError(asError(caught))
    } finally {
      setBusy(null)
    }
  }

  async function startApply() {
    if (!planJob || !plan) return
    // 「맞추지 않음」 은 적지 않는다 — 새 객체는 전역이 된다(`null` 과 같다).
    const workspace_map = Object.fromEntries(
      Object.entries(mapping).filter(([, target]) => target !== KEEP),
    )
    let started: Job
    try {
      started = await migrationApi.apply(planJob.id, {
        workspace_map,
        fingerprint: plan.fingerprint,
      })
    } catch (caught) {
      // **보낸 지문이 계획과 다름** — 창을 닫고 화면에 그 말과 「다시 미리 보기」 를 둔다.
      if (caught instanceof ApiError && caught.status === 409 && isMigrationError(caught, 12)) {
        setChanged(caught)
        return
      }
      // 그 밖의 거절(없는 부서 422 MIGRATION-0013 · 같은 식별자 409 MIGRATION-0014 · 오류 있는
      // 계획 409 JOBS-0011 …)은 확인 창이 그 말을 보이고 열린 채로 둔다.
      if (caught instanceof ApiError && isMigrationError(caught, 14)) {
        throw new ApiError(caught.status, {
          error: {
            code: caught.code,
            message: `${caught.message} — ${CLASH_HINT}`,
            request_id: caught.requestId,
            details: caught.details,
          },
        })
      }
      throw caught
    }
    setError(null)
    setHint(null)
    setBusy('apply')
    void settleApply(started)
      .catch((caught: unknown) => setError(asError(caught)))
      .finally(() => setBusy(null))
  }

  const blocked = plan ? plan.errors.length > 0 || (plan.definitions?.errors.length ?? 0) > 0 : true
  const applyLive =
    applyJob !== null && applyJob.status !== 'failed' && applyJob.status !== 'cancelled'
  const applyFailed = applyJob?.status === 'failed' || applyJob?.status === 'cancelled'
  const canApply = !!plan && !blocked && !applyLive && !changed && busy === null
  const missing = plan?.workspaces.filter((one) => !one.target) ?? []
  const nameOf = (slug: string) => workspaces.data?.find((one) => one.slug === slug)?.name ?? slug
  const choiceLabel = (choice: string) => (choice === KEEP ? KEEP_LABEL : nameOf(choice))
  const options = [
    { value: KEEP, label: KEEP_LABEL, keywords: '전역 global' },
    ...(workspaces.data ?? []).map((one) => ({
      value: one.slug,
      label: one.name,
      hint: one.path,
      keywords: one.slug,
    })),
  ]

  return (
    <section className="space-y-4 rounded-md border p-4" aria-labelledby="migration-import">
      <h2 id="migration-import" className="text-base font-semibold">
        가져오기
      </h2>
      <p className="text-muted-foreground text-sm">
        다른 인스턴스에서 내보낸 이관 꾸러미를 업로드하면 먼저 무엇이 될지 보여 줍니다 — 미리 보기는
        아무것도 바꾸지 않습니다. 같은 번호의 객체와, 번호는 없지만 같은 타입 · 식별자의 객체는
        꾸러미의 것과 합치고(「고침」), 둘 다 없으면 꾸러미의 번호로 생성합니다. 이 설치에만 있는
        데이터는 삭제하지 않습니다. 같은 꾸러미를 다시 적용해도 안전합니다(둘째는 전부 「그대로」).
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={inputRef}
          type="file"
          accept=".zip,application/zip,application/x-zip-compressed"
          aria-label="이관 꾸러미 파일"
          className="text-sm"
          disabled={busy !== null}
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null)
            setError(null)
            setTooLarge(false)
          }}
        />
        <Button onClick={() => void preview()} disabled={!file || busy !== null}>
          <FileUp className="mr-1 size-4" />
          {busy === 'plan' ? '업로드 중…' : '미리 보기'}
        </Button>
      </div>
      {maxBytes !== null && (
        <p className="text-muted-foreground text-xs">
          꾸러미 하나는 {shownLimit(maxBytes)} 까지 업로드합니다.
        </p>
      )}

      {busy === 'load' && !running && (
        <p className="text-muted-foreground text-sm" role="status">
          계획을 불러오는 중…
        </p>
      )}
      {running && (
        <JobProgressLine
          job={running}
          stuck={stuck}
          label={applyJob && running.id === applyJob.id ? '적용' : '미리 보기'}
        />
      )}

      <ErrorNotice error={error} />
      {hint && <p className="text-sm font-medium">{hint}</p>}

      {tooLarge && (
        <div className="space-y-1 rounded border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
          <p>큰 꾸러미는 화면으로 업로드하지 않고, 서버에서 같은 일을 하는 명령으로 가져옵니다.</p>
          <p>
            <code className="text-xs">{CLI_IMPORT}</code>
          </p>
          <p className="text-muted-foreground text-xs">
            <code>--apply</code> 를 제외하면 계획만 표시하고, <code>--map 원천=대상</code> 으로 이
            설치에 없는 부서의 새 객체를 넣을 부서를 정합니다(적지 않은 부서는 맞추지 않음 — 새
            객체는 전역).
          </p>
        </div>
      )}

      {changed && (
        <div
          className="space-y-2 rounded border border-amber-500/40 bg-amber-500/5 p-3"
          role="alert"
        >
          <p className="text-sm font-medium">
            미리 본 계획대로 적용할 수 없습니다 — 아무것도 적용하지 않았습니다. 다시 미리 보세요.
          </p>
          <ErrorNotice error={changed} />
        </div>
      )}

      {(changed || applyFailed) && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void preview()}
            disabled={!file || busy !== null}
          >
            <RotateCcw className="mr-1 size-3.5" />
            다시 미리 보기
          </Button>
          {!file && (
            <span className="text-muted-foreground text-xs">
              꾸러미 파일을 다시 선택한 뒤 클릭하세요.
            </span>
          )}
        </div>
      )}

      {plan && (
        <div className="space-y-4 border-t pt-4">
          <h3 className="text-base font-semibold">
            {applied ? '적용했습니다' : '적용하면 이렇게 됩니다'}
          </h3>

          {applied ? <MigrationApplyView result={applied} /> : <MigrationPlanView plan={plan} />}

          {plan.workspaces.length > 0 && !applied && (
            <section className="space-y-2" aria-label="부서 맞춤표">
              <h3 className="text-sm font-semibold">부서 맞춤표</h3>
              <p className="text-muted-foreground text-xs">
                새로 만드는 객체의 소유 부서는 같은 이름(slug)의 부서로 맞춥니다. 이 설치에 없는
                부서는 기본이 「맞추지 않음」 입니다 — 새 객체는 전역이 됩니다. 부서를 선택하면 새
                객체가 그 부서의 것이 됩니다. <b>이미 있는 객체의 소유 부서는 바뀌지 않습니다.</b>{' '}
                꾸러미의 전역 객체는 전역 그대로입니다.
              </p>
              <ErrorNotice error={workspaces.error} />
              <div className="rounded-md border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>꾸러미의 부서</TableHead>
                      <TableHead className="text-right">객체</TableHead>
                      <TableHead>이 설치의 부서</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {plan.workspaces.map((one) => (
                      <TableRow key={one.slug}>
                        <TableCell>
                          {one.name}
                          <span className="text-muted-foreground ml-1 font-mono text-xs">
                            {one.slug}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {one.objects.toLocaleString()}
                        </TableCell>
                        <TableCell>
                          {one.target ? (
                            <span>
                              {nameOf(one.target)}
                              <span className="text-muted-foreground ml-1 text-xs">
                                (같은 이름)
                              </span>
                            </span>
                          ) : (
                            <div className="flex items-center gap-2">
                              <span className="shrink-0 rounded border border-amber-500/50 bg-amber-500/10 px-1.5 text-xs">
                                이 설치에 없음
                              </span>
                              <SearchablePicker
                                id={`migration-map-${one.slug}`}
                                className="w-80"
                                ariaLabel={`${one.name} 의 이 설치 부서`}
                                value={mapping[one.slug] ?? KEEP}
                                onChange={(next) =>
                                  setMapping((before) => ({ ...before, [one.slug]: next }))
                                }
                                placeholder={KEEP_LABEL}
                                searchPlaceholder="부서 이름이나 주소로 검색"
                                emptyText="그런 부서가 없습니다"
                                options={options}
                              />
                            </div>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </section>
          )}

          {!applied && (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                onClick={() => {
                  setOpenAccepted(false)
                  setConfirming(true)
                }}
                disabled={!canApply}
                title={blocked ? '오류가 있어 적용할 수 없습니다' : undefined}
              >
                <Play className="mr-1 size-4" />
                {busy === 'apply' ? '적용 중…' : '적용'}
              </Button>
              {blocked && (
                <span className="text-destructive text-xs">
                  오류가 있어 적용할 수 없습니다 — 꾸러미나 이 설치를 수정한 뒤 다시 미리 보세요.
                </span>
              )}
              {!blocked && !applyLive && !changed && (
                <span className="text-muted-foreground text-xs">
                  아직 아무것도 적용하지 않았습니다 — 위 계획을 읽고 「적용」 을 클릭하세요.
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {confirming && plan && (
        <ConfirmDialog
          open
          title="이관 꾸러미를 적용합니다"
          confirmLabel="적용"
          description={
            <div className="space-y-2">
              <ul className="list-disc space-y-0.5 pl-5">
                {[
                  ...PLAN_SECTIONS.map((key) => ({ key, counts: plan.counts[key] })),
                  ...plan.extras,
                ].map((one) => (
                  <li key={one.key}>
                    {SECTION_LABEL[one.key] ?? one.key} — 새로 {one.counts.create.toLocaleString()}{' '}
                    · 고침 {one.counts.update.toLocaleString()}
                  </li>
                ))}
              </ul>
              {missing.length > 0 && (
                <div>
                  <p>부서 맞춤표(이 설치에 없는 부서):</p>
                  <ul className="list-disc space-y-0.5 pl-5">
                    {missing.map((one) => (
                      <li key={one.slug}>
                        {one.name} → {choiceLabel(mapping[one.slug] ?? KEEP)}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <ul className="list-disc space-y-0.5 pl-5">
                <li>
                  「고침」 은 <b>합칩니다</b> — 꾸러미의 속성 · 별칭 · 유효 연도를 추가하고, 겹치는
                  속성은 꾸러미의 값이 됩니다. 이 설치에만 있는 값 · 관계 · 첨부는 삭제하지
                  않습니다.
                </li>
                <li>
                  이름 · 식별자 · 설명 · 상태처럼 값이 하나인 칸과 문서 본문은{' '}
                  <b>꾸러미의 값으로 바뀝니다</b> — 이 설치의 본문은 지난 판으로 남습니다.
                </li>
                <li>
                  이미 있는 객체의 소유 부서는 바뀌지 않습니다. 이 설치에서 삭제한 객체 · 첨부 ·
                  장표는 되살리지 않고 건너뜁니다(경고) — 병합된 객체는 남은 객체로 잇습니다.
                </li>
                <li>
                  새로 만들거나 고친 줄의 고친 때는 적용한 때가 됩니다. 적용을 되돌리는 기능은 없고,
                  변경 이력에는 적용 한 번의 요약만 남습니다.
                </li>
              </ul>
              {plan.missingRestrictions.length > 0 && (
                <MissingRestrictions
                  plan={plan}
                  accepted={openAccepted}
                  onAccepted={setOpenAccepted}
                />
              )}
            </div>
          }
          confirmDisabled={plan.missingRestrictions.length > 0 && !openAccepted}
          onConfirm={startApply}
          onClose={() => setConfirming(false)}
        />
      )}
    </section>
  )
}
