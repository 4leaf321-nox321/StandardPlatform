/**
 * 데이터 이관 — 내보내기(ADR 0104). 묶음 · 첨부 파일 · 지표 정의 · 장표를 선택해 작업을 넣고,
 * 끝나면 무엇을 몇 건 담았는지와 경고를 보이며 꾸러미를 다운로드한다.
 *
 * **묶음은 전부가 기본이다** — 전부 선택이면 `groups` 를 보내지 않는다. 서버(`exporter.pick_types`)는
 * 그때 사이드바 묶음이 없는 타입까지 모든 타입을 담는다. 하나라도 해제하면 선택한 묶음만 보내고,
 * 서버는 **그 아래 묶음까지** 담으며(상위 묶음은 정의만) 묶음이 없는 타입은 담지 않는다. 어느
 * 쪽이든 투영 타입(부서 · 계정처럼 원 표를 비추는 `kind_class='system'`)은 담지 않는다.
 *
 * 그래서 선택한 묶음의 아래 묶음은 해제할 수 없게 그린다 — 해제해 보여도 서버가 담는다.
 */

import { useState } from 'react'
import { Download, PackageOpen } from 'lucide-react'

import { jobsApi } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'
import {
  bytesText,
  CLI_EXPORT,
  exportResultOf,
  isMigrationError,
  migrationApi,
  PACKAGE_FALLBACK_NAME,
  SECTION_LABEL,
} from '@/modules/migration/api'
import type { MigrationExportBody, MigrationExportCounts } from '@/modules/migration/api'
import { JobProgressLine, useJobFollower } from '@/modules/migration/progress'
import { ontologyApi } from '@/modules/ontology/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'

/** 결과에 보일 차례 — 정의 → 데이터 → 파일 → 덧붙인 것. */
const COUNT_ORDER: (keyof MigrationExportCounts)[] = [
  'types',
  'relation_types',
  'objects',
  'relations',
  'aliases',
  'documents',
  'attachments',
  'metrics',
  'slide_templates',
  'slides',
]

