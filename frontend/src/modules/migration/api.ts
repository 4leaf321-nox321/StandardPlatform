/**
 * 데이터 이관 — 이관 꾸러미(zip 하나)의 내보내기 · 가져오기(ADR 0104).
 *
 * 셋 다 작업이 된다: 내보내기(`migration_export`) → 결과 파일 / 가져오기(`migration_plan`) → 계획 /
 * 적용(`migration_apply`) → 절마다 몇 건. 화면은 작업을 기다리며 진행률을 그리고, 끝나면 결과를
 * 이 파일의 모양으로 읽는다.
 *
 * **타입은 손으로 적었다** — 백엔드와 같은 때 만들어져 `schema.d.ts` 가 아직 이 경로를 모른다.
 * `npm run api:types` 로 다시 만든 뒤에는 그쪽 이름으로 바꾼다. 그때까지 결과는 **모양을 보고**
 * 읽는다(`exportResultOf` · `migrationPlanOf` · `applyResultOf`) — 칸 하나가 어긋나도 화면이 통째로
 * 멈추지 않고 그 칸만 비게.
 */

import type { Job } from '@/modules/jobs/api'
import type { ImportPlan } from '@/modules/ontology/api'
import { api } from '@/shared/api/client'

/** 작업 종류 — 올리기 상한(`/api/jobs/kinds` 의 `max_file_bytes`)을 이 이름으로 찾는다. */
export const MIGRATION_PLAN_KIND = 'migration_plan'

/** 서버가 이름을 안 주면(`Content-Disposition`) 쓰는 내려받을 이름. */
export const PACKAGE_FALLBACK_NAME = '이관-꾸러미.zip'

/** 큰 꾸러미의 길 — 올리기 상한을 넘으면 서버에서 같은 코드로 한다. */
export const CLI_EXPORT = 'scripts/migration.py export --out <꾸러미.zip>'
export const CLI_IMPORT =
  'scripts/migration.py import --file <꾸러미.zip> [--map 원천=대상] [--apply]'

export type MigrationExtra = 'metrics' | 'slides'

/** `POST /api/migration/export` 의 몸통 — `groups` 를 안 보내면 전부. */
export interface MigrationExportBody {
  groups?: string[]
  files?: boolean
  extras?: MigrationExtra[]
}

export interface MigrationExportCounts {
  types: number
  relation_types: number
  objects: number
  relations: number
  aliases: number
  documents: number
  attachments: number
  file_bytes: number
  metrics: number
  slide_templates: number
  slides: number
}

/** 내보내기 작업의 결과. */
export interface MigrationExportResult {
  format: string
  counts: Partial<MigrationExportCounts>
  warnings: string[]
}

/** 계획의 한 절 — 새로 · 고침 · 그대로. */
export interface PlanCounts {
  create: number
  update: number
  unchanged: number
}

export interface MigrationSource {
  app_slug: string
  app_name: string
  version: string
  head: string
  exported_at: string
}

export interface MigrationTypePlan extends PlanCounts {
  slug: string
  label: string
}

/** 꾸러미의 객체가 쓰는 소유 부서 — `target` 이 비면 이 설치에 같은 slug 의 부서가 없다. */
export interface MigrationWorkspacePlan {
  slug: string
  name: string
  objects: number
  target: string | null
}

export interface MigrationConflict {
  kind: string
  id: string
  message: string
}

/**
 * 이 설치에 없는 열람 제한(ADR 0112) — 꾸러미를 낸 인스턴스에서 가려 둔 타입 · 칸인데 이 설치에는 같은
 * 제한이 없는 것. 적용하면 그 객체 · 칸이 이 설치의 모두에게 보인다(확인 창이 확인을 받는다).
 */
