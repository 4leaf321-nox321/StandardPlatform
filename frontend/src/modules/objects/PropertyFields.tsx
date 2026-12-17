/**
 * 속성 정의를 폼으로 그린다 — **정의가 곧 화면이다.**
 *
 * `shared/` 에 두지 않는 이유: 객체를 찾아 주는 picker 가 `modules/objects/api` 를
 * 부른다. `shared/` 에 두면 shared -> 모듈 방향이 거꾸로 서고, 그것은 백엔드에서
 * 금지한 그 방향이다.
 *
 * 관계 속성(2단계)도 같은 정의 모양(`property_defs`)을 쓰므로 이 컴포넌트를 그대로
 * 다시 쓴다. **두 벌로 만들면 위젯이 갈리고, 갈린 것은 한쪽만 고쳐진다.**
 */

import { useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight, Paperclip, Plus, X } from 'lucide-react'

import type { DataType, PropertyDef, SectionView } from '@/modules/ontology/api'
import { useObjectOptions } from '@/modules/objects/useObjectOptions'
import { SearchablePicker } from '@/shared/components/SearchablePicker'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'
import { Textarea } from '@/shared/components/ui/textarea'
import { toDatetimeLocal } from '@/shared/lib/datetime'
import { cn } from '@/shared/lib/utils'

/** 고를 것이 이보다 많으면 통째로 펼치지 않는다 — 눈으로 찾는 일은 실패한다. */
const PICKER_THRESHOLD = 20

export type PropertyValues = Record<string, unknown>

/** 파일 속성마다 고른 파일 — 생성 화면이 들고 있다가 객체를 만든 뒤 업로드한다. */
export type PickedFiles = Record<string, File[]>

interface Props {
  defs: PropertyDef[]
  values: PropertyValues
  onChange: (values: PropertyValues) => void
  disabled?: boolean
  /**
   * 파일 속성에서 고른 파일 — **생성 화면만** 준다(저장할 때 객체를 만든 뒤 업로드한다,
   * 2026-10-08). 안 주면 파일 칸에는 「저장한 뒤 상세 화면에서」 안내만 선다.
   */
  files?: { picked: PickedFiles; onChange: (key: string, files: File[]) => void }
  /**
   * 묶음의 순서와 모양(`form_view`). 안 주면 한 덩어리로 선다.
   *
   * **속성이 40개인 폼이 일렬로 서면 사람은 그 폼을 안 채운다.**
   */
  view?: SectionView
  /**
   * 칸 아래의 한 줄 — 속성 키마다. 상태 흐름(ADR 0121)이 「지금 「시험」 에서 갈 수 있는 값: …」 을
   * 싣는다. 도움말(`help`) 아래에 선다.
   */
  hints?: Record<string, string>
}