export function MigrationExport() {
  const groups = useResource(() => ontologyApi.groups(), [])
  /** 해제한 묶음 — 비어 있으면 전부(기본). 묶음 목록이 늦게 와도 전부 선택으로 선다. */
  const [unpicked, setUnpicked] = useState<Set<string>>(new Set())
  const [files, setFiles] = useState(true)
  const [metrics, setMetrics] = useState(true)
  const [slides, setSlides] = useState(true)
  const [busy, setBusy] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  /** 꾸러미의 한 덩어리가 너무 크다(MIGRATION-0015) — 묶음을 나눠 내보낸다. */
  const [splitHint, setSplitHint] = useState(false)
  const [finished, setFinished] = useState<Job | null>(null)
  const { running, stuck, follow } = useJobFollower()

  const allGroups = groups.data ?? []
  const bySlug = new Map(allGroups.map((one) => [one.slug, one]))
  /** 선택한 상위 묶음 — 있으면 이 묶음은 그 묶음을 따라 담긴다(서버가 아래 묶음까지 담는다). */
  const coveredBy = (slug: string): string | null => {
    const seen = new Set<string>([slug])
    let up = bySlug.get(slug)?.parent_slug ?? null
    while (up && !seen.has(up)) {
      seen.add(up)
      if (!unpicked.has(up) && bySlug.has(up)) return bySlug.get(up)?.label ?? up
      up = bySlug.get(up)?.parent_slug ?? null
    }
    return null
  }
  const picked = allGroups.filter((one) => !unpicked.has(one.slug))
  /** 담기는 묶음 — 선택한 것과, 선택한 묶음의 아래 묶음. */
  const included = allGroups.filter(
    (one) => !unpicked.has(one.slug) || coveredBy(one.slug) !== null,
  )
  const nonePicked = allGroups.length > 0 && picked.length === 0
  const result = finished ? exportResultOf(finished.result) : null

  function toggle(slug: string) {
    setUnpicked((before) => {
      const next = new Set(before)
      if (next.has(slug)) next.delete(slug)
      else next.add(slug)
      return next
    })
  }

  async function start() {
    if (busy || nonePicked) return
    setBusy(true)
    setError(null)
    setSplitHint(false)
    setFinished(null)
    try {
      const body: MigrationExportBody = {
        files,
        extras: [
          ...(metrics ? (['metrics'] as const) : []),
          ...(slides ? (['slides'] as const) : []),
        ],
      }
      // 아래 묶음은 상위를 따라 서버가 담으므로 맨 위의 것만 보낸다.
      if (unpicked.size > 0) {
        body.groups = picked.filter((one) => coveredBy(one.slug) === null).map((one) => one.slug)
      }
      const done = await follow(await migrationApi.exportPackage(body))
      if (!done) return
      if (done.status !== 'done') {
        setError(
          new Error(
            done.error ??
              (done.status === 'cancelled' ? '취소됐습니다.' : '내보내기가 끝나지 않았습니다.'),
          ),
        )
        setSplitHint(isMigrationError(done.error, 15))
        return
      }
      setFinished(done)
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  async function download() {
    if (!finished || downloading) return
    setDownloading(true)
    setError(null)
    try {
      await jobsApi.download(finished.id, PACKAGE_FALLBACK_NAME)
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setDownloading(false)
    }
  }

  return (
    <section className="space-y-4 rounded-md border p-4" aria-labelledby="migration-export">
      <h2 id="migration-export" className="text-base font-semibold">
        내보내기
      </h2>
      <p className="text-muted-foreground text-sm">
        정의 · 객체 · 관계 · 별칭 · 문서 본문 · 첨부 파일을 이관 꾸러미(zip) 하나로 만듭니다. 객체
        번호를 그대로 담아, 가져온 인스턴스에서도 문서 속 링크 · 첨부 · 장표의 주제가 그대로
        이어집니다. 계정 · 토큰 · 설정 · 변경 이력 · 지운 객체는 담지 않습니다.
      </p>

      <fieldset className="space-y-2" disabled={busy}>
        <legend className="text-sm font-medium">묶음</legend>
        {groups.loading && !groups.data ? (
          <p className="text-muted-foreground text-sm">묶음을 불러오는 중…</p>
        ) : groups.error ? (
          <>
            <ErrorNotice error={groups.error} />
            <p className="text-muted-foreground text-xs">
              묶음 목록을 불러오지 못해 선택할 수 없습니다 — 내보내기는 모든 타입을 담습니다(투영
              타입 제외).
            </p>
          </>
        ) : allGroups.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            사이드바 묶음이 없습니다 — 모든 타입을 담습니다(투영 타입 제외).
          </p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-muted-foreground tabular-nums">
                {unpicked.size === 0
                  ? `전부 선택 (${allGroups.length}개) — 사이드바 묶음이 없는 타입까지 모든 타입을 담습니다.`
                  : `${included.length} / ${allGroups.length}개 선택 — 선택한 묶음과 그 아래 묶음의 타입만 담습니다. 사이드바 묶음이 없는 타입은 담지 않고, 상위 묶음은 정의만 담습니다.`}
              </span>
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() => setUnpicked(new Set())}
                disabled={unpicked.size === 0}
              >
                전부 선택
              </Button>
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() => setUnpicked(new Set(allGroups.map((one) => one.slug)))}
                disabled={nonePicked}
              >
                전부 해제
              </Button>
            </div>
            <ul className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {allGroups.map((one) => {
                const parent = coveredBy(one.slug)
                return (
                  <li key={one.slug}>
                    <label
                      className="flex items-center gap-2 text-sm"
                      title={
                        parent ? `상위 묶음 「${parent}」 을(를) 선택해 함께 담습니다` : undefined
                      }
                    >
                      <input
                        type="checkbox"
                        checked={!unpicked.has(one.slug) || parent !== null}
                        disabled={parent !== null}
                        onChange={() => toggle(one.slug)}
                      />
                      <span className="truncate">
                        {one.parent_slug && (
                          <span className="text-muted-foreground">
                            {allGroups.find((up) => up.slug === one.parent_slug)?.label ??
                              one.parent_slug}{' '}
                            ›{' '}
                          </span>
                        )}
                        {one.label}
                        {!one.is_active && (
                          <span className="text-muted-foreground ml-1 text-xs">(비활성)</span>
                        )}
                        {parent && (
                          <span className="text-muted-foreground ml-1 text-xs">
                            (상위 묶음에 포함)
                          </span>
                        )}
                      </span>
                    </label>
                  </li>
                )
              })}
            </ul>
          </>
        )}
        <p className="text-muted-foreground text-xs">
          부서 · 계정처럼 원 표를 비추는 투영 타입은 담지 않습니다 — 객체가 따로 없고, 소유 부서는
          가져오는 쪽에서 부서 이름(slug)으로 맞춥니다.
        </p>
      </fieldset>

      <fieldset className="space-y-1.5" disabled={busy}>
        <legend className="text-sm font-medium">함께 담을 것</legend>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={files} onChange={() => setFiles(!files)} />
          첨부 파일 포함
          <span className="text-muted-foreground text-xs">
            — 해제하면 첨부 파일 본체를 담지 않습니다(가져오는 쪽 저장소에 같은 파일이 없는 첨부는
            건너뜁니다)
          </span>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={metrics} onChange={() => setMetrics(!metrics)} />
          지표 정의
          <span className="text-muted-foreground text-xs">
            — 값은 가져온 인스턴스에서 다시 계산합니다
          </span>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={slides} onChange={() => setSlides(!slides)} />
          장표
          <span className="text-muted-foreground text-xs">
            — 장표 틀과 장표, 작성자는 적용한 관리자가 됩니다
          </span>
        </label>
      </fieldset>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          onClick={() => void start()}
          disabled={busy || nonePicked}
          title={nonePicked ? '묶음을 하나 이상 선택하세요' : undefined}
        >
          <PackageOpen className="mr-1 size-4" />
          {busy ? '내보내는 중…' : '내보내기'}
        </Button>
        {nonePicked && (
          <span className="text-muted-foreground text-xs">묶음을 하나 이상 선택하세요.</span>
        )}
      </div>

      {running && <JobProgressLine job={running} stuck={stuck} label="내보내기" />}

      <ErrorNotice error={error} />
      {splitHint && (
        <p className="text-sm font-medium">
          사이드바 묶음을 나눠 여러 번 내보내세요 — 위 「묶음」 에서 일부만 선택해 내보낸 뒤,
          나머지를 선택해 다시 내보냅니다. 가져올 때는 꾸러미마다 따로 미리 보고 적용합니다.
        </p>
      )}

      {finished && (
        <div className="space-y-3 rounded-md border border-emerald-500/40 bg-emerald-500/5 p-3">
          <p className="text-sm font-medium">꾸러미를 만들었습니다.</p>
          {result && (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3 lg:grid-cols-5">
              {COUNT_ORDER.filter((key) => result.counts[key] !== undefined).map((key) => (
                <div key={key} className="flex items-baseline gap-2">
                  <dt className="text-muted-foreground">{SECTION_LABEL[key] ?? key}</dt>
                  <dd className="tabular-nums">
                    {(result.counts[key] ?? 0).toLocaleString()}
                    {key === 'attachments' && result.counts.file_bytes !== undefined && (
                      <span className="text-muted-foreground ml-1 text-xs">
                        (파일 {bytesText(result.counts.file_bytes)})
                      </span>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {result && result.warnings.length > 0 && (
            <div className="space-y-1 rounded border border-amber-500/40 bg-amber-500/5 p-2">
              {result.warnings.map((one) => (
                <p key={one} className="text-xs text-amber-700 dark:text-amber-400">
                  {one}
                </p>
              ))}
            </div>
          )}
          <Button size="sm" onClick={() => void download()} disabled={downloading}>
            <Download className="mr-1 size-3.5" />
            {downloading ? '다운로드 준비 중…' : '꾸러미 다운로드'}
          </Button>
          <p className="text-muted-foreground text-xs">
            브라우저가 바로 다운로드합니다 — 진행은 브라우저의 다운로드 목록에서 확인하세요.
            다운로드 주소는 2분 동안 한 번만 쓰이므로, 다시 받으려면 단추를 다시 클릭합니다.
          </p>
        </div>
      )}

      <p className="text-muted-foreground text-xs">
        꾸러미가 커서 브라우저로 다운로드하기 어려우면 서버에서 <code>{CLI_EXPORT}</code> 로 같은
        꾸러미를 만듭니다.
      </p>
    </section>
  )
}