export interface MigrationMissingRestriction {
  type: string
  typeLabel: string
  kind: 'type' | 'row' | 'field'
  /** 「타입 전부」 · 「값이 맞는 객체」 · 「칸」 — 정의 › 「열람 제한」 과 같은 말(서버가 준다). */
  kindLabel: string
  key: string
  keyLabel: string
  values: string[]
  /** 꾸러미를 낸 인스턴스에서 볼 수 있던 부서(slug). */
  workspaces: string[]
  /** 이 설치에 아직 없는 타입 — 정의만 먼저 가져와야 제한을 만들 수 있다. */
  newType: boolean
}

export type PlanSection = 'objects' | 'relations' | 'documents' | 'attachments'

export const PLAN_SECTIONS: PlanSection[] = ['objects', 'relations', 'documents', 'attachments']

/** 덧붙임을 담은 꾸러미에만 오는 절 — 계획의 `counts` 에 있으면 함께 보인다. */
const EXTRA_SECTIONS = ['metrics', 'slide_templates', 'slides']

/** 가져오기 계획 작업(`migration_plan`)의 결과. `errors` 가 있으면 적용할 수 없다. */
export interface MigrationPlan {
  format: string
  source: MigrationSource | null
  fingerprint: string
  counts: Record<PlanSection, PlanCounts>
  /** 덧붙임의 절(지표 정의 · 장표 틀 · 장표) — 꾸러미에 담긴 것만. */
  extras: { key: string; counts: PlanCounts }[]
  /** 정의 가져오기와 같은 계획 — 없으면 null. */
  definitions: ImportPlan | null
  types: MigrationTypePlan[]
  workspaces: MigrationWorkspacePlan[]
  conflicts: MigrationConflict[]
  /** 번호 충돌의 전체 수 — `conflicts` 는 앞의 몇 건만 싣는다. */
  conflictsTotal: number
  warnings: string[]
  /** 충돌도 여기에 오른다 — 하나라도 있으면 적용할 수 없다. */
  errors: string[]
  /** 이 설치에 없는 열람 제한 — 있으면 적용 확인 창이 확인을 받는다. 옛 계획에는 없다(빈 목록). */
  missingRestrictions: MigrationMissingRestriction[]
}

/**
 * `POST /api/migration/plans/{job_id}/apply` 의 몸통 — 부서 맞춤표(`workspace_map`).
 *
 * **새로 만드는 객체에만 쓰인다** — 이미 있는 객체의 소유 부서는 바뀌지 않는다. 안 적은 부서는 같은
 * slug 의 부서, 없으면 전역(`null` 과 같다)이라 화면은 「맞추지 않음」 을 적지 않고, 선택한 부서
 * slug 만 보낸다. 그 부서에 같은 식별자(식별자 범위가 부서인 타입)가 이미 있으면 적용 작업이
 * MIGRATION-0014 로 실패한다.
 */
export interface MigrationApplyBody {
  workspace_map: Record<string, string | null>
  fingerprint: string
}

/** 적용의 한 절 — 만든 · 수정한 · 그대로. */
export interface ApplyCounts {
  created: number
  updated: number
  unchanged: number
}

/** 적용 뒤 다시 계산하도록 넣은 것 — 지표(slug) · 뜻으로 찾기 · 지식 그래프 지도. */
export interface MigrationRecompute {
  metrics: string[]
  semantic: boolean
  graphMap: boolean
}

/** 적용 작업(`migration_apply`)의 결과 — 절마다 셈과 경고. */
export interface MigrationApplyResult {
  sections: { key: string; counts: ApplyCounts }[]
  warnings: string[]
  recompute: MigrationRecompute | null
  /** 적용 직전 정의의 스냅샷 — 정의가 바뀌었을 때만. */
  snapshotId: string | null
}

/** 오류(서버 응답 · 작업의 `error` 글)가 이 이관 오류 번호인가 — 접두사는 설치마다 다르다. */
export function isMigrationError(
  error: { code?: string; message?: string } | string | null | undefined,
  n: number,
): boolean {
  if (!error) return false
  const needle = `MIGRATION-${String(n).padStart(4, '0')}`
  const text = typeof error === 'string' ? error : `${error.code ?? ''} ${error.message ?? ''}`
  return text.includes(needle)
}