/** 값 하나짜리 입력. 종류마다 위젯이 다르다. */
function OneValue({
  def,
  value,
  onChange,
  disabled,
}: {
  def: PropertyDef
  value: unknown
  onChange: (next: unknown) => void
  disabled?: boolean
}) {
  if (def.data_type === 'bool') {
    return (
      <input
        type="checkbox"
        className="size-4"
        checked={value === true}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
    )
  }

  if (def.data_type === 'number') {
    return (
      <Input
        type="number"
        // **정의가 정한 범위를 브라우저도 안다.** 서버가 최종 판정을 하지만,
        // 여기서 막으면 거절당하고 나서 무엇을 고칠지 찾을 일이 없다.
        min={def.min_value ?? undefined}
        max={def.max_value ?? undefined}
        step={def.decimals != null ? 10 ** -def.decimals : undefined}
        value={value === undefined || value === null ? '' : String(value)}
        disabled={disabled}
        // **빈 칸은 값이 없는 것이지 0 이 아니다.** 0 으로 바꿔 두면 「안 적었다」 와
        // 「0 이라고 적었다」 가 구별되지 않는다.
        onChange={(event) =>
          onChange(event.target.value === '' ? null : Number(event.target.value))
        }
      />
    )
  }

  if (def.data_type === 'text_long') {
    return (
      <Textarea
        rows={4}
        value={typeof value === 'string' ? value : ''}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    )
  }

  if (def.data_type === 'url') {
    return (
      <Input
        type="url"
        placeholder="https://"
        value={typeof value === 'string' ? value : ''}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    )
  }

  if (def.data_type === 'datetime') {
    // 가져오기로 들어온 값(공백 · 오프셋 · 소수 초)은 입력 칸이 못 읽어 빈칸으로 보였다 — 맞춰
    // 보이고, 그래도 못 읽으면 **원값을 적어 두고 손대기 전까지 그대로 둔다**(2026-10-08).
    const raw = typeof value === 'string' ? value : ''
    const shown = toDatetimeLocal(raw)
    return (
      <div className="space-y-1">
        <Input
          type="datetime-local"
          step={shown && shown.length > 16 ? 1 : undefined}
          value={shown ?? ''}
          title={raw || undefined}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value || null)}
        />
        {shown === null && (
          <p className="text-muted-foreground text-xs">
            저장된 값 <span className="font-mono">{raw}</span> 은 이 칸이 읽을 수 없는 모양이라
            그대로 둡니다 — 바꾸려면 새로 입력하세요.
          </p>
        )}
      </div>
    )
  }

  if (def.data_type === 'date') {
    return (
      <Input
        type="date"
        value={typeof value === 'string' ? value : ''}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value || null)}
      />
    )
  }

  if (def.data_type === 'enum') {
    const options = def.enum_options ?? []
    if (options.length > PICKER_THRESHOLD) {
      return (
        <SearchablePicker
          options={options.map((option) => ({ value: option, label: option }))}
          value={typeof value === 'string' ? value : null}
          onChange={onChange}
        />
      )
    }
    return (
      <Select
        value={typeof value === 'string' ? value : ''}
        onValueChange={onChange}
        disabled={disabled}
      >
        <SelectTrigger>
          <SelectValue placeholder="선택하세요" />
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option} value={option}>
              {option}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    )
  }

  if (def.data_type === 'object_ref') {
    return (
      <ObjectRefPicker
        typeSlug={def.ref_type_slug}
        value={typeof value === 'string' ? value : null}
        onChange={onChange}
      />
    )
  }

  return (
    <Input
      value={typeof value === 'string' ? value : ''}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

/**
 * 객체를 고르는 picker.
 *
 * **치는 길과 훑는 길을 함께 낸다** — 이름의 일부를 알 때와 무엇이 있는지 모를 때가
 * 둘 다 있다. 후보는 **서버가 찾는다**(`useObjectOptions`) — 처음 200개만 받아 화면에서
 * 거르면 201번째부터 없는 것으로 보이고, 못 찾은 사람은 새로 만든다.
 */
export function ObjectRefPicker({
  typeSlug,
  value,
  onChange,
}: {
  typeSlug: string | null
  value: string | null
  onChange: (next: string) => void
}) {
  const sources = useMemo(() => (typeSlug ? [{ slug: typeSlug }] : []), [typeSlug])
  const found = useObjectOptions(sources, { value })

  if (!typeSlug) {
    return (
      <p className="text-muted-foreground text-sm">
        가리킬 타입이 정해져 있지 않습니다. 속성 정의에서 대상 타입을 선택하세요.
      </p>
    )
  }
  if (found.failed) {
    return <p className="text-destructive text-sm">고를 것을 불러오지 못했습니다.</p>
  }

  return (
    <SearchablePicker
      options={found.options}
      pinned={found.pinned}
      total={found.total}
      loading={found.loading}
      onQueryChange={found.setQuery}
      value={value}
      onChange={onChange}
      placeholder="객체를 선택하세요"
      searchPlaceholder="이름·식별자로 검색"
      emptyText="맞는 객체가 없습니다"
    />
  )
}

/** 여러 값을 받는 속성. 줄을 더하고 지운다. */
function ManyValues({
  def,
  values,
  onChange,
  disabled,
}: {
  def: PropertyDef
  values: unknown[]
  onChange: (next: unknown[]) => void
  disabled?: boolean
}) {
  return (
    <div className="space-y-2">
      {values.map((item, index) => (
        <div key={index} className="flex items-center gap-2">
          <div className="flex-1">
            <OneValue
              def={def}
              value={item}
              disabled={disabled}
              onChange={(next) => {
                const copy = [...values]
                copy[index] = next
                onChange(copy)
              }}
            />
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={disabled}
            aria-label={`${def.label} ${index + 1}번째 삭제`}
            onClick={() => onChange(values.filter((_, at) => at !== index))}
          >
            <X className="size-4" />
          </Button>
        </div>
      ))}
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => onChange([...values, def.data_type === 'bool' ? false : ''])}
      >
        <Plus className="mr-1 size-3.5" />
        추가
      </Button>
    </div>
  )
}

