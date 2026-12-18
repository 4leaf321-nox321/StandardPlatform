/**
 * 행동 정하기 · 수정(ADR 0121 2단계) — 이름 · 실행할 사람 · 실행할 수 있을 때 · 입력 · 효과 · 실행
 * 뒤 확인.
 *
 * 효과는 위에서 아래로 차례대로 하고, 전부 한 번에 저장되거나 하나도 저장되지 않는다. 저장할 때
 * 서버가 지금 정의(칸 · 관계 · 입력의 종류)에 비춰 보고, 맞지 않으면 그 까닭으로 거절한다 — 창은
 * 그 말을 그대로 보인다.
 */

import { Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'

import {
  EFFECT_LABELS,
  INPUT_TYPES,
  NOTIFY_LABELS,
  RUN_BY_LABELS,
  SOURCE_LABELS,
  actionApi,
} from '@/modules/actions/api'
import type {
  ActionEffect,
  ActionInput,
  Direction,
  EffectKind,
  InputType,
  NotifyTo,
  ObjectAction,
  RunBy,
  SetSource,
} from '@/modules/actions/api'
import { ConditionBar } from '@/modules/objects/ConditionBar'
import { PropertyFields } from '@/modules/objects/PropertyFields'
import { objectApi } from '@/modules/objects/api'
import type { Condition } from '@/modules/objects/api'
import { DATA_TYPE_LABELS } from '@/modules/ontology/PropertyEditDialog'
import type { ObjectType, PropertyDef, RelationType } from '@/modules/ontology/api'
import { ruleApi } from '@/modules/rules/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'

interface ActionEditDialogProps {
  typeSlug: string
  typeLabel: string
  properties: PropertyDef[]
  relationTypes: RelationType[]
  types: Pick<ObjectType, 'slug' | 'label' | 'kind_class'>[]
  /** 있는 행동을 수정할 때. */
  action?: ObjectAction
  onClose: () => void
  onSaved: () => void
}

const SELECT =
  'border-input bg-background h-9 min-w-0 rounded-md border px-2 text-sm disabled:opacity-50'

const STATUS = 'status'
const STATUS_OPTIONS = [
  { value: 'active', label: '사용' },
  { value: 'deprecated', label: '폐기' },
]
const DIRECTION_LABELS: Record<Direction, string> = {
  out: '이 객체 → 상대',
  in: '상대 → 이 객체',
}

/** 값을 정할 수 있는 칸 — 파일 · 문서 칸은 행동이 정하지 않는다. */
function settableOf(properties: PropertyDef[]): PropertyDef[] {
  return properties.filter((one) => one.data_type !== 'file' && one.data_type !== 'document')
}

/** 그 칸이 받는 값의 출처 — 상태는 정한 값만, 여러 값 칸은 비우기만, 필수 칸은 비우지 않는다. */
export function sourcesFor(field: string, definition: PropertyDef | undefined): SetSource[] {
  if (field === STATUS) return ['const']
  if (!definition) return ['const', 'input', 'clear']
  if (definition.multi) return ['clear']
  const out: SetSource[] = ['const', 'input']
  if (definition.data_type === 'date' || definition.data_type === 'datetime') out.push('today')
  if (!definition.required) out.push('clear')
  return out
}

/** 저장할 모양 — 효과의 종류가 쓰지 않는 칸은 보내지 않는다. */
export function sentEffect(one: ActionEffect): ActionEffect {
  if (one.kind === 'set') {
    return {
      kind: 'set',
      field: one.field,
      source: one.source,
      ...(one.source === 'const' ? { value: one.value ?? null } : {}),
      ...(one.source === 'input' ? { input: one.input ?? null } : {}),
    }
  }
  if (one.kind === 'link' || one.kind === 'unlink') {
    return {
      kind: one.kind,
      relation: one.relation,
      direction: one.direction ?? 'out',
      ...(one.input ? { input: one.input } : {}),
    }
  }
  return {
    kind: 'notify',
    to: one.to ?? 'managers',
    ...(one.via_relation
      ? { via_relation: one.via_relation, via_direction: one.via_direction ?? 'out' }
      : {}),
    ...(one.via_property ? { via_property: one.via_property } : {}),
    ...(one.note?.trim() ? { note: one.note.trim() } : {}),
  }
}

/** 입력의 저장할 모양 — 선택할 값은 쉼표로 나눠 적은 그대로 두었다가 여기서 다듬는다. */
export function sentInput(one: ActionInput): ActionInput {
  return {
    key: one.key.trim(),
    label: one.label.trim(),
    data_type: one.data_type,
    required: one.required,
    ...(one.data_type === 'enum'
      ? { enum_options: (one.enum_options ?? []).map((value) => value.trim()).filter(Boolean) }
      : {}),
    ...(one.data_type === 'object_ref' ? { ref_type_slug: one.ref_type_slug ?? null } : {}),
    ...(one.help?.trim() ? { help: one.help.trim() } : {}),
  }
}

export function ActionEditDialog({
  typeSlug,
  typeLabel,
  properties,
  relationTypes,
  types,
  action,
  onClose,
  onSaved,
}: ActionEditDialogProps) {
  const settable = settableOf(properties)
  const byKey = new Map(properties.map((one) => [one.key, one]))
  const relations = relationTypes.filter((one) => one.is_active && !one.managed_by)
  const pointers = properties.filter((one) => one.data_type === 'object_ref')
  const targets = types.filter((one) => one.kind_class !== 'system')

  function fresh(kind: EffectKind, inputs: ActionInput[]): ActionEffect {
    if (kind === 'set') {
      const first = settable[0]
      const field = first?.key ?? STATUS
      return { kind, field, source: sourcesFor(field, first)[0] }
    }
    if (kind === 'link' || kind === 'unlink') {
      const pick = inputs.find((one) => one.data_type === 'object_ref')
      return {
        kind,
        relation: relations[0]?.slug ?? '',
        direction: 'out',
        input: pick?.key ?? null,
      }
    }
    return { kind: 'notify', to: 'managers' }
  }

  const [key, setKey] = useState(action?.key ?? '')
  const [label, setLabel] = useState(action?.label ?? '')
  const [description, setDescription] = useState(action?.description ?? '')
  const [runBy, setRunBy] = useState<RunBy>(action?.run_by ?? 'editors')
  const [conditions, setConditions] = useState<Condition[]>(action?.conditions ?? [])
  const [inputs, setInputs] = useState<ActionInput[]>(action?.inputs ?? [])
  const [effects, setEffects] = useState<ActionEffect[]>(
    () => action?.effects ?? [fresh('set', [])],
  )
  const [checks, setChecks] = useState<Set<string>>(
    () => new Set((action?.check_rules ?? []).map((one) => one.id)),
  )
  const [active, setActive] = useState(action?.is_active ?? true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [deleting, setDeleting] = useState(false)
  const linked = useResource(() => objectApi.fields(typeSlug), [typeSlug])
  const rules = useResource(() => ruleApi.list(typeSlug), [typeSlug])

  function patchEffect(index: number, patch: Partial<ActionEffect>) {
    setEffects(effects.map((one, at) => (at === index ? { ...one, ...patch } : one)))
  }

  function patchInput(index: number, patch: Partial<ActionInput>) {
    setInputs(inputs.map((one, at) => (at === index ? { ...one, ...patch } : one)))
  }

  function toggleRule(id: string) {
    const next = new Set(checks)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setChecks(next)
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    const body = {
      label: label.trim(),
      description: description.trim(),
      run_by: runBy,
      conditions,
      inputs: inputs.map(sentInput),
      effects: effects.map(sentEffect),
      check_rule_ids: [...checks],
      is_active: active,
    }
    try {
      if (action) await actionApi.update(action.id, body)
      else await actionApi.create({ type_slug: typeSlug, key: key.trim(), ...body })
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!action) return
    setError(null)
    setBusy(true)
    try {
      await actionApi.remove(action.id)
      onSaved()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      setBusy(false)
    }
  }

  const refInputs = inputs.filter((one) => one.data_type === 'object_ref')
  const ruleRows = rules.data?.rules ?? []

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-4xl">
        <form className="space-y-5" onSubmit={submit}>
          <DialogHeader>
            <DialogTitle>
              {action ? `행동 수정 — ${typeLabel} · ${action.label}` : `행동 추가 — ${typeLabel}`}
            </DialogTitle>
            <DialogDescription>
              정해 둔 변경을 위에서부터 차례대로 하고, 전부 한 번에 저장되거나 하나도 저장되지
              않습니다. 실행하는 사람은 미리 보기로 무엇이 바뀌는지 본 뒤에 실행합니다.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="action-label">이름</Label>
              <Input
                id="action-label"
                value={label}
                maxLength={200}
                placeholder="예: 단종 처리"
                onChange={(event) => setLabel(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="action-key">키</Label>
              <Input
                id="action-key"
                value={key}
                maxLength={40}
                placeholder="예: discontinue"
                disabled={Boolean(action)}
                onChange={(event) => setKey(event.target.value)}
              />
              <p className="text-muted-foreground text-xs">
                영문 소문자로 시작하는 소문자 · 숫자 · _ — AI 와 상태 흐름이 이 키로 부릅니다. 만든
                뒤에는 수정하지 않습니다.
              </p>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="action-description">설명</Label>
            <Textarea
              id="action-description"
              rows={2}
              maxLength={2000}
              value={description}
              placeholder="언제 · 왜 실행하는지 — 실행 창과 AI 가 이 말을 보입니다."
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>

          <fieldset className="space-y-1 text-sm">
            <legend className="font-medium">실행할 사람</legend>
            <div className="flex flex-wrap gap-4">
              {(Object.keys(RUN_BY_LABELS) as RunBy[]).map((one) => (
                <label key={one} className="flex cursor-pointer items-center gap-1.5">
                  <input
                    type="radio"
                    name="action-run-by"
                    checked={runBy === one}
                    onChange={() => setRunBy(one)}
                  />
                  {RUN_BY_LABELS[one]}
                </label>
              ))}
            </div>
          </fieldset>

          <section className="space-y-1.5">
            <span className="text-sm font-medium">실행할 수 있을 때</span>
            <ConditionBar
              defs={properties}
              linked={linked.data ?? undefined}
              conditions={conditions}
              addLabel="조건 추가"
              onChange={setConditions}
            />
            <p className="text-muted-foreground text-xs">
              목록의 조건과 같습니다. 비우면 언제나 실행할 수 있습니다.
            </p>
          </section>

          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium">입력 {inputs.length > 0 && inputs.length}</span>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  setInputs([...inputs, { key: '', label: '', data_type: 'text', required: false }])
                }
              >
                <Plus className="size-4" />
                입력 추가
              </Button>
            </div>
            {inputs.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                실행할 때 사람이 적는 값 — 예: 대체 제품(객체 선택) · 사유(글). 효과가 이 값을
                씁니다.
              </p>
            ) : (
              <ul className="space-y-2">
                {inputs.map((one, index) => (
                  <li key={index} className="flex flex-wrap items-center gap-2">
                    <Input
                      aria-label={`입력 ${index + 1} 키`}
                      className="w-36"
                      placeholder="키(영문)"
                      value={one.key}
                      onChange={(event) => patchInput(index, { key: event.target.value })}
                    />
                    <Input
                      aria-label={`입력 ${index + 1} 이름`}
                      className="w-40"
                      placeholder="이름"
                      value={one.label}
                      onChange={(event) => patchInput(index, { label: event.target.value })}
                    />
                    <select
                      aria-label={`입력 ${index + 1} 종류`}
                      className={SELECT}
                      value={one.data_type}
                      onChange={(event) =>
                        patchInput(index, { data_type: event.target.value as InputType })
                      }
                    >
                      {INPUT_TYPES.map((type) => (
                        <option key={type} value={type}>
                          {DATA_TYPE_LABELS[type]}
                        </option>
                      ))}
                    </select>
                    {one.data_type === 'enum' && (
                      <Input
                        aria-label={`입력 ${index + 1} 선택할 값`}
                        className="w-56"
                        placeholder="선택할 값(쉼표로 구분)"
                        value={(one.enum_options ?? []).join(',')}
                        onChange={(event) =>
                          patchInput(index, { enum_options: event.target.value.split(',') })
                        }
                      />
                    )}
                    {one.data_type === 'object_ref' && (
                      <select
                        aria-label={`입력 ${index + 1} 가리키는 타입`}
                        className={SELECT}
                        value={one.ref_type_slug ?? ''}
                        onChange={(event) =>
                          patchInput(index, { ref_type_slug: event.target.value || null })
                        }
                      >
                        <option value="">가리키는 타입 선택</option>
                        {targets.map((type) => (
                          <option key={type.slug} value={type.slug}>
                            {type.label}
                          </option>
                        ))}
                      </select>
                    )}
                    <label className="flex items-center gap-1 text-sm">
                      <input
                        type="checkbox"
                        className="size-4"
                        checked={one.required}
                        onChange={(event) => patchInput(index, { required: event.target.checked })}
                      />
                      필수
                    </label>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      aria-label={`입력 ${index + 1} 삭제`}
                      onClick={() => setInputs(inputs.filter((_, at) => at !== index))}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium">효과 {effects.length}</span>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setEffects([...effects, fresh('set', inputs)])}
              >
                <Plus className="size-4" />
                효과 추가
              </Button>
            </div>
            <ol className="space-y-2">
              {effects.map((one, index) => {
                const definition = one.field ? byKey.get(one.field) : undefined
                const sources = sourcesFor(one.field ?? '', definition)
                const via = one.via_relation ? 'relation' : one.via_property ? 'property' : ''
                return (
                  <li key={index} className="space-y-2 rounded-md border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-muted-foreground w-5 text-xs">{index + 1}</span>
                      <select
                        aria-label={`효과 ${index + 1} 종류`}
                        className={SELECT}
                        value={one.kind}
                        onChange={(event) => {
                          const next = [...effects]
                          next[index] = fresh(event.target.value as EffectKind, inputs)
                          setEffects(next)
                        }}
                      >
                        {(Object.keys(EFFECT_LABELS) as EffectKind[]).map((kind) => (
                          <option key={kind} value={kind}>
                            {EFFECT_LABELS[kind]}
                          </option>
                        ))}
                      </select>

                      {one.kind === 'set' && (
                        <>
                          <select
                            aria-label={`효과 ${index + 1} 칸`}
                            className={SELECT}
                            value={one.field ?? ''}
                            onChange={(event) => {
                              const field = event.target.value
                              patchEffect(index, {
                                field,
                                source: sourcesFor(field, byKey.get(field))[0],
                                value: undefined,
                                input: null,
                              })
                            }}
                          >
                            <option value={STATUS}>상태</option>
                            {settable.map((property) => (
                              <option key={property.key} value={property.key}>
                                {property.label}
                              </option>
                            ))}
                          </select>
                          <span className="text-muted-foreground text-sm">=</span>
                          <select
                            aria-label={`효과 ${index + 1} 값의 출처`}
                            className={SELECT}
                            value={one.source ?? sources[0]}
                            onChange={(event) =>
                              patchEffect(index, {
                                source: event.target.value as SetSource,
                                value: undefined,
                                input: null,
                              })
                            }
                          >
                            {sources.map((source) => (
                              <option key={source} value={source}>
                                {source === 'today' && definition?.data_type === 'datetime'
                                  ? '지금'
                                  : SOURCE_LABELS[source]}
                              </option>
                            ))}
                          </select>
                          {one.source === 'input' && (
                            <select
                              aria-label={`효과 ${index + 1} 입력`}
                              className={SELECT}
                              value={one.input ?? ''}
                              onChange={(event) =>
                                patchEffect(index, { input: event.target.value || null })
                              }
                            >
                              <option value="">입력 선택</option>
                              {inputs.map((input) => (
                                <option key={input.key} value={input.key}>
                                  {input.label || input.key}
                                </option>
                              ))}
                            </select>
                          )}
                          {one.source === 'const' && one.field === STATUS && (
                            <select
                              aria-label={`효과 ${index + 1} 상태`}
                              className={SELECT}
                              value={typeof one.value === 'string' ? one.value : ''}
                              onChange={(event) =>
                                patchEffect(index, { value: event.target.value || undefined })
                              }
                            >
                              <option value="">값 선택</option>
                              {STATUS_OPTIONS.map((status) => (
                                <option key={status.value} value={status.value}>
                                  {status.label}
                                </option>
                              ))}
                            </select>
                          )}
                        </>
                      )}

                      {(one.kind === 'link' || one.kind === 'unlink') && (
                        <>
                          <select
                            aria-label={`효과 ${index + 1} 관계`}
                            className={SELECT}
                            value={one.relation ?? ''}
                            onChange={(event) =>
                              patchEffect(index, { relation: event.target.value })
                            }
                          >
                            <option value="">관계 선택</option>
                            {relations.map((relation) => (
                              <option key={relation.slug} value={relation.slug}>
                                {relation.label}
                              </option>
                            ))}
                          </select>
                          <select
                            aria-label={`효과 ${index + 1} 방향`}
                            className={SELECT}
                            value={one.direction ?? 'out'}
                            onChange={(event) =>
                              patchEffect(index, { direction: event.target.value as Direction })
                            }
                          >
                            {(Object.keys(DIRECTION_LABELS) as Direction[]).map((direction) => (
                              <option key={direction} value={direction}>
                                {DIRECTION_LABELS[direction]}
                              </option>
                            ))}
                          </select>
                          <select
                            aria-label={`효과 ${index + 1} 상대`}
                            className={SELECT}
                            value={one.input ?? ''}
                            onChange={(event) =>
                              patchEffect(index, { input: event.target.value || null })
                            }
                          >
                            <option value="">
                              {one.kind === 'unlink' ? '이 관계 전부' : '상대 입력 선택'}
                            </option>
                            {refInputs.map((input) => (
                              <option key={input.key} value={input.key}>
                                입력 「{input.label || input.key}」
                              </option>
                            ))}
                          </select>
                        </>
                      )}

                      {one.kind === 'notify' && (
                        <>
                          <select
                            aria-label={`효과 ${index + 1} 받는 사람`}
                            className={SELECT}
                            value={one.to ?? 'managers'}
                            onChange={(event) =>
                              patchEffect(index, { to: event.target.value as NotifyTo })
                            }
                          >
                            {(Object.keys(NOTIFY_LABELS) as NotifyTo[]).map((to) => (
                              <option key={to} value={to}>
                                {NOTIFY_LABELS[to]}
                              </option>
                            ))}
                          </select>
                          <select
                            aria-label={`효과 ${index + 1} 어느 객체의`}
                            className={SELECT}
                            value={via}
                            onChange={(event) => {
                              const next = event.target.value
                              patchEffect(index, {
                                via_relation:
                                  next === 'relation' ? (relationTypes[0]?.slug ?? null) : null,
                                via_direction: 'out',
                                via_property:
                                  next === 'property' ? (pointers[0]?.key ?? null) : null,
                              })
                            }}
                          >
                            <option value="">이 객체의</option>
                            <option value="relation">관계로 이어진 객체의</option>
                            {pointers.length > 0 && (
                              <option value="property">참조 칸이 가리키는 객체의</option>
                            )}
                          </select>
                          {via === 'relation' && (
                            <>
                              <select
                                aria-label={`효과 ${index + 1} 잇는 관계`}
                                className={SELECT}
                                value={one.via_relation ?? ''}
                                onChange={(event) =>
                                  patchEffect(index, { via_relation: event.target.value })
                                }
                              >
                                {relationTypes.map((relation) => (
                                  <option key={relation.slug} value={relation.slug}>
                                    {relation.label}
                                  </option>
                                ))}
                              </select>
                              <select
                                aria-label={`효과 ${index + 1} 잇는 방향`}
                                className={SELECT}
                                value={one.via_direction ?? 'out'}
                                onChange={(event) =>
                                  patchEffect(index, {
                                    via_direction: event.target.value as Direction,
                                  })
                                }
                              >
                                {(Object.keys(DIRECTION_LABELS) as Direction[]).map((direction) => (
                                  <option key={direction} value={direction}>
                                    {DIRECTION_LABELS[direction]}
                                  </option>
                                ))}
                              </select>
                            </>
                          )}
                          {via === 'property' && (
                            <select
                              aria-label={`효과 ${index + 1} 참조 칸`}
                              className={SELECT}
                              value={one.via_property ?? ''}
                              onChange={(event) =>
                                patchEffect(index, { via_property: event.target.value })
                              }
                            >
                              {pointers.map((property) => (
                                <option key={property.key} value={property.key}>
                                  {property.label}
                                </option>
                              ))}
                            </select>
                          )}
                        </>
                      )}

                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="ml-auto"
                        aria-label={`효과 ${index + 1} 삭제`}
                        disabled={effects.length === 1}
                        onClick={() => setEffects(effects.filter((_, at) => at !== index))}
                      >
                        <Trash2 className="size-4" />
                      </Button>
                    </div>
                    {one.kind === 'set' &&
                      one.source === 'const' &&
                      one.field !== STATUS &&
                      definition && (
                        <PropertyFields
                          defs={[{ ...definition, required: false, section: '', help: '' }]}
                          values={{ [definition.key]: one.value }}
                          onChange={(next) => patchEffect(index, { value: next[definition.key] })}
                        />
                      )}
                    {one.kind === 'notify' && (
                      <Input
                        aria-label={`효과 ${index + 1} 덧붙일 말`}
                        maxLength={300}
                        placeholder="알림에 덧붙일 말(선택) — 예: 대체 제품으로 바꿔 주세요."
                        value={one.note ?? ''}
                        onChange={(event) => patchEffect(index, { note: event.target.value })}
                      />
                    )}
                  </li>
                )
              })}
            </ol>
            <p className="text-muted-foreground text-xs">
              알림은 그 객체를 볼 수 있는 사람에게만 가고, 실행한 사람에게는 가지 않습니다. 이
              객체를 지켜보는 사람은 행동마다 알림 하나를 받습니다.
            </p>
          </section>

          <section className="space-y-1.5">
            <span className="text-sm font-medium">실행 뒤 확인</span>
            {ruleRows.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                이 타입의 데이터 규칙이 없습니다. 데이터 규칙을 두면, 실행한 뒤 이 객체가 그 규칙에
                맞지 않게 될 때 실행하지 않게 할 수 있습니다.
              </p>
            ) : (
              <>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
                  {ruleRows.map((rule) => (
                    <label key={rule.id} className="flex cursor-pointer items-center gap-1.5">
                      <input
                        type="checkbox"
                        className="size-4"
                        checked={checks.has(rule.id)}
                        onChange={() => toggleRule(rule.id)}
                      />
                      {rule.name}
                      {!rule.is_active && (
                        <span className="text-muted-foreground text-xs">(비활성화)</span>
                      )}
                    </label>
                  ))}
                </div>
                <p className="text-muted-foreground text-xs">
                  실행한 뒤 이 객체가 선택한 규칙에 맞지 않게 되면 실행하지 않고 전부 되돌립니다.
                </p>
              </>
            )}
          </section>

          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="size-4"
              checked={active}
              onChange={(event) => setActive(event.target.checked)}
            />
            활성화 — 해제하면 객체 상세에 표시되지 않고 실행할 수 없습니다.
          </label>

          {error && <ErrorNotice error={error} />}

          {deleting && (
            <div className="border-destructive/40 space-y-2 rounded-md border p-3 text-sm">
              <p>
                이 행동을 삭제합니다. 실행 기록은 남습니다. 상태 흐름에서 이 행동으로만 가던 걸음은
                어느 길로나 갈 수 있는 걸음이 됩니다. 객체의 값은 그대로입니다.
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setDeleting(false)}
                  disabled={busy}
                >
                  취소
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={remove}
                  disabled={busy}
                >
                  삭제
                </Button>
              </div>
            </div>
          )}

          <DialogFooter className="gap-2 sm:justify-between">
            <div>
              {action && !deleting && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setDeleting(true)}
                  disabled={busy}
                >
                  삭제…
                </Button>
              )}
            </div>
            <div className="flex gap-2">
              <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
                취소
              </Button>
              <Button type="submit" disabled={busy || !label.trim() || (!action && !key.trim())}>
                저장
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
