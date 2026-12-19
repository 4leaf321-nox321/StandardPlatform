/**
 * 열람 제한 — **정한 부서만 보는 것**(ADR 0112).
 *
 * 부서 범위는 「누가 가진 객체인가」 로 가린다. 그것만으로는 「인사 평가는 인사팀만」 · 「대외비 과제는
 * 보안팀만」 · 「부품의 단가는 구매팀만」 을 말할 수 없다 — 그 말을 정의 쪽에서 규칙으로 둔다.
 *
 * 규칙은 이 설치에만 있다(정의 내보내기 · 카탈로그 · 키트로 안 나간다). 사람과 AI(MCP · 개인 토큰)에게
 * 똑같이 걸린다.
 */

import { useMemo, useState } from 'react'
import { EyeOff, Plus } from 'lucide-react'

import type { ObjectType, PropertyDef } from '@/modules/ontology/api'
import { useOntology } from '@/modules/ontology/OntologyLayout'
import {
  choicesOf,
  IdleChoiceNote,
  RuleWorkspaces,
  WorkspaceNote,
} from '@/modules/ontology/RestrictionWorkspaces'
import type { WorkspaceChoice } from '@/modules/ontology/RestrictionWorkspaces'
import {
  KIND_LABELS,
  MASKABLE_KINDS,
  ROW_KINDS,
  viewRestrictionsApi,
} from '@/modules/ontology/viewRestrictions'
import type { ViewRestriction, ViewRestrictionKind } from '@/modules/ontology/viewRestrictions'
import { workspaceApi } from '@/modules/workspaces/api'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

const SELECT = 'border-input bg-background h-9 w-full rounded-md border px-2 text-sm'

type TypeWithProperties = ObjectType & { properties: PropertyDef[] }

/** 이름에 쓰이는 칸 — 이름 틀 · 앞머리 · 개정 칸(백엔드 `restrictions.name_keys`). 칸 규칙을 못 건다. */
export function nameKeys(type: TypeWithProperties): Set<string> {
  const found = new Set<string>()
  for (const match of (type.title_template || '').matchAll(/\{([^{}]+)\}/g)) {
    found.add(match[1].trim())
  }
  const prefix = type.label_prefix || ''
  if (prefix.startsWith('properties.')) found.add(prefix.slice('properties.'.length))
  if (type.revision_key) found.add(type.revision_key)
  return found
}

/** 값 목록이 같은가 — 차례와 겹침은 보지 않는다(서버가 겹침을 걷어 저장한다). */
function sameValues(left: string[], right: string[]): boolean {
  const a = new Set(left)
  const b = new Set(right)
  return a.size === b.size && [...a].every((one) => b.has(one))
}

/** 규칙이 무엇을 가리나 — 한 줄 말. */
function whatOf(rule: ViewRestriction): string {
  if (rule.kind === 'type') return '이 타입의 객체 전부'
  if (rule.kind === 'field') return `칸 「${rule.key_label}」 의 값`
  return `「${rule.key_label}」 이(가) ${rule.values.join(' · ')} 인 객체`
}