/**
 * 정의를 묶음으로 나눈다.
 *
 * 뷰가 적어 둔 순서를 먼저 쓰고, **거기 없는 묶음은 뒤에 붙인다** — 새 속성을
 * 만들었는데 뷰를 안 고쳤다고 그 속성이 화면에서 사라지면, 만든 사람은 저장이
 * 안 된 줄 안다.
 */
export function groupBySection(
  defs: PropertyDef[],
  view?: SectionView,
): {
  name: string
  columns: number
  /**
   * 열 수를 뷰가 정하지 않았다 — 폼은 1열로 두고, 상세(읽기)는 폭에 맞춰 2 · 3열로 편다.
   * 상세를 1열로 두면 칸 열일곱이 「이름 / 값」 으로 한 화면을 다 채운다(2026-11-05).
   */
  auto: boolean
  collapsed: boolean
  defs: PropertyDef[]
}[] {
  const byName = new Map<string, PropertyDef[]>()
  for (const def of defs) {
    const name = def.section || ''
    byName.set(name, [...(byName.get(name) ?? []), def])
  }

  const ordered: string[] = []
  // 묶음 없는 것들이 맨 위에 선다 — 대개 이름·식별자 같은 기본 칸이다.
  if (byName.has('')) ordered.push('')
  for (const one of view?.sections ?? []) {
    if (byName.has(one.name) && !ordered.includes(one.name)) ordered.push(one.name)
  }
  for (const name of byName.keys()) {
    if (!ordered.includes(name)) ordered.push(name)
  }

  return ordered.map((name) => {
    const spec = view?.sections?.find((one) => one.name === name)
    return {
      name,
      columns: spec?.columns ?? 1,
      auto: spec?.columns === undefined,
      collapsed: spec?.collapsed ?? false,
      defs: byName.get(name) ?? [],
    }
  })
}

/** 사진만 받는 칸에서 고르는 창이 보일 것 — 서버가 열어 보고 최종 판정한다. */
const IMAGE_ACCEPT = 'image/png,image/jpeg,image/gif,image/webp'

/**
 * 파일 칸에서 파일 고르기 — 고르기만 하고 올리지 않는다. 객체가 아직 없어서(첨부는 객체 id 에
 * 매달린다) 생성 화면이 객체를 만든 **뒤에** 같은 업로드 API 로 올린다.
 */
