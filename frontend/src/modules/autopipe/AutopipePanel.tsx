/**
 * 자동 파이프라인(ADR 0124) — **HWAX 포털의 엔진이 해석 결과를 이 설치에 적도록 설정하는 자리.**
 * 서버 › 포털 연결 탭의 한 절이다(시스템 관리자).
 *
 * - 과제 타입 · 단계 칸 · 단계 대응표(원래 값 → 계약 코드) · 입력 칸 — 엔진이 받는 「바뀐 과제」 의
 *   모양이다. 대응표에 없고 계약 코드도 아닌 값은 「모름」 으로 보낸다(짐작하지 않는다).
 * - 결과 타입 · 관계 — 엔진이 적는 「해석 결과」 객체와 과제를 잇는 관계. 「표준 모양으로 생성」 은
 *   타입 · 관계 · 상태 흐름(확인 전 → 확정 · 반려, 막기)을 한 번에 만든다.
 * - 서비스 계정 — `.env` 의 `AUTOPIPE_SERVICE_EMAIL` 과 게이트웨이 위임. 화면에서는 상태만 본다.
 */

import { useState } from 'react'

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutopipeSettingDraft, AutopipeSetup, AutopipeType } from '@/modules/autopipe/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

const SELECT = 'border-input bg-background h-9 w-full rounded-md border px-3 text-sm'
/** 대응표 줄의 선택 상자 — 줄마다 하나라 좁고 낮게. */
const SELECT_SMALL = 'border-input bg-background h-8 w-40 rounded-md border px-2 text-sm'

/** 「표준 모양으로 생성」 의 이름 — 같은 slug 가 이미 있으면 서버가 거절한다(409). */
const STANDARD = { slug: 'auto_result', label: '해석 결과', relation_slug: 'auto_result_of' }

function draftOf(setup: AutopipeSetup): AutopipeSettingDraft {
  const setting = setup.setting
  return {
    project_type_slug: setting.project_type?.slug ?? '',
    revision_key: setting.revision_key,
    revision_map: setting.revision_map,
    input_keys: setting.input_keys,
    result_type_slug: setting.result_type?.slug ?? '',
    relation_slug: setting.relation_slug,
  }
}

function typeOf(setup: AutopipeSetup, slug: string): AutopipeType | undefined {
  return setup.types.find((one) => one.slug === slug)
}

function rawText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return Array.isArray(value) ? value.join(', ') : String(value)
}

function ServiceLine({ setup }: { setup: AutopipeSetup }) {
  const service = setup.service
  return (
    <div className="space-y-1 rounded-md border p-3 text-sm">
      <p>
        <span className="text-muted-foreground">서비스 계정</span>{' '}
        {service.email ? (
          <span className="font-mono text-xs">{service.email}</span>
        ) : (
          <span className="text-muted-foreground">정하지 않음</span>
        )}
        {service.display_name && ` (${service.display_name})`} —{' '}
        {service.ready ? (
          <b className="text-emerald-700 dark:text-emerald-400">사용 가능</b>
        ) : (
          <b className="text-amber-800 dark:text-amber-300">사용할 수 없음</b>
        )}
      </p>
      {service.problems.length > 0 && (
        <ul className="text-muted-foreground list-disc pl-5 text-xs">
          {service.problems.map((one) => (
            <li key={one}>{one}</li>
          ))}
        </ul>
      )}
      <p className="text-muted-foreground text-xs">
        서비스 계정은 <code>.env</code> 의 <code>AUTOPIPE_SERVICE_EMAIL</code> 로 정합니다 — 엔진만
        사용하는 계정이라 화면으로 로그인하지 않고, 자동 파이프라인 말고는 아무것도 읽거나 수정하지
        않습니다.
      </p>
    </div>
  )
}

