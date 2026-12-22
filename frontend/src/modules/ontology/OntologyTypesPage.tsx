/**
 * 타입 — **객체의 종류.** 하나 만들면 그 순간 목록·상세 화면이 생긴다.
 *
 * 행을 누르면 타입 자체의 설정을 고치고, 「속성」 을 누르면 그 타입이 담는 값의
 * 모양을 고친다. **한 창에 섞지 않는다** — 섞으면 둘이 같은 것처럼 읽힌다.
 *
 * 「속성」 · 「객체」 는 **창으로 뜬다.** 예전에는 표 아래에 붙어, 타입이 많으면 누른 뒤 화면을 한참
 * 내려야 보였고 어느 타입의 것인지 표와 멀어졌다.
 *
 * 데이터 규칙 · 상태 흐름 · 행동은 **수를 표에 적는다**(ADR 0125) — 속성 창 맨 아래에만 있던 때는
 * 있는 줄을 몰랐다. 누르면 같은 창의 그 탭이 열린다(`TypeDefinitionDialog`).
 */

import { useState } from 'react'
import { Eye, Search, Settings2 } from 'lucide-react'

import { TypeDefinitionDialog } from '@/modules/ontology/TypeDefinitionDialog'
import type { DefinitionTab } from '@/modules/ontology/TypeDefinitionDialog'
import { TypeEditDialog } from '@/modules/ontology/TypeEditDialog'
import { TypeExamples } from '@/modules/ontology/TypeExamples'
import { ManagedBadge } from '@/modules/ontology/ManagedBadge'
import { useOntology } from '@/modules/ontology/OntologyLayout'
import { ontologyApi } from '@/modules/ontology/api'
import type { NavGroupRow, OntologySchema } from '@/modules/ontology/api'
import { EmptyState } from '@/shared/components/EmptyState'
import { IconPickerButton } from '@/shared/components/IconPicker'
import { TypeIcon } from '@/shared/components/TypeIcon'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'

const KIND_LABELS: Record<string, string> = {
  reference: '어휘',
  record: '객체',
  system: '투영',
}

/**
 * 묶음의 **이름** — 상위 묶음이 있으면 함께(「기준정보 › 제품」). slug(`dev_quality`)는 주소지 이름이
 * 아니다: 사이드바에서 「개발 품질」 로 읽던 사람이 여기서 같은 묶음을 못 알아봤다. 이름을 못 찾으면
 * slug 라도 보인다.
 */
function groupName(groups: NavGroupRow[], slug: string | null | undefined): string | null {
  if (!slug) return null
  const own = groups.find((one) => one.slug === slug)
  if (!own) return slug
  const above = groups.find((one) => one.slug === own.parent_slug)
  return above ? `${above.label} › ${own.label}` : own.label
}

/** 그 타입에 둔 약속 — 있는 것만 수와 함께. 하나도 없으면 여는 단추 하나(`count` 가 null). */
function promisesOf(
  type: OntologySchema['types'][number],
): { tab: DefinitionTab; label: string; count: number | null }[] {
  const all: { tab: DefinitionTab; label: string; count: number }[] = [
    { tab: 'rules', label: '규칙', count: type.rules?.length ?? 0 },
    { tab: 'flows', label: '흐름', count: type.flows?.length ?? 0 },
    { tab: 'actions', label: '행동', count: type.actions?.length ?? 0 },
  ]
  const kept = all.filter((one) => one.count > 0)
  return kept.length > 0 ? kept : [{ tab: 'rules', label: '없음', count: null }]
}