export default function OntologyRestrictionsPage() {
  const { schema } = useOntology()
  const [typeFilter, setTypeFilter] = useState('')
  const found = useResource(() => viewRestrictionsApi.list(typeFilter || undefined), [typeFilter])
  const workspaces = useResource(() => workspaceApi.list(true), [])
  const [editing, setEditing] = useState<ViewRestriction | 'new' | null>(null)
  const [removing, setRemoving] = useState<ViewRestriction | null>(null)

  // 원 표를 비추는 타입은 빼다 — 값이 원 표에 있어 객체 표의 규칙으로 못 가린다.
  const types = useMemo(
    () => (schema?.types ?? []).filter((one) => one.kind_class !== 'system'),
    [schema],
  )
  const rules = found.data?.items ?? []

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl space-y-1 text-sm">
          <p className="text-muted-foreground">
            부서 범위와 따로, <b>정한 부서만 보게</b> 합니다 — 타입 전부(「인사 평가는 인사팀만」),
            값이 맞는 객체(「보안등급이 대외비면 보안팀만」), 칸 하나(「부품의 단가는 구매팀만」).
            사람과 AI 에게 똑같이 걸리고, 시스템 관리자에게는 걸리지 않습니다.
          </p>
          <p className="text-muted-foreground">
            객체를 가진 부서의 구성원은 자기 부서 객체를 늘 봅니다(타입 · 값 규칙). 볼 수 없는
            칸으로는 거르거나 묶을 수 없고, 값을 입력할 수도 없습니다.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-muted-foreground text-sm" htmlFor="restriction-type">
            타입
          </label>
          <select
            id="restriction-type"
            className="border-input bg-background h-8 rounded-md border px-2 text-sm"
            value={typeFilter}
            onChange={(event) => setTypeFilter(event.target.value)}
          >
            <option value="">전체</option>
            {types.map((one) => (
              <option key={one.slug} value={one.slug}>
                {one.label}
              </option>
            ))}
          </select>
          <Button size="sm" onClick={() => setEditing('new')}>
            <Plus className="mr-1 size-4" />
            규칙 추가
          </Button>
        </div>
      </div>

      {found.error && <ErrorNotice error={found.error} />}
      {found.data && rules.length === 0 && (
        <EmptyState title="열람 제한이 없습니다" hint="규칙이 없으면 부서 범위만으로 보입니다." />
      )}

      {rules.length > 0 && (
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-muted-foreground text-left text-xs">
              <tr>
                <th className="px-3 py-2 font-medium">타입</th>
                <th className="px-3 py-2 font-medium">가리는 것</th>
                <th className="px-3 py-2 font-medium">볼 수 있는 부서</th>
                <th className="px-3 py-2 font-medium">까닭</th>
                <th className="px-3 py-2 font-medium">추가</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {rules.map((rule) => (
                <tr key={rule.id} className="border-t align-top">
                  <td className="px-3 py-2 whitespace-nowrap">{rule.type_label}</td>
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant="secondary">{rule.kind_label}</Badge>
                      <span>{whatOf(rule)}</span>
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <RuleWorkspaces rule={rule} />
                  </td>
                  <td className="text-muted-foreground px-3 py-2">{rule.note || '—'}</td>
                  <td className="text-muted-foreground px-3 py-2 text-xs whitespace-nowrap">
                    {rule.created_by_label || '(알 수 없음)'}
                    <br />
                    {shownDateTime(rule.created_at)}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    <Button variant="ghost" size="sm" onClick={() => setEditing(rule)}>
                      수정
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setRemoving(rule)}>
                      삭제
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editing && (
        <RestrictionDialog
          rule={editing === 'new' ? null : editing}
          types={types}
          workspaces={choicesOf(workspaces.data ?? [], found.data?.workspace_choices)}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            found.reload()
          }}
        />
      )}

      <ConfirmDialog
        open={removing !== null}
        title="열람 제한 삭제"
        description={
          removing
            ? `「${removing.type_label}」 의 「${whatOf(removing)}」 규칙을 삭제합니다. 바로 모든 사람에게 다시 보입니다.`
            : ''
        }
        confirmLabel="삭제"
        destructive
        onConfirm={async () => {
          if (!removing) return
          await viewRestrictionsApi.remove(removing.id)
          setRemoving(null)
          found.reload()
        }}
        onClose={() => setRemoving(null)}
      />
    </div>
  )
}

interface DialogProps {
  /** 비었으면 새 규칙 — 있으면 값 · 부서 · 까닭만 고친다(종류 · 타입 · 칸은 삭제하고 새로). */
  rule: ViewRestriction | null
  types: TypeWithProperties[]
  workspaces: WorkspaceChoice[]
  onClose: () => void
  onSaved: () => void
}