export function AutopipePanel() {
  const state = useResource(() => autopipeApi.setup(), [])
  const [shown, setShown] = useState<AutopipeSetup | null>(null)
  const [draft, setDraft] = useState<AutopipeSettingDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<Error | null>(null)

  const setup = shown ?? state.data
  if (!setup) {
    return (
      <section className="space-y-2">
        <h2 className="text-base font-semibold">자동 파이프라인</h2>
        <ErrorNotice error={state.error} />
      </section>
    )
  }

  const saved = draftOf(setup)
  const current = draft ?? saved
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(saved)
  const project = typeOf(setup, current.project_type_slug)
  const result = typeOf(setup, current.result_type_slug)
  const revisionField = project?.fields.find((one) => one.key === current.revision_key)
  const rawValues = Array.from(
    new Set([
      ...(revisionField?.enum_options ?? []),
      ...setup.raw_revision_values,
      ...Object.keys(current.revision_map),
    ]),
  )
  const relations = setup.relations.filter(
    (one) =>
      (!result || one.src_type_slugs.length === 0 || one.src_type_slugs.includes(result.slug)) &&
      (!project || one.dst_type_slugs.length === 0 || one.dst_type_slugs.includes(project.slug)),
  )

  function change(next: Partial<AutopipeSettingDraft>) {
    setDraft({ ...current, ...next })
  }

  async function act(work: () => Promise<AutopipeSetup>) {
    setBusy(true)
    setFailed(null)
    try {
      setShown(await work())
      setDraft(null)
    } catch (caught) {
      setFailed(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  const savedProject = Boolean(setup.setting.project_type)
  const ready = setup.problems.length === 0 && setup.service.ready

  return (
    <section className="space-y-3" aria-label="자동 파이프라인">
      <h2 className="text-base font-semibold">자동 파이프라인</h2>
      <p className="text-muted-foreground text-sm">
        HWAX 포털의 자동 파이프라인 엔진이 이 설치에서 <b>바뀐 과제</b>를 받고, 앞 단계(해석 앱)의
        결과를 <b>「해석 결과」 객체</b>로 적어 과제에 연결합니다. 적힌 결과는 「확인 전」 이고,
        확정 · 반려는 사람이 객체 화면에서 합니다. 엔진은 과제를 수정하지 않습니다.
      </p>

      <ErrorNotice error={failed ?? state.error} />
      <ServiceLine setup={setup} />

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm">
          <span className="text-muted-foreground text-xs">과제 타입</span>
          <select
            aria-label="과제 타입"
            className={SELECT}
            value={current.project_type_slug}
            disabled={busy}
            onChange={(event) =>
              change({
                project_type_slug: event.target.value,
                revision_key: '',
                revision_map: {},
                input_keys: [],
              })
            }
          >
            <option value="">선택하지 않음</option>
            {setup.types.map((one) => (
              <option key={one.slug} value={one.slug}>
                {one.label} ({one.slug})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="text-muted-foreground text-xs">단계 칸</span>
          <select
            aria-label="단계 칸"
            className={SELECT}
            value={current.revision_key}
            disabled={busy || !project}
            onChange={(event) => change({ revision_key: event.target.value })}
          >
            <option value="">없음 — 단계를 보내지 않음</option>
            {(project?.fields ?? []).map((one) => (
              <option key={one.key} value={one.key}>
                {one.label} ({one.key})
              </option>
            ))}
          </select>
        </label>
      </div>

      {current.revision_key && (
        <div className="space-y-1">
          <p className="text-muted-foreground text-xs">
            단계 대응표 — 단계 칸의 값을 계약 코드(<code>dv1</code> · <code>mp</code> …)로 바꿉니다.
            「대응 없음」 이면 값이 이미 계약 코드일 때만 그대로 보내고, 아니면 「모름」 으로
            보냅니다.
          </p>
          <div className="max-w-xl overflow-x-auto rounded-md border">
            <table className="w-full text-sm">
              <thead className="text-muted-foreground text-xs">
                <tr className="border-b">
                  <th className="px-3 py-2 text-left font-normal">단계 칸의 값</th>
                  <th className="px-3 py-2 text-left font-normal">계약 코드</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {rawValues.map((word) => (
                  <tr key={word}>
                    <td className="px-3 py-1.5">{word}</td>
                    <td className="px-3 py-1.5">
                      <select
                        aria-label={`${word} 의 계약 코드`}
                        className={SELECT_SMALL}
                        value={current.revision_map[word] ?? ''}
                        disabled={busy}
                        onChange={(event) => {
                          const next = { ...current.revision_map }
                          if (event.target.value) next[word] = event.target.value
                          else delete next[word]
                          change({ revision_map: next })
                        }}
                      >
                        <option value="">대응 없음</option>
                        {setup.revision_codes.map((code) => (
                          <option key={code} value={code}>
                            {code}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
                {rawValues.length === 0 && (
                  <tr>
                    <td colSpan={2} className="text-muted-foreground px-3 py-3 text-center">
                      단계 칸에 들어 있는 값이 없습니다.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {project && (
        <fieldset className="space-y-1">
          <legend className="text-muted-foreground text-xs">
            입력 칸 — 이 칸의 값이 바뀌면 엔진이 과제를 다시 봅니다(이름 · 다른 칸의 변경은 보내지
            않습니다).
          </legend>
          <div className="flex flex-wrap gap-3">
            {project.fields
              .filter((one) => one.key !== current.revision_key)
              .map((one) => (
                <label key={one.key} className="flex items-center gap-1 text-sm">
                  <input
                    type="checkbox"
                    className="size-4"
                    aria-label={`입력 칸 ${one.label}`}
                    checked={current.input_keys.includes(one.key)}
                    disabled={busy}
                    onChange={() =>
                      change({
                        input_keys: current.input_keys.includes(one.key)
                          ? current.input_keys.filter((key) => key !== one.key)
                          : [...current.input_keys, one.key],
                      })
                    }
                  />
                  {one.label}
                </label>
              ))}
          </div>
        </fieldset>
      )}

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm">
          <span className="text-muted-foreground text-xs">결과 타입</span>
          <select
            aria-label="결과 타입"
            className={SELECT}
            value={current.result_type_slug}
            disabled={busy}
            onChange={(event) => change({ result_type_slug: event.target.value })}
          >
            <option value="">선택하지 않음</option>
            {setup.types
              .filter((one) => one.slug !== current.project_type_slug)
              .map((one) => (
                <option key={one.slug} value={one.slug}>
                  {one.label} ({one.slug})
                </option>
              ))}
          </select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="text-muted-foreground text-xs">결과 → 과제 관계</span>
          <select
            aria-label="결과 → 과제 관계"
            className={SELECT}
            value={current.relation_slug}
            disabled={busy || !result}
            onChange={(event) => change({ relation_slug: event.target.value })}
          >
            <option value="">선택하지 않음</option>
            {relations.map((one) => (
              <option key={one.slug} value={one.slug}>
                {one.label} ({one.slug})
              </option>
            ))}
          </select>
        </label>
      </div>

      {setup.problems.length > 0 && (
        <ul className="list-disc space-y-0.5 rounded-md border border-amber-500/40 bg-amber-500/5 p-3 pl-8 text-sm">
          {setup.problems.map((one) => (
            <li key={one}>{one}</li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          disabled={busy || !dirty || state.stale}
          onClick={() => void act(() => autopipeApi.save(current))}
        >
          저장
        </Button>
        {!setup.setting.result_type && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy || dirty || !savedProject}
            title={savedProject ? undefined : '과제 타입을 먼저 저장하세요'}
            onClick={() => void act(() => autopipeApi.makeResultType(STANDARD))}
          >
            표준 모양으로 생성
          </Button>
        )}
        <span className="text-muted-foreground text-xs">
          {ready ? '엔진이 결과를 적을 수 있습니다.' : '엔진이 아직 결과를 적을 수 없습니다.'}
          {setup.setting.updated_at &&
            ` · 마지막 저장 ${shownDateTime(setup.setting.updated_at)}` +
              (setup.setting.updated_by_name ? ` (${setup.setting.updated_by_name})` : '')}
        </span>
      </div>
      {!setup.setting.result_type && (
        <p className="text-muted-foreground text-xs">
          「표준 모양으로 생성」 은 결과 타입 「{STANDARD.label}」 · 과제로 가는 관계 · 상태
          흐름(확인 전 → 확정 · 반려, 막기)을 한 번에 생성하고 설정에 저장합니다.
        </p>
      )}

      {setup.preview.length > 0 && (
        <div className="space-y-1">
          <p className="text-muted-foreground text-xs">
            미리 보기 — 저장된 설정으로 엔진이 받을 과제(최근에 수정한 것부터 {setup.preview.length}
            개)
          </p>
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-sm">
              <thead className="text-muted-foreground text-xs">
                <tr className="border-b whitespace-nowrap">
                  <th className="px-3 py-2 text-left font-normal">식별자</th>
                  <th className="px-3 py-2 text-left font-normal">이름</th>
                  <th className="px-3 py-2 text-left font-normal">단계 칸의 값</th>
                  <th className="px-3 py-2 text-left font-normal">계약 코드</th>
                  <th className="px-3 py-2 text-left font-normal">자동 실행 대상</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {setup.preview.map((one) => (
                  <tr key={one.id}>
                    <td className="px-3 py-1.5 font-mono text-xs whitespace-nowrap">
                      {one.key ?? '—'}
                    </td>
                    <td className="min-w-48 px-3 py-1.5">{one.label}</td>
                    <td className="px-3 py-1.5">{rawText(one.raw_revision)}</td>
                    <td className="px-3 py-1.5 font-mono text-xs whitespace-nowrap">
                      {one.revision ?? '모름'}
                    </td>
                    <td className="px-3 py-1.5 whitespace-nowrap">
                      {one.current ? '예' : '아니요'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}