export default function OntologyTypesPage() {
  const { schema, reload, setError } = useOntology()
  const [editing, setEditing] = useState<string | null>(null)
  const [defining, setDefining] = useState<{ slug: string; tab: DefinitionTab } | null>(null)
  // 「객체 N」 을 누르면 그 타입의 예시가 창으로 뜬다 — 정의만으로는 칸의 뜻이 안 잡힌다.
  const [openExamples, setOpenExamples] = useState<string | null>(null)
  const [query, setQuery] = useState('')

  const types = schema?.types ?? []
  const groups = schema?.groups ?? []
  const target = types.find((row) => row.slug === editing) ?? null
  const definingTarget = types.find((row) => row.slug === defining?.slug) ?? null
  const exampleTarget = types.find((row) => row.slug === openExamples) ?? null
  const needle = query.trim().toLowerCase()
  const listed = types.filter((row) =>
    [row.label, row.slug, groupName(groups, row.nav_group_slug) ?? '', row.nav_group_slug ?? '']
      .join(' ')
      .toLowerCase()
      .includes(needle),
  )

  async function create(body: Record<string, unknown>) {
    setError(null)
    try {
      await ontologyApi.createType(body)
      reload()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-sm">
        객체의 종류입니다. 하나 만들면 그 순간 목록·상세 화면이 생깁니다.
      </p>

      {groups.length === 0 && (
        <EmptyState
          title="묶음을 먼저 만드세요"
          hint="타입은 만들 수 있지만, 들어갈 묶음이 없으면 사이드바에 표시되지 않습니다."
        />
      )}

      <NewTypeForm groups={groups} onSubmit={create} />

      {types.length === 0 ? (
        <EmptyState
          title="아직 타입이 없습니다"
          hint="타입 하나를 만들면 그 순간 목록·상세 화면이 생깁니다. 사이드바에 표시하려면 묶음을 함께 선택하세요."
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative w-full max-w-sm">
              <Search className="text-muted-foreground absolute top-2.5 left-2 size-4" />
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="이름 · slug · 묶음으로 검색"
                className="pl-8"
                aria-label="타입 검색"
              />
            </div>
            <span className="text-muted-foreground text-sm tabular-nums">
              {needle ? `타입 ${types.length}개 중 ${listed.length}개` : `타입 ${types.length}개`}
            </span>
          </div>
          <div className="rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>이름</TableHead>
                  <TableHead>slug</TableHead>
                  <TableHead>분류</TableHead>
                  <TableHead>묶음</TableHead>
                  <TableHead className="text-right">객체 (예시)</TableHead>
                  {/* **열 이름이 「누르세요」 라고 말한다.** 숫자만 있으면 읽을 것으로
                      보이지 눌러 볼 것으로는 안 보인다. */}
                  <TableHead className="text-right">속성 정의</TableHead>
                  <TableHead>규칙 · 흐름 · 행동</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {listed.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={7} className="text-muted-foreground py-6 text-center">
                      「{query.trim()}」 이(가) 이름 · slug · 묶음에 든 타입이 없습니다.
                    </TableCell>
                  </TableRow>
                )}
                {listed.map((row) => (
                  <TableRow
                    key={row.slug}
                    className={row.managed_by ? undefined : 'cursor-pointer'}
                    // 허브가 내려준 타입은 여기서 안 고친다 — 허브에서 고친 뒤 받는다.
                    onClick={() => !row.managed_by && setEditing(row.slug)}
                  >
                    <TableCell className="font-medium">
                      {/* 사이드바에 설 그림을 **여기서도** 보여 준다 — 정의 화면과
                          메뉴가 다른 것을 보이면 고른 사람이 확인할 자리가 없다. */}
                      <TypeIcon name={row.icon} className="mr-2 inline align-text-bottom" />
                      {row.label}
                      {!row.is_active && (
                        <span className="text-muted-foreground ml-2 text-xs">비활성</span>
                      )}
                      {row.managed_by && (
                        <ManagedBadge
                          kind="types"
                          slug={row.slug}
                          label={row.label}
                          owner={row.managed_by}
                          onUnlocked={reload}
                        />
                      )}
                      {/* 기록은 검색 · 상세 · 그래프에서 다르게 선다(ADR 0011) — 목록에서 보여야
                          「왜 검색에 안 나오지」 를 여기서 푼다. */}
                      {row.usage === 'log' && (
                        <span className="text-muted-foreground ml-2 rounded border px-1.5 text-xs">
                          기록
                        </span>
                      )}
                      {/* **무엇이 바깥에 열려 있는지 목록에서 보여야 한다.** 창을 하나씩
                          열어 봐야 알 수 있으면 열어 둔 것을 잊는다. */}
                      {row.core && (
                        <span className="ml-2 rounded border border-sky-500/50 bg-sky-500/10 px-1.5 text-xs">
                          코어
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.slug}</TableCell>
                    <TableCell>{KIND_LABELS[row.kind_class] ?? row.kind_class}</TableCell>
                    <TableCell
                      className="text-muted-foreground"
                      title={row.nav_group_slug ?? undefined}
                    >
                      {/* **안 걸린 것은 사이드바에 안 선다.** 빈 칸으로 두면
                          「빠뜨렸나」 를 물을 자리가 없다. */}
                      {groupName(groups, row.nav_group_slug) ?? '사이드바에 없음'}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-haspopup="dialog"
                        title="이 타입의 예시 객체"
                        onClick={(event) => {
                          event.stopPropagation()
                          setOpenExamples(row.slug)
                        }}
                      >
                        <Eye className="mr-1 size-3.5" />
                        {row.object_count}
                      </Button>
                    </TableCell>
                    <TableCell className="text-right">
                      {/* **눌러지는 것으로 보여야 누른다.** 행 클릭은 타입 설정이고
                          여기는 그 타입이 담는 값의 모양이라, 같은 표 안에서 두 길이
                          갈린다 — 테두리와 화살표가 그 갈림을 말한다. */}
                      <Button
                        variant="outline"
                        size="sm"
                        aria-haspopup="dialog"
                        onClick={(event) => {
                          event.stopPropagation()
                          setDefining({ slug: row.slug, tab: 'properties' })
                        }}
                      >
                        <Settings2 className="mr-1 size-3.5" />
                        속성 {row.properties.length}
                      </Button>
                    </TableCell>
                    <TableCell className="space-x-1">
                      {promisesOf(row).map((one) => (
                        <Button
                          key={one.tab}
                          variant={one.count === null ? 'ghost' : 'outline'}
                          size="sm"
                          className={one.count === null ? 'text-muted-foreground' : undefined}
                          aria-haspopup="dialog"
                          onClick={(event) => {
                            event.stopPropagation()
                            setDefining({ slug: row.slug, tab: one.tab })
                          }}
                        >
                          {one.label}
                          {one.count !== null && ` ${one.count}`}
                        </Button>
                      ))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <p className="text-muted-foreground text-xs">
            <b>행</b>을 클릭하면 묶음·분류·식별자 정책을 수정하거나 삭제합니다. <b>「객체」 수</b>를
            클릭하면 그 타입의 예시 객체가, <b>「속성」</b> 과 <b>「규칙 · 흐름 · 행동」</b> 을
            클릭하면 그 정의가 창으로 열립니다. 규칙 · 행동은 활성인 것만 셉니다.
          </p>
        </>
      )}

      {exampleTarget && (
        <Dialog open onOpenChange={(open) => !open && setOpenExamples(null)}>
          <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-4xl">
            <DialogHeader>
              <DialogTitle>
                <TypeIcon name={exampleTarget.icon} className="mr-2 inline align-text-bottom" />
                {exampleTarget.label} 의 예시
              </DialogTitle>
              <DialogDescription>
                이 타입의 객체 {exampleTarget.object_count}개 중 최근 것 몇 개 — 정의만으로는
                잡히지 않는 칸의 뜻을 값으로 봅니다.
              </DialogDescription>
            </DialogHeader>
            {/* 타입마다 새로 — 다시 쓰면 B 의 제목 아래 A 의 예시가 서고, 그 링크는 /o/B/<A 의 id>(404). */}
            <TypeExamples key={exampleTarget.slug} type={exampleTarget} />
          </DialogContent>
        </Dialog>
      )}

      {schema && defining && definingTarget && (
        <TypeDefinitionDialog
          type={definingTarget}
          schema={schema}
          tab={defining.tab}
          onTab={(tab) => setDefining({ slug: defining.slug, tab })}
          onClose={() => setDefining(null)}
          onChanged={reload}
        />
      )}

      {target && (
        <TypeEditDialog
          type={target}
          groups={groups}
          interfaces={schema?.interfaces ?? []}
          relationTypes={schema?.relation_types ?? []}
          systemSources={schema?.system_sources ?? []}
          types={schema?.types ?? []}
          onClose={() => setEditing(null)}
          onChanged={reload}
        />
      )}
    </div>
  )
}

function NewTypeForm({
  groups,
  onSubmit,
}: {
  groups: NavGroupRow[]
  onSubmit: (body: Record<string, unknown>) => void
}) {
  const [slug, setSlug] = useState('')
  const [label, setLabel] = useState('')
  const [group, setGroup] = useState<string>('')
  const [keyPolicy, setKeyPolicy] = useState('none')
  const [usage, setUsage] = useState('axis')
  // **만들 때 고른다.** 만들고 나면 그 타입은 곧 쓰이기 시작하고, 사이드바를 다듬으러
  // 다시 오는 사람은 없다 — 그래서 전부 같은 네모로 남는다.
  const [icon, setIcon] = useState('LayoutGrid')

  return (
    <div className="flex flex-wrap items-end gap-3 rounded-md border p-4">
      <div className="space-y-1.5">
        <Label htmlFor="type-slug">slug</Label>
        <Input
          id="type-slug"
          value={slug}
          placeholder="part"
          className="w-40 font-mono"
          onChange={(event) => setSlug(event.target.value)}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="type-label">이름</Label>
        <Input
          id="type-label"
          value={label}
          placeholder="부품"
          className="w-40"
          onChange={(event) => setLabel(event.target.value)}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="type-icon">아이콘</Label>
        <IconPickerButton id="type-icon" value={icon} onChange={setIcon} />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="type-group">사이드바 묶음</Label>
        <Select value={group} onValueChange={setGroup}>
          <SelectTrigger id="type-group" className="w-40">
            <SelectValue placeholder="없음" />
          </SelectTrigger>
          <SelectContent>
            {groups.map((one) => (
              <SelectItem key={one.slug} value={one.slug}>
                {groupName(groups, one.slug)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="type-key">식별자</Label>
        <Select value={keyPolicy} onValueChange={setKeyPolicy}>
          <SelectTrigger id="type-key" className="w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">안 씀</SelectItem>
            <SelectItem value="optional">선택</SelectItem>
            <SelectItem value="required">필수</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="type-usage">축 · 기록</Label>
        <Select value={usage} onValueChange={setUsage}>
          <SelectTrigger id="type-usage" className="w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="axis">축 — 가리켜지는 쪽</SelectItem>
            <SelectItem value="log">기록 — 가리키는 쪽</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <Button
        disabled={!slug.trim() || !label.trim()}
        onClick={() => {
          onSubmit({
            slug,
            label,
            icon,
            nav_group_slug: group || null,
            key_policy: keyPolicy,
            usage,
          })
          setSlug('')
          setLabel('')
        }}
      >
        타입 생성
      </Button>
      <p className="text-muted-foreground w-full text-xs">
        slug 는 주소(<code>/o/&lt;slug&gt;</code>)와 관계·MCP 인자가 여기 물립니다 — 나중에는 타입
        수정 창의 <b>「slug 변경」</b> 으로 바뀌는 자리를 보고 변경합니다. <b>기록</b>(시장 서비스
        건 · 시험 결과처럼 축을 가리키며 쌓이는 것)은 통합 검색에서 건수로, 축의 상세 · 그래프에서는
        「가리키는 기록」 의 수로 섭니다.
      </p>
    </div>
  )
}