export function RestrictionDialog({ rule, types, workspaces, onClose, onSaved }: DialogProps) {
  const [typeSlug, setTypeSlug] = useState(rule?.type_slug ?? '')
  const [kind, setKind] = useState<ViewRestrictionKind>(rule?.kind ?? 'type')
  const [key, setKey] = useState(rule?.key ?? '')
  const [values, setValues] = useState<string[]>(rule?.values ?? [])
  const [typed, setTyped] = useState((rule?.values ?? []).join('\n'))
  const [chosen, setChosen] = useState<string[]>(
    (rule?.workspaces ?? []).flatMap((one) => (one.slug ? [one.slug] : [])),
  )
  const [note, setNote] = useState(rule?.note ?? '')
  const [error, setError] = useState<Error | null>(null)
  const [saving, setSaving] = useState(false)

  const type = types.find((one) => one.slug === typeSlug)
  const names = type ? nameKeys(type) : new Set<string>()
  const candidates = (type?.properties ?? []).filter((one) =>
    kind === 'row' ? ROW_KINDS.has(one.data_type) : MASKABLE_KINDS.has(one.data_type),
  )
  const property = type?.properties.find((one) => one.key === key)
  // 고를 수 있는 값이 정해진 칸은 고르게 한다 — 오타 값은 아무것도 안 가린다.
  const options =
    property?.data_type === 'enum'
      ? (property.enum_options ?? [])
      : property?.data_type === 'bool'
        ? ['true', 'false']
        : null
  // **규칙에 든 값 중 지금 선택지에 없는 것도 체크된 줄로 보인다.** 속성 수정으로 선택지에서 뺀
  // 값은 그 값을 가진 객체에 옛 값으로 남아 이 규칙이 계속 가린다 — 전에는 그 값을 줄에서 감추고
  // 저장 때 빼서, 부서만 바꿔도 그 객체가 모두에게 보였다. 빼려면 사람이 직접 해제한다.
  const stale =
    options && rule?.kind === 'row' && rule.key === key
      ? rule.values.filter((one) => !options.includes(one))
      : []
  const choices = options ? [...options, ...stale] : null
  const ruleValues =
    kind !== 'row'
      ? []
      : choices
        ? values.filter((one) => choices.includes(one))
        : typed
            .split('\n')
            .map((one) => one.trim())
            .filter(Boolean)

  const ready =
    Boolean(typeSlug) &&
    chosen.length > 0 &&
    (kind === 'type' || Boolean(key)) &&
    (kind !== 'row' || ruleValues.length > 0) &&
    !(kind === 'field' && names.has(key))

  function toggle(list: string[], value: string): string[] {
    return list.includes(value) ? list.filter((one) => one !== value) : [...list, value]
  }

  async function save() {
    setError(null)
    setSaving(true)
    try {
      if (rule) {
        // 값을 바꾸지 않았으면 values 를 싣지 않는다 — 서버는 안 보낸 값을 그대로 둔다.
        await viewRestrictionsApi.update(rule.id, {
          ...(rule.kind === 'row' && !sameValues(ruleValues, rule.values)
            ? { values: ruleValues }
            : {}),
          workspaces: chosen,
          note,
        })
      } else {
        await viewRestrictionsApi.create({
          type_slug: typeSlug,
          kind,
          key: kind === 'type' ? '' : key,
          values: ruleValues,
          workspaces: chosen,
          note,
        })
      }
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <EyeOff className="size-4" />
            {rule ? '열람 제한 수정' : '열람 제한 추가'}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          {error && <ErrorNotice error={error} />}

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="restriction-dialog-type">타입</Label>
              <select
                id="restriction-dialog-type"
                className={SELECT}
                value={typeSlug}
                disabled={rule !== null}
                onChange={(event) => {
                  setTypeSlug(event.target.value)
                  setKey('')
                  setValues([])
                }}
              >
                <option value="">선택하세요</option>
                {types.map((one) => (
                  <option key={one.slug} value={one.slug}>
                    {one.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="restriction-dialog-kind">가리는 것</Label>
              <select
                id="restriction-dialog-kind"
                className={SELECT}
                value={kind}
                disabled={rule !== null}
                onChange={(event) => {
                  setKind(event.target.value as ViewRestrictionKind)
                  setKey('')
                  setValues([])
                }}
              >
                {(Object.keys(KIND_LABELS) as ViewRestrictionKind[]).map((one) => (
                  <option key={one} value={one}>
                    {KIND_LABELS[one]}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {kind !== 'type' && (
            <div className="space-y-1.5">
              <Label htmlFor="restriction-dialog-key">칸</Label>
              <select
                id="restriction-dialog-key"
                className={SELECT}
                value={key}
                disabled={rule !== null || !type}
                onChange={(event) => {
                  setKey(event.target.value)
                  setValues([])
                }}
              >
                <option value="">선택하세요</option>
                {candidates.map((one) => (
                  <option
                    key={one.key}
                    value={one.key}
                    disabled={kind === 'field' && names.has(one.key)}
                  >
                    {one.label} ({one.key})
                    {kind === 'field' && names.has(one.key) ? ' — 이름에 쓰이는 칸' : ''}
                  </option>
                ))}
              </select>
              <p className="text-muted-foreground text-xs">
                {kind === 'row'
                  ? '글 · 선택 · 예/아니요 칸만 견줍니다.'
                  : '이름(이름 틀 · 앞머리 · 개정 칸)에 쓰이는 칸과 파일 · 문서 · 참조 칸은 가릴 수 없습니다 — 그 값은 다른 길로 보입니다.'}
              </p>
            </div>
          )}

          {kind === 'row' && property && (
            <div className="space-y-1.5">
              <Label htmlFor="restriction-dialog-values">이 값이면 가린다</Label>
              {choices ? (
                <div id="restriction-dialog-values" className="flex flex-wrap gap-3">
                  {choices.map((one) => (
                    <label key={one} className="flex items-center gap-1.5 text-sm">
                      <input
                        type="checkbox"
                        checked={values.includes(one)}
                        onChange={() => setValues((list) => toggle(list, one))}
                      />
                      {one === 'true' ? '예' : one === 'false' ? '아니요' : one}
                      {stale.includes(one) && (
                        <span className="text-muted-foreground text-xs">(지금 선택지에 없음)</span>
                      )}
                    </label>
                  ))}
                  {stale.length > 0 && (
                    <p className="text-muted-foreground w-full text-xs">
                      지금 선택지에 없는 값도 그 값이 남은 객체를 계속 가립니다 — 규칙에서
                      제외하려면 선택을 해제하세요.
                    </p>
                  )}
                </div>
              ) : (
                <Textarea
                  id="restriction-dialog-values"
                  rows={3}
                  value={typed}
                  placeholder="한 줄에 값 하나"
                  onChange={(event) => setTyped(event.target.value)}
                />
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <Label>볼 수 있는 부서</Label>
            <IdleChoiceNote chosen={chosen} workspaces={workspaces} />
            <div className="max-h-40 space-y-1 overflow-y-auto rounded-md border p-2">
              {workspaces.map((one) => (
                <label key={one.slug} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={chosen.includes(one.slug)}
                    onChange={() => setChosen((list) => toggle(list, one.slug))}
                  />
                  {one.name}
                  <span className="text-muted-foreground font-mono text-xs">{one.slug}</span>
                  <WorkspaceNote one={one} />
                </label>
              ))}
            </div>
            <p className="text-muted-foreground text-xs">
              선택한 부서의 구성원과 시스템 관리자만 봅니다.
            </p>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="restriction-dialog-note">까닭</Label>
            <Textarea
              id="restriction-dialog-note"
              rows={2}
              maxLength={300}
              value={note}
              placeholder="예: 구매 계약 단가"
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            취소
          </Button>
          <Button disabled={!ready || saving} onClick={() => void save()}>
            {rule ? '저장' : '추가'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
