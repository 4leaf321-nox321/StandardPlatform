/**
 * 관계 종류 하나 — 생성과 수정을 같은 창이 한다.
 *
 * **여기서 정하는 것이 관계의 의미다.** 코드에 암묵이면 화면도 MCP 도 그 뜻을
 * 알 방법이 없다 — 어느 쪽으로 읽는지, 재귀로 펼치는지, 무엇과 무엇을 이을 수
 * 있는지를 데이터가 들고 있어야 한다.
 *
 * 끝에는 **인터페이스**도 고른다(ADR 0006) — 「설비를 교정함」 이면 설비를 구현한 타입 전부가
 * 도착점이 되고, 구현 타입이 늘어도 이 관계 종류는 안 고친다.
 *
 * **수량 칸**(ADR 0040)은 이 종류의 숫자 관계 속성 하나를 「관계 하나에 몇 개」 로 읽게 한다 — BOM
 * 전개가 그 값을 경로 따라 곱한다. 관계 속성은 정의 가져오기로만 생기므로 새로 만드는 창에는 고를
 * 것이 없다.
 *
 * **계보 관계**(ADR 0041)는 어느 끝이 원천인가를 정한다 — 「무엇에서 만들어졌나」. 방향이 있어야
 * 끝을 가를 수 있으므로 방향 없는 종류에서는 고르지 못한다(서버도 거절한다, ONTOLOGY-0097).
 */

import { useState } from 'react'

import { ontologyApi } from '@/modules/ontology/api'
import type {
  Cardinality,
  LineageSource,
  ObjectInterface,
  ObjectType,
  PropertyDef,
  RelationType,
} from '@/modules/ontology/api'
import { endLabel } from '@/modules/ontology/interfaces'
import { RenameDialog } from '@/modules/ontology/RenameDialog'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'

export const CARDINALITY_LABELS: Record<Cardinality, string> = {
  one_to_one: '1 : 1',
  one_to_many: '1 : N',
  many_to_one: 'N : 1',
  many_to_many: 'N : N',
}

/** 「수량 칸 없음」. 빈 문자열을 쓸 수 없다 — Select 가 그것을 「고른 것 없음」 으로 본다. */
const NO_QUANTITY = '__none__'

/** 「계보 관계가 아님」 — 빈 문자열은 Select 가 「고른 것 없음」 으로 본다. */
const NO_LINEAGE = '__none__'

/** 수량 칸이 될 수 있는 관계 속성 — **숫자이고 값이 하나인 것만**(서버 검사와 같다, ONTOLOGY-0096). */
function quantityCandidates(properties: PropertyDef[] | undefined): PropertyDef[] {
  return (properties ?? []).filter((one) => one.data_type === 'number' && !one.multi)
}

const CARDINALITY_HINTS: Record<Cardinality, string> = {
  one_to_one: '양쪽 다 하나씩. 이미 맺힌 것이 있으면 새로 못 맺습니다.',
  one_to_many: '출발 하나가 여럿을 가집니다 — 어셈블리 → 부품.',
  many_to_one: '여럿이 하나를 가리킵니다 — 부품 → 공급사.',
  many_to_many: '제약 없음.',
}

interface Props {
  relation?: RelationType | null
  types: ObjectType[]
  /** 끝으로 고를 수 있는 인터페이스. */
  interfaces?: ObjectInterface[]
  onClose: () => void
  onChanged: () => void
}