export const migrationApi = {
  /** 내보내기 작업을 넣는다 — 끝나면 `jobsApi.download` 로 받는다. */
  exportPackage: (body: MigrationExportBody) => api.post<Job>('/migration/export', body),
  /** 꾸러미를 올려 계획 작업을 넣는다 — 아무것도 바꾸지 않는다. */
  importPackage: (file: File) => {
    const form = new FormData()
    form.set('file', file)
    return api.postForm<Job>('/migration/import', form)
  },
  /** 미리 본 계획을 적용한다 — 지문이 다르면 409(그 사이 이 설치가 바뀜). */
  apply: (planJobId: string, body: MigrationApplyBody) =>
    api.post<Job>(`/migration/plans/${planJobId}/apply`, body),
}

// --- 결과 읽기 -----------------------------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function num(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function texts(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((one): one is string => typeof one === 'string') : []
}

function planCounts(value: unknown): PlanCounts {
  const one = isRecord(value) ? value : {}
  return { create: num(one.create), update: num(one.update), unchanged: num(one.unchanged) }
}

/** 내보내기 작업의 결과인가 — 셈(`counts`)이 객체여야 한다. */
export function exportResultOf(result: unknown): MigrationExportResult | null {
  if (!isRecord(result) || !isRecord(result.counts)) return null
  const counts: Partial<MigrationExportCounts> = {}
  for (const [key, value] of Object.entries(result.counts)) {
    if (typeof value === 'number') counts[key as keyof MigrationExportCounts] = value
  }
  return { format: str(result.format), counts, warnings: texts(result.warnings) }
}

function definitionsOf(value: unknown): ImportPlan | null {
  if (!isRecord(value) || !Array.isArray(value.changes)) return null
  return {
    applied: value.applied === true,
    changes: value.changes
      .filter(
        (one): one is ImportPlan['changes'][number] =>
          isRecord(one) && typeof one.kind === 'string' && typeof one.slug === 'string',
      )
      .map((one) => ({ ...one, fields: texts(one.fields) })),
    warnings: texts(value.warnings),
    errors: texts(value.errors),
    snapshot_id: typeof value.snapshot_id === 'string' ? value.snapshot_id : null,
    fingerprint: typeof value.fingerprint === 'string' ? value.fingerprint : undefined,
  }
}

/**
 * 가져오기 계획 작업의 결과인가 — 셈(`counts`)이 절마다 있고 지문이 있어야 한다. 빠진 목록은 빈
 * 목록으로 읽는다(그 절이 없는 꾸러미).
 */
