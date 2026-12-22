/**
 * 감사 기록의 「바뀐 것」 을 **줄로 편다** — 기록마다 모양이 다르다.
 *
 *   {칸: {before, after}}              고친 기록. 칸마다 한 줄
 *   {before: {…}, after: {…}}          통째로 담은 전 · 후 — **달라진 칸만** 편다
 *   {properties: {before: {…}, …}}     둘을 겹친 것(객체 수정은 속성 전체의 전 · 후를 담는다)
 *   {was: 전, enabled: 후}             켜고 끄기(확장 모듈 · 코어 공개)
 *   {rows: 84, since: …}               수 · 목록 · null — 값 그대로
 *
 * 속성 스물 가운데 하나를 고친 기록을 통째로 적으면 무엇이 바뀌었는지를 사람이 견줘야 한다. 그래서
 * 전 · 후가 객체면 다른 칸만 남긴다.
 *
 * **모르는 모양도 잃지 않는다** — 못 편 것은 JSON 으로 보인다. 홈 게시의 `split: null` 하나에서
 * 화면 전체가 죽은 적이 있다(2026-10-08).
 */

export type ChangeRow =
  | { field: string; diff: true; before: unknown; after: unknown }
  | { field: string; diff: false; value: unknown }

/**
 * 자주 나오는 칸의 이름 — 없는 것은 기록의 키 그대로다.
 *
 * **속성의 키는 옮기지 않는다.** 타입이 정한 키가 우연히 `status` 여도 그것은 그 타입의 칸이지 객체의
 * 「상태」 가 아니다.
 */
const FIELD_LABELS: Record<string, string> = {
  label: '이름',
  name: '이름',
  description: '설명',
  status: '상태',
  properties: '속성',
  aliases: '별칭',
  owner_workspace_id: '소유 부서',
  valid_from_year: '시작 연도',
  valid_to_year: '끝 연도',
  valid_from: '시작일',
  valid_to: '끝날',
  evidence_note: '근거',
  confidence: '확신도',
  relation: '관계 종류',
  src_label: '출발',
  dst_label: '도착',
  role: '역할',
  is_active: '활성',
  enabled: '활성',
  is_system_admin: '시스템 관리자',
  core: '코어 공개',
  rows: '줄',
}

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i

type Bag = Record<string, unknown>

function isBag(value: unknown): value is Bag {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** `{before, after}` 꼴인가 — 다른 키가 섞였으면 아니다(그것을 잃지 않게 통째로 보인다). */
function isDiff(value: unknown): value is { before?: unknown; after?: unknown } {
  if (!isBag(value)) return false
  const keys = Object.keys(value)
  return keys.length > 0 && keys.every((key) => key === 'before' || key === 'after')
}

function same(a: unknown, b: unknown): boolean {
  return a === b || JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

function named(path: string[]): string {
  const [head = '', ...rest] = path
  const inner = head === 'properties' ? rest : rest.map((key) => FIELD_LABELS[key] ?? key)
  return [FIELD_LABELS[head] ?? head, ...inner].join(' › ')
}

function diffRows(path: string[], before: unknown, after: unknown): ChangeRow[] {
  const bags = [before, after].filter((one) => one !== null && one !== undefined)
  if (bags.length > 0 && bags.every(isBag)) {
    const was = (before ?? {}) as Bag
    const now = (after ?? {}) as Bag
    const changed = [...new Set([...Object.keys(was), ...Object.keys(now)])].filter(
      (key) => !same(was[key], now[key]),
    )
    if (changed.length > 0) {
      return changed.map((key) => ({
        field: named([...path, key]),
        diff: true,
        before: was[key],
        after: now[key],
      }))
    }
  }
  return [{ field: named(path) || '값', diff: true, before, after }]
}

function rowsOf(path: string[], value: unknown): ChangeRow[] {
  if (isDiff(value)) return diffRows(path, value.before, value.after)
  // 전 · 후 여럿을 한 칸에 모은 것(관계 제안 수정의 `changed`).
  if (isBag(value) && Object.keys(value).length > 0 && Object.values(value).every(isDiff)) {
    return Object.entries(value).flatMap(([key, one]) => rowsOf([...path, key], one))
  }
  return [{ field: named(path), diff: false, value }]
}

export function changeRows(changes: Bag | null | undefined): ChangeRow[] {
  // `_` 로 시작하는 키는 기록에 붙인 표식(묶음 번호 등)이다 — 칸이 아니다.
  const entries = Object.entries(changes ?? {}).filter(([key]) => !key.startsWith('_'))
  const top: Bag = Object.fromEntries(entries)
  const rest = entries.filter(([key]) => key !== 'before' && key !== 'after')

  const [only] = rest.filter(([key]) => key !== 'was')
  if ('was' in top && only && rest.length === 2) {
    return [{ field: named([only[0]]), diff: true, before: top.was, after: only[1] }]
  }
  return [
    ...('before' in top || 'after' in top ? diffRows([], top.before, top.after) : []),
    ...rest.flatMap(([key, value]) => rowsOf([key], value)),
  ]
}

/** 값 하나를 글로 — 객체 · 목록은 JSON 으로(`[object Object]` 가 되지 않게). */
export function shownValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '예' : '아니오'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** 목록의 한 칸에 드는 길이 — 넘는 것은 「자세히」 에 다 있다. */
const SUMMARY_VALUE = 60

function cut(value: unknown): string {
  const text = shownValue(value).replace(/\s+/g, ' ')
  return text.length > SUMMARY_VALUE ? `${text.slice(0, SUMMARY_VALUE)}…` : text
}

/** 목록에 적는 한 줄. 번호(uuid)뿐인 값은 뺀다 — 사람이 읽을 것이 없고 「자세히」 에는 있다. */
export function changeSummary(rows: ChangeRow[]): string {
  return (
    rows
      .filter((row) => row.diff || !(typeof row.value === 'string' && UUID.test(row.value)))
      .map((row) =>
        row.diff
          ? `${row.field}: ${cut(row.before)} → ${cut(row.after)}`
          : `${row.field}: ${cut(row.value)}`,
      )
      .join(', ') || '—'
  )
}