function FilePick({
  def,
  picked,
  onChange,
  disabled,
}: {
  def: PropertyDef
  picked: File[]
  onChange: (next: File[]) => void
  disabled?: boolean
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const imageOnly = def.accept === 'image'
  return (
    <div className="space-y-1.5">
      <input
        ref={inputRef}
        id={`prop-${def.key}`}
        type="file"
        multiple
        hidden
        accept={imageOnly ? IMAGE_ACCEPT : undefined}
        onChange={(event) => {
          const more = Array.from(event.target.files ?? [])
          // **값을 비운다** — 안 비우면 같은 파일을 다시 고를 때 change 가 안 난다.
          event.target.value = ''
          onChange([...picked, ...more])
        }}
      />
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => inputRef.current?.click()}
      >
        <Paperclip className="size-4" />
        {imageOnly ? '사진 선택' : '파일 선택'}
      </Button>
      {picked.length > 0 && (
        <ul className="space-y-1 text-sm">
          {picked.map((file, index) => (
            <li key={`${file.name}-${index}`} className="flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate">{file.name}</span>
              <span className="text-muted-foreground shrink-0 text-xs tabular-nums">
                {Math.max(1, Math.round(file.size / 1024)).toLocaleString()}KB
              </span>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7"
                aria-label={`${file.name} 선택 해제`}
                disabled={disabled}
                onClick={() => onChange(picked.filter((_, at) => at !== index))}
              >
                <X className="size-3.5" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <p className="text-muted-foreground text-xs">
        저장하면 객체를 만든 뒤 업로드합니다
        {imageOnly ? ' — 사진(PNG · JPEG · GIF · WebP)만 업로드할 수 있습니다.' : '.'}
      </p>
    </div>
  )
}

export function PropertyFields({ defs, values, onChange, disabled, view, files, hints }: Props) {
  if (defs.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        이 타입에는 아직 속성이 없습니다. 온톨로지 관리에서 정의하면 여기에 칸이 생깁니다.
      </p>
    )
  }

  function set(key: string, next: unknown) {
    onChange({ ...values, [key]: next })
  }

  const groups = groupBySection(defs, view)

  return (
    <div className="space-y-5">
      {groups.map((group) => (
        <Section key={group.name || '__none__'} group={group}>
          <div
            className={
              group.columns === 3
                ? 'grid gap-4 sm:grid-cols-3'
                : group.columns === 2
                  ? 'grid gap-4 sm:grid-cols-2'
                  : 'space-y-4'
            }
          >
            {group.defs.map((def) => (
              <div key={def.key} className="space-y-1.5">
                <Label htmlFor={`prop-${def.key}`}>
                  {def.label}
                  {def.unit && <span className="text-muted-foreground ml-1">({def.unit})</span>}
                  {def.required && <span className="text-destructive ml-1">*</span>}
                </Label>

                {def.data_type === 'document' ? (
                  /* 문서는 판과 함께 따로 담긴다(ADR 0053) — 상세의 문서 칸에서 작성한다. */
                  <p className="text-muted-foreground text-sm">
                    저장한 뒤 상세 화면의 「{def.label}」 에서 작성합니다.
                  </p>
                ) : def.data_type === 'file' ? (
                  files ? (
                    /* 생성 화면 — 골라 두면 객체를 만든 뒤 올린다. */
                    <FilePick
                      def={def}
                      picked={files.picked[def.key] ?? []}
                      onChange={(next) => files.onChange(def.key, next)}
                      disabled={disabled}
                    />
                  ) : (
                    /* **첨부는 객체에 붙는다.** 파일 칸은 상세의 첨부 패널이 맡는다 — 빈 칸을
                     놓아 두면 「올렸는데 안 붙었다」 가 되므로 무엇을 해야 하는지 적는다. */
                    <p className="text-muted-foreground text-sm">
                      저장한 뒤 상세 화면에서 파일을 업로드합니다.
                    </p>
                  )
                ) : def.multi ? (
                  <ManyValues
                    def={def}
                    values={Array.isArray(values[def.key]) ? (values[def.key] as unknown[]) : []}
                    onChange={(next) => set(def.key, next)}
                    disabled={disabled}
                  />
                ) : (
                  <OneValue
                    def={def}
                    value={values[def.key]}
                    onChange={(next) => set(def.key, next)}
                    disabled={disabled}
                  />
                )}

                {def.help && <p className="text-muted-foreground text-xs">{def.help}</p>}
                {hints?.[def.key] && (
                  <p className="text-muted-foreground text-xs">{hints[def.key]}</p>
                )}
              </div>
            ))}
          </div>
        </Section>
      ))}
    </div>
  )
}

/** 묶음 하나. 이름이 없으면 제목 없이 칸만 선다 — **한 덩어리에 제목을 달면
 *  「여기 여럿이 있다」 로 읽힌다.** */
function Section({
  group,
  children,
}: {
  group: { name: string; collapsed: boolean }
  children: ReactNode
}) {
  const [open, setOpen] = useState(!group.collapsed)
  if (!group.name) return <>{children}</>

  return (
    <div className="space-y-2">
      <button
        type="button"
        className="text-muted-foreground hover:text-foreground flex items-center gap-1 text-xs font-medium"
        onClick={() => setOpen((now) => !now)}
      >
        <ChevronRight className={cn('size-3.5 transition-transform', open && 'rotate-90')} />
        {group.name}
      </button>
      {open && children}
    </div>
  )
}

/**
 * 보기 전용 — 값 하나를 사람이 읽는 말로.
 *
 * `refLabels` 는 서버가 실어 준 「id -> 이름」 이다. **없으면 UUID 가 그대로
 * 보이는데, 그 칸은 아무것도 말해 주지 못한다.**
 */
export function propertyText(
  def: PropertyDef,
  value: unknown,
  refLabels: Record<string, string> = {},
): string {
  if (value === undefined || value === null || value === '') return '—'
  if (Array.isArray(value)) {
    return value.length === 0
      ? '—'
      : value.map((item) => oneText(def.data_type, item, refLabels)).join(', ')
  }
  return oneText(def.data_type, value, refLabels)
}

function oneText(kind: DataType, value: unknown, refLabels: Record<string, string>): string {
  if (kind === 'bool') return value === true ? '예' : '아니오'
  if (kind === 'object_ref' && typeof value === 'string') {
    // **못 찾으면 「지워진 객체」 라고 말한다.** id 를 그대로 두면 사람은 그것이
    // 값인 줄 알고, 없어진 것인지 원래 그런 것인지 구별할 수 없다.
    return refLabels[value] ?? '(찾을 수 없는 객체)'
  }
  return String(value)
}