export function RelationTypeEditDialog({
  relation,
  types,
  interfaces = [],
  onClose,
  onChanged,
}: Props) {
  const editing = Boolean(relation)

  const [slug, setSlug] = useState(relation?.slug ?? '')
  const [label, setLabel] = useState(relation?.label ?? '')
  const [inverseLabel, setInverseLabel] = useState(relation?.inverse_label ?? '')
  const [description, setDescription] = useState(relation?.description ?? '')
  const [directed, setDirected] = useState(relation?.directed ?? true)
  const [transitive, setTransitive] = useState(relation?.transitive ?? false)
  const [acyclic, setAcyclic] = useState(relation?.acyclic ?? false)
  const [effectivity, setEffectivity] = useState(relation?.effectivity ?? false)
  const [quantityKey, setQuantityKey] = useState(relation?.quantity_key ?? '')
  const [lineageSource, setLineageSource] = useState<LineageSource>(relation?.lineage_source ?? '')
  /** 방향이 없으면 계보가 될 수 없다 — 저장되는 값은 「없음」 이다(서버도 거절한다). */
  const lineage: LineageSource = directed ? lineageSource : ''
  const [cardinality, setCardinality] = useState<string>(relation?.cardinality ?? 'many_to_many')
  const [src, setSrc] = useState<string[]>(relation?.src_type_slugs ?? [])
  const [dst, setDst] = useState<string[]>(relation?.dst_type_slugs ?? [])

  const [error, setError] = useState<Error | null>(null)
  const [saving, setSaving] = useState(false)
  const [removing, setRemoving] = useState(false)
  /** 이름 바꾸기 창(ADR 0108) — 관계 종류 slug(`null` 키) 또는 관계 속성 키. */
  const [renaming, setRenaming] = useState<{ key: string | null } | null>(null)

  async function save() {
    setError(null)
    setSaving(true)
    try {
      const body = {
        label,
        inverse_label: inverseLabel,
        description,
        directed,
        transitive,
        // **재귀로 펼치는 관계는 순환을 막아야 한다.** 서버도 막지만, 화면이
        // 먼저 켜 두면 거절당하고 나서 무엇을 고칠지 찾을 일이 없다.
        acyclic: transitive ? true : acyclic,
        // 끄려는데 기간이 든 관계가 있으면 서버가 거절한다(ONTOLOGY-0095) — 그 말이 위에 뜬다.
        effectivity,
        cardinality,
        src_type_slugs: src.length > 0 ? src : null,
        dst_type_slugs: dst.length > 0 ? dst : null,
      }
      if (relation) {
        // **바꾼 때만 싣는다** — 안 보낸 것(그대로)과 빈 글자(수량 칸 비움)는 다른 말이다. 숫자 · 값
        // 하나가 아닌 속성이면 서버가 거절한다(ONTOLOGY-0096) — 그 말이 위에 뜬다.
        const quantity =
          quantityKey !== (relation.quantity_key ?? '') ? { quantity_key: quantityKey } : {}
        // 계보도 바꾼 때만 — 켜거나 끝을 바꾸면 이 종류의 관계 전부를 다시 고정한다.
        const lineageChange =
          lineage !== (relation.lineage_source ?? '') ? { lineage_source: lineage } : {}
        await ontologyApi.updateRelationType(relation.slug, {
          ...body,
          ...quantity,
          ...lineageChange,
        })
      } else {
        await ontologyApi.createRelationType({
          slug,
          ...body,
          ...(lineage ? { lineage_source: lineage } : {}),
        })
      }
      onChanged()
      onClose()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <Dialog open onOpenChange={(open) => !open && onClose()}>
        {/* 타입 · 속성 수정과 **같은 크기**. 스크롤은 `DialogContent` 가 쥔다. */}
        <DialogContent className="h-[80vh] w-[80vw] sm:max-w-[80vw]">
          <DialogHeader>
            <DialogTitle>{editing ? `${relation?.label} 수정` : '관계 종류 생성'}</DialogTitle>
          </DialogHeader>

          <div className="space-y-4">
            {error && <ErrorNotice error={error} />}

            {/* 왼쪽은 **어떻게 읽나**(이름 · 역방향 이름 · 설명), 오른쪽은 **무엇을 잇고
                어떤 성질인가**(양끝 타입 · 개수 · 방향 · 이행 · 순환). 성질은 설명이 길어
                한 단에 두면 정작 양끝을 고르는 자리가 화면 밖으로 밀린다. */}
            <div className="grid items-start gap-x-10 gap-y-6 xl:grid-cols-2">
              <section className="space-y-4">
                <h3 className="text-muted-foreground border-b pb-1 text-xs font-semibold">
                  어떻게 읽나
                </h3>
                <div className="space-y-1.5">
                  <Label htmlFor="rel-slug">slug</Label>
                  <div className="flex gap-2">
                    <Input
                      id="rel-slug"
                      value={editing ? relation!.slug : slug}
                      readOnly={editing}
                      disabled={editing}
                      placeholder="part_of"
                      className="font-mono"
                      onChange={(event) => setSlug(event.target.value)}
                    />
                    {editing && (
                      <Button
                        type="button"
                        variant="outline"
                        disabled={Boolean(relation?.managed_by)}
                        title={
                          relation?.managed_by
                            ? `${relation.managed_by} 가 관리하는 정의라 여기서 변경하지 않습니다.`
                            : undefined
                        }
                        onClick={() => setRenaming({ key: null })}
                      >
                        slug 변경
                      </Button>
                    )}
                  </div>
                  {editing && (
                    <p className="text-muted-foreground text-xs">
                      저장으로 바뀌지 않습니다. 맺은 관계와 관계 주소(
                      <code>out.{relation!.slug}</code>) · MCP 인자가 이 값을 쥐고 있어 — 「slug
                      변경」 이 바뀌는 자리를 먼저 보여 줍니다.
                    </p>
                  )}
                </div>
                {editing && (relation?.properties ?? []).length > 0 && (
                  <div className="space-y-1.5">
                    <Label>관계 속성</Label>
                    <ul className="space-y-1">
                      {(relation?.properties ?? []).map((one) => (
                        <li key={one.key} className="flex items-center gap-2 text-sm">
                          <span className="font-mono">{one.key}</span>
                          <span className="text-muted-foreground">{one.label}</span>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            className="ml-auto h-7"
                            disabled={Boolean(relation?.managed_by)}
                            onClick={() => setRenaming({ key: one.key })}
                          >
                            키 변경
                          </Button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="rel-label">이름 (→ 방향)</Label>
                    <Input
                      id="rel-label"
                      value={label}
                      placeholder="속함"
                      onChange={(event) => setLabel(event.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="rel-inverse">역방향 이름 (← 방향)</Label>
                    <Input
                      id="rel-inverse"
                      value={inverseLabel}
                      placeholder="포함"
                      onChange={(event) => setInverseLabel(event.target.value)}
                    />
                  </div>
                </div>
                <p className="text-muted-foreground text-xs">
                  「A가 B에 <b>속함</b>」이면 B쪽 화면에는 「B가 A를 <b>포함</b>」으로 표시됩니다.
                  <b> 역방향 이름을 안 적으면</b> 도착 쪽 화면이 말을 못 만들어 slug 를 그대로 보여
                  줍니다.
                </p>

                <div className="space-y-1.5">
                  <Label htmlFor="rel-desc">설명</Label>
                  <Input
                    id="rel-desc"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                  />
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="rel-card">개수 제약</Label>
                  <Select value={cardinality} onValueChange={setCardinality}>
                    <SelectTrigger id="rel-card">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {(Object.keys(CARDINALITY_LABELS) as Cardinality[]).map((one) => (
                        <SelectItem key={one} value={one}>
                          {CARDINALITY_LABELS[one]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <p className="text-muted-foreground text-xs">
                    {CARDINALITY_HINTS[cardinality as Cardinality]}{' '}
                    <b>나중에 조이기는 어렵습니다</b> — 이미 어긴 데이터가 쌓여 있으면 켤 수가
                    없습니다.
                  </p>
                </div>

                <QuantityField
                  relation={relation ?? null}
                  value={quantityKey}
                  onChange={setQuantityKey}
                />
              </section>

              <section className="space-y-4">
                <h3 className="text-muted-foreground border-b pb-1 text-xs font-semibold">
                  무엇을 잇나
                </h3>
                <TypePicker
                  title="출발 타입"
                  hint="비우면 아무 타입이나 출발점이 됩니다."
                  types={types}
                  interfaces={interfaces}
                  chosen={src}
                  onChange={setSrc}
                />
                <TypePicker
                  title="도착 타입"
                  hint="비우면 아무 타입이나 도착점이 됩니다. 안 정하면 「공급사를 시험함」 같은 말이 안 되는 관계가 남습니다."
                  types={types}
                  interfaces={interfaces}
                  chosen={dst}
                  onChange={setDst}
                />
                <LineageField
                  value={lineageSource}
                  onChange={setLineageSource}
                  directed={directed}
                  wasLineage={Boolean(relation?.lineage_source)}
                  srcText={endsText(src, types, interfaces)}
                  dstText={endsText(dst, types, interfaces)}
                />
              </section>

              {/* 성질 셋은 설명이 길다 — 단 안에 두면 오른쪽만 길어진다. 두 단 아래 전폭으로. */}
              <div className="space-y-2 border-t pt-3 xl:col-span-2">
                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4"
                    checked={directed}
                    onChange={(event) => setDirected(event.target.checked)}
                  />
                  <span>
                    방향이 있다
                    <span className="text-muted-foreground ml-1 text-xs">
                      끄면 양쪽이 같은 말로 읽힙니다(「비슷함」).
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4"
                    checked={transitive}
                    onChange={(event) => {
                      setTransitive(event.target.checked)
                      if (event.target.checked) setAcyclic(true)
                    }}
                  />
                  <span>
                    재귀로 펼친다 (이행적)
                    <span className="text-muted-foreground ml-1 text-xs">
                      <b>트리와 「아래 것까지 포함」이 이것으로 갈립니다.</b> 「속함」은 참이고
                      「시험함」은 거짓입니다 — 시험의 시험은 시험이 아닙니다.
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4"
                    checked={acyclic || transitive}
                    disabled={transitive}
                    onChange={(event) => setAcyclic(event.target.checked)}
                  />
                  <span>
                    순환 금지
                    <span className="text-muted-foreground ml-1 text-xs">
                      {transitive
                        ? '재귀로 펼치면 반드시 켜야 합니다 — 자기 조상을 자식으로 넣는 순간 트리가 무한히 돕니다.'
                        : '맺을 때 자기 자신으로 돌아오는 길이 생기면 거절합니다.'}
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4"
                    checked={effectivity}
                    onChange={(event) => setEffectivity(event.target.checked)}
                  />
                  <span>
                    유효 기간을 받는다
                    <span className="text-muted-foreground ml-1 text-xs">
                      관계마다 <b>시작일(포함) · 끝날(제외)</b>을 적습니다 — 「3월 1일부터 B 로
                      바뀜」 은 앞 관계의 끝날과 뒤 관계의 시작일을 같은 날로 적습니다. 같은 두 객체
                      사이에 기간이 겹치지 않는 관계를 여럿 둘 수 있습니다(BOM 의 같은 부품이 다시
                      들어옴). 트리 · 목록 · 그래프는 <b>기준일</b>(비우면 오늘)에 유효한 관계만
                      표시합니다.
                      {editing &&
                        relation?.effectivity &&
                        ' 기간이 든 관계가 있으면 끌 수 없습니다 — 그 기간이 뜻을 잃기 때문입니다.'}
                    </span>
                  </span>
                </label>
              </div>
            </div>
          </div>

          <DialogFooter className="justify-between sm:justify-between">
            {editing ? (
              <Button variant="ghost" onClick={() => setRemoving(true)} disabled={saving}>
                삭제
              </Button>
            ) : (
              <span />
            )}
            <div className="flex gap-2">
              <Button variant="outline" onClick={onClose} disabled={saving}>
                취소
              </Button>
              <Button
                onClick={save}
                disabled={saving || !label.trim() || (!editing && !slug.trim())}
              >
                {editing ? '저장' : '생성'}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {renaming && relation && (
        <RenameDialog
          kind={renaming.key === null ? 'relation' : 'relation_property'}
          slug={relation.slug}
          propertyKey={renaming.key ?? undefined}
          label={
            renaming.key === null
              ? relation.label
              : `${relation.label} · ${
                  relation.properties?.find((one) => one.key === renaming.key)?.label ??
                  renaming.key
                }`
          }
          onDone={() => {
            // 이 창이 들고 있는 정의는 옛 이름이다 — 닫고 다시 읽는다.
            onChanged()
            onClose()
          }}
          onClose={() => setRenaming(null)}
        />
      )}
      {removing && relation && (
        <ConfirmDialog
          open
          destructive
          title={`${relation.label} 관계 종류를 삭제합니다`}
          description={
            <>
              이 종류의 <b>관계 속성 정의도 함께 사라집니다</b> — 안 삭제하면 같은 slug 로 다시 만들
              때 옛 속성이 되살아납니다. 맺힌 관계를 막는 검사는 관계 맺기(2-b)가 생기면 붙습니다.
            </>
          }
          confirmLabel="삭제"
          onConfirm={async () => {
            await ontologyApi.removeRelationType(relation.slug)
            onChanged()
            onClose()
          }}
          onClose={() => setRemoving(false)}
        />
      )}
    </>
  )
}

/**
 * 수량 칸 — 이 종류의 숫자 · 값 하나 관계 속성 중 하나, 또는 없음. 고를 것이 없으면 **왜 없는지**
 * 말한다(비활성만 시키면 고장으로 읽힌다).
 */
function QuantityField({
  relation,
  value,
  onChange,
}: {
  relation: RelationType | null
  value: string
  onChange: (next: string) => void
}) {
  const candidates = quantityCandidates(relation?.properties)
  /** 지금 값이 후보에 없으면(옛 정의) 그대로 보인다 — 안 보이면 저장 한 번에 말없이 비워진다. */
  const orphan = value && !candidates.some((one) => one.key === value) ? value : null
  const help =
    'BOM 전개가 이 칸의 값을 「관계 하나에 몇 개」 로 읽고 경로를 따라 곱합니다. 비우면 모든 관계를 1개로 셉니다. 값이 빈 관계는 1개로 세고 「수량 없음」 으로 표시합니다.'

  if (!relation) {
    return (
      <div className="space-y-1.5">
        <Label>수량 칸</Label>
        <p className="text-muted-foreground text-xs">
          관계 속성은 정의 가져오기로 추가합니다 — 숫자 관계 속성을 추가한 뒤 이 창에서 수량 칸을
          정합니다. {help}
        </p>
      </div>
    )
  }
  return (
    <div className="space-y-1.5">
      <Label htmlFor="rel-quantity">수량 칸</Label>
      <Select
        value={value || NO_QUANTITY}
        onValueChange={(next) => onChange(next === NO_QUANTITY ? '' : next)}
        disabled={candidates.length === 0 && !orphan}
      >
        <SelectTrigger id="rel-quantity" aria-label="수량 칸">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={NO_QUANTITY}>없음 (모든 관계를 1개로)</SelectItem>
          {candidates.map((one) => (
            <SelectItem key={one.key} value={one.key}>
              {one.label}
              {one.unit && ` (${one.unit})`}
            </SelectItem>
          ))}
          {orphan && <SelectItem value={orphan}>{orphan} (숫자 · 값 하나가 아님)</SelectItem>}
        </SelectContent>
      </Select>
      <p className="text-muted-foreground text-xs">
        {candidates.length === 0 && (
          <b>숫자 관계 속성이 없습니다 — 정의 가져오기로 관계 속성을 추가하세요. </b>
        )}
        {help} 숫자이고 값이 하나인 관계 속성만 고를 수 있습니다.
      </p>
    </div>
  )
}

/** 끝에 고른 타입 · 인터페이스의 이름 — 안 골랐으면 「아무 타입」. */
function endsText(chosen: string[], types: ObjectType[], interfaces: ObjectInterface[]): string {
  return chosen.length > 0
    ? chosen.map((one) => endLabel(one, types, interfaces)).join(' · ')
    : '아무 타입'
}

/**
 * 계보 관계 — 없음 · 출발이 원천 · 도착이 원천. 고르는 줄에 **원천과 파생물이 무엇이 되는지**를
 * 적는다(「출발」 · 「도착」 만으로는 어느 쪽이 도면인지 다시 읽어야 한다). 방향이 없으면 막고
 * 까닭을 적는다.
 */
function LineageField({
  value,
  onChange,
  directed,
  wasLineage,
  srcText,
  dstText,
}: {
  value: LineageSource
  onChange: (next: LineageSource) => void
  directed: boolean
  /** 저장된 값이 계보 관계인가 — 방향을 끄면 해제된다고 말한다. */
  wasLineage: boolean
  srcText: string
  dstText: string
}) {
  return (
    <div className="space-y-1.5 border-t border-dashed pt-3">
      <Label htmlFor="rel-lineage">계보 관계</Label>
      <Select
        value={directed ? value || NO_LINEAGE : NO_LINEAGE}
        onValueChange={(next) => onChange(next === NO_LINEAGE ? '' : (next as LineageSource))}
        disabled={!directed}
      >
        <SelectTrigger id="rel-lineage" aria-label="계보 관계">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={NO_LINEAGE}>없음 — 계보 관계가 아님</SelectItem>
          <SelectItem value="src">
            출발이 원천 (원천 {srcText} → 파생물 {dstText})
          </SelectItem>
          <SelectItem value="dst">
            도착이 원천 (원천 {dstText} → 파생물 {srcText})
          </SelectItem>
        </SelectContent>
      </Select>
      <p className="text-muted-foreground text-xs">
        {!directed && (
          <b>
            방향이 없는 관계는 계보 관계가 될 수 없습니다 — 어느 끝이 원천인지 가를 수
            없습니다.{' '}
          </b>
        )}
        「무엇에서 만들어졌나」 를 잇는 관계입니다(도면 → 메시 → 해석 결과). 관계를 맺는 순간 원천의
        지금 개정(고정 개정)과 수정 시각(고정 시각)을 적어 두고, 원천이 그 뒤에 바뀌면 파생물이
        낡음이 됩니다. 정하거나 원천 끝을 변경하면 이 종류의 관계 전부를 지금 값으로 다시 고정하고,
        해제하면 고정을 비웁니다.
      </p>
      {!directed && wasLineage && (
        <p className="text-destructive text-xs">
          방향을 끄면 계보 관계도 해제됩니다 — 저장하면 이 종류 관계의 고정이 비워집니다.
        </p>
      )}
    </div>
  )
}

/** 허용 타입 선택. **비어 있음 = 제약 없음**이라고 말해 준다. */
function TypePicker({
  title,
  hint,
  types,
  interfaces,
  chosen,
  onChange,
}: {
  title: string
  hint: string
  types: ObjectType[]
  interfaces: ObjectInterface[]
  chosen: string[]
  onChange: (next: string[]) => void
}) {
  const toggle = (slug: string) =>
    onChange(chosen.includes(slug) ? chosen.filter((s) => s !== slug) : [...chosen, slug])
  /** 구현한 타입이 없는 인터페이스 — 고르면 **아무것도 못 잇는다.** 고른 자리에서 말한다. */
  const empty = interfaces.filter(
    (one) => chosen.includes(one.slug) && one.implementers.length === 0,
  )
  return (
    <div className="space-y-1.5">
      <Label>{title}</Label>
      {types.length === 0 ? (
        <p className="text-muted-foreground text-sm">먼저 타입을 만드세요.</p>
      ) : (
        <div className="flex flex-wrap gap-3">
          {types.map((one) => (
            <label key={one.slug} className="flex items-center gap-1.5 text-sm">
              <input
                type="checkbox"
                className="size-4"
                checked={chosen.includes(one.slug)}
                onChange={() => toggle(one.slug)}
              />
              {one.label}
            </label>
          ))}
        </div>
      )}
      {interfaces.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 border-t border-dashed pt-1.5">
          <span className="text-muted-foreground text-xs">인터페이스</span>
          {interfaces.map((one) => (
            <label key={one.slug} className="flex items-center gap-1.5 text-sm">
              <input
                type="checkbox"
                className="size-4"
                checked={chosen.includes(one.slug)}
                onChange={() => toggle(one.slug)}
              />
              {one.label}
              <span className="text-muted-foreground text-xs">
                (구현 타입 {one.implementers.length})
              </span>
            </label>
          ))}
        </div>
      )}
      <p className="text-muted-foreground text-xs">
        {chosen.length === 0 ? <b>제약 없음 — {hint}</b> : hint}
        {interfaces.length > 0 && (
          <>
            {' '}
            인터페이스를 고르면 그것을 구현한 타입이 됩니다 — 구현 타입이 늘어도 여기는
            그대로입니다.
          </>
        )}
      </p>
      {empty.length > 0 && (
        <p className="text-destructive text-xs">
          {empty.map((one) => one.label).join(' · ')}을(를) 구현한 타입이 없어, 지금은 그쪽으로
          아무것도 잇지 못합니다.
        </p>
      )}
    </div>
  )
}