export function migrationPlanOf(result: unknown): MigrationPlan | null {
  if (!isRecord(result) || !isRecord(result.counts) || typeof result.fingerprint !== 'string') {
    return null
  }
  const counts = result.counts
  const source = isRecord(result.source)
    ? {
        app_slug: str(result.source.app_slug),
        app_name: str(result.source.app_name),
        version: str(result.source.version),
        head: str(result.source.head),
        exported_at: str(result.source.exported_at),
      }
    : null
  const rows = (value: unknown) => (Array.isArray(value) ? value.filter(isRecord) : [])
  return {
    format: str(result.format),
    source,
    fingerprint: result.fingerprint,
    counts: {
      objects: planCounts(counts.objects),
      relations: planCounts(counts.relations),
      documents: planCounts(counts.documents),
      attachments: planCounts(counts.attachments),
    },
    extras: EXTRA_SECTIONS.filter((key) => isRecord(counts[key])).map((key) => ({
      key,
      counts: planCounts(counts[key]),
    })),
    definitions: definitionsOf(result.definitions),
    types: rows(result.types).map((one) => ({
      slug: str(one.slug),
      label: str(one.label) || str(one.slug),
      ...planCounts(one),
    })),
    workspaces: rows(result.workspaces)
      .filter((one) => typeof one.slug === 'string')
      .map((one) => ({
        slug: str(one.slug),
        name: str(one.name) || str(one.slug),
        objects: num(one.objects),
        target: typeof one.target === 'string' && one.target ? one.target : null,
      })),
    conflicts: rows(result.conflicts).map((one) => ({
      kind: str(one.kind),
      id: str(one.id),
      message: str(one.message),
    })),
    conflictsTotal: num(result.conflicts_total),
    warnings: texts(result.warnings),
    errors: texts(result.errors),
    missingRestrictions: rows(result.missing_restrictions)
      .filter(
        (one) =>
          typeof one.type === 'string' &&
          (one.kind === 'type' || one.kind === 'row' || one.kind === 'field'),
      )
      .map((one) => ({
        type: str(one.type),
        typeLabel: str(one.type_label) || str(one.type),
        kind: one.kind as MigrationMissingRestriction['kind'],
        kindLabel: str(one.kind_label) || str(one.kind),
        key: str(one.key),
        keyLabel: str(one.key_label) || str(one.key),
        values: texts(one.values),
        workspaces: texts(one.workspaces),
        newType: one.new_type === true,
      })),
  }
}

/** 「인사 평가 — 타입 전부」 · 「부품 — 칸 단가」 · 「과제 — 값이 맞는 객체 보안등급 = 대외비」. */
export function restrictionText(one: MigrationMissingRestriction): string {
  if (one.kind === 'type') return `${one.typeLabel} — ${one.kindLabel}`
  if (one.kind === 'row')
    return `${one.typeLabel} — ${one.kindLabel} ${one.keyLabel} = ${one.values.join(' · ')}`
  return `${one.typeLabel} — ${one.kindLabel} ${one.keyLabel}`
}

function isApplyCounts(value: unknown): value is Record<string, unknown> {
  return isRecord(value) && ('created' in value || 'updated' in value || 'unchanged' in value)
}

/**
 * 적용 작업의 결과 — 절마다 `{created, updated, unchanged}`. 절이 맨 위에 오든 `counts` 안에 오든
 * 읽는다(계약이 「절마다」 까지만 정했다).
 */
export function applyResultOf(result: unknown): MigrationApplyResult | null {
  if (!isRecord(result)) return null
  const holder = isRecord(result.counts) ? result.counts : result
  const sections = Object.entries(holder)
    .filter(([, value]) => isApplyCounts(value))
    .map(([key, value]) => {
      const one = value as Record<string, unknown>
      return {
        key,
        counts: {
          created: num(one.created),
          updated: num(one.updated),
          unchanged: num(one.unchanged),
        },
      }
    })
  if (sections.length === 0) return null
  const recompute = isRecord(result.recompute)
    ? {
        metrics: texts(result.recompute.metrics),
        semantic: result.recompute.semantic === true,
        graphMap: result.recompute.graph_map === true,
      }
    : null
  return {
    sections,
    warnings: texts(result.warnings),
    recompute,
    snapshotId: typeof result.snapshot_id === 'string' ? result.snapshot_id : null,
  }
}

/** 화면에 보일 절 이름 — 모르는 절은 그 이름 그대로. */
export const SECTION_LABEL: Record<string, string> = {
  definitions: '정의',
  types: '타입',
  relation_types: '관계 종류',
  objects: '객체',
  relations: '관계',
  aliases: '별칭',
  documents: '문서',
  attachments: '첨부',
  metrics: '지표 정의',
  slide_templates: '장표 틀',
  slides: '장표',
}

/** 「1.4MB」 · 「320KB」 — 첨부 파일 본체의 크기. */
export function bytesText(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)}GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)}MB`
  if (bytes > 0) return `${Math.max(1, Math.round(bytes / 1024))}KB`
  return '0'
}
