/**
 * 변경 이력.
 *
 * **생성·수정·삭제가 없다.** 고칠 수 있으면 감사가 아니다 — 쓰는 길은
 * 서버의 도메인 코드 하나뿐이다.
 *
 * ## 찾는 길 — 한 일 · 누가 · 기간(ADR 0125)
 *
 * 객체 하나를 만들 때마다 한 줄이 남으므로 기록은 금세 십만 줄을 넘는다. 최근 것부터 50건씩 넘기는
 * 길뿐이던 때는 「지난달에 이 타입을 누가 고쳤나」 를 답할 수 없었다. 조건은 **주소가 든다** — 다른
 * 화면이 「변경 이력」 링크로 그 일만 거른 목록을 열고(확장 모듈 · 자기소개 · 코어 공개), 거른 목록을
 * 남에게 그대로 보낼 수 있다.
 *
 * 대상의 이름으로는 거르지 않는다. 못 보는 객체의 이름은 응답에서 가리지만 건수에는 세어지므로,
 * 이름을 바꿔 가며 물으면 있는지 없는지를 알 수 있게 된다(서버의 `audit/entries.py`).
 *
 * ## 목록은 한눈에, 내용은 「자세히」 에
 *
 * 「바뀐 것」 을 한 줄로 이어 적던 때는 속성 전체의 전 · 후가 화면 오른쪽 밖으로 나가 읽을 수
 * 없었다. 목록은 두 줄까지만 적고, 누르면 칸마다 전 · 후를 편다.
 */

import { Fragment, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'

import { auditApi } from '@/modules/audit/api'
import type { AuditActionGroup, AuditEntry, AuditFilter } from '@/modules/audit/api'
import { changeRows, changeSummary, shownValue } from '@/modules/audit/changes'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { Pagination } from '@/shared/components/Pagination'
import { SearchablePicker } from '@/shared/components/SearchablePicker'
import type { PickerOption } from '@/shared/components/SearchablePicker'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/** 서버가 강제하는 상한 안에서 고른 값(`shared/pagination.py` 의 MAX_LIMIT 는 200). */
const PER_PAGE = 50

/** 고르개의 값 — 묶음은 앞에 이것을 붙여 일의 이름과 가른다. */
const GROUP = 'group:'
const EVERY = 'every'

const DAY = /^\d{4}-\d{2}-\d{2}$/

/** 주소에서 조건을 읽는다. 날짜로 못 읽는 것은 없는 것으로 본다(오류 화면 대신 전체 목록). */
function readFilter(params: URLSearchParams): AuditFilter {
  const text = (name: string) => params.get(name)?.trim() ?? ''
  const day = (name: string) => (DAY.test(text(name)) ? text(name) : '')
  const action = text('action')
  return {
    action,
    group: action ? '' : text('group'),
    actor: text('actor'),
    since: day('since'),
    until: day('until'),
  }
}

export default function AuditPage() {
  const [params, setParams] = useSearchParams()
  const filter = readFilter(params)
  const narrowed = Object.values(filter).some(Boolean)
  // 쪽 위치는 **그 조건의 것**이다 — 조건을 바꾸면 3쪽에 남지 않고 첫 쪽으로.
  const key = JSON.stringify(filter)
  const [paging, setPaging] = useState({ key, offset: 0 })
  const offset = paging.key === key ? paging.offset : 0
  const page = useResource(
    () => auditApi.entries(filter, { limit: PER_PAGE, offset }),
    [key, offset],
  )
  const actions = useResource(() => auditApi.actions(), [])
  const [opened, setOpened] = useState<string | null>(null)

  function apply(next: AuditFilter) {
    const wanted = new URLSearchParams()
    for (const [name, value] of Object.entries(next)) if (value) wanted.set(name, value)
    setParams(wanted, { replace: true })
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="변경 이력"
        description="객체와 정의, 계정 · 권한 · 설정이 바뀐 기록입니다. 부서 관리자는 자기 부서의 기록만 봅니다. 여기서는 수정할 수 없습니다."
      />

      {/* 주소가 바뀌면(뒤로 가기 · 다른 화면의 링크) 칸도 그 조건으로 다시 선다. */}
      <Filters
        key={key}
        filter={filter}
        groups={actions.data ?? []}
        narrowed={narrowed}
        onApply={apply}
      />

      <ErrorNotice error={page.error} />

      {page.data && page.data.items.length === 0 ? (
        narrowed ? (
          <EmptyState
            title="조건에 맞는 기록이 없습니다"
            hint={
              filter.since && filter.until && filter.since > filter.until
                ? '시작 날짜가 끝 날짜보다 뒤입니다.'
                : '기간을 넓히거나 「조건 해제」 로 전체를 보세요.'
            }
          />
        ) : (
          <EmptyState title="기록이 없습니다" hint="아직 남길 만한 변경이 없었습니다." />
        )
      ) : (
        <Table className="min-w-[60rem] table-fixed">
          <colgroup>
            <col className="w-44" />
            <col className="w-44" />
            <col className="w-40" />
            <col className="w-60" />
            <col />
            <col className="w-24" />
          </colgroup>
          <TableHeader>
            <TableRow>
              <TableHead>시각</TableHead>
              <TableHead>한 일</TableHead>
              <TableHead>누가</TableHead>
              <TableHead>대상</TableHead>
              <TableHead>바뀐 것</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {(page.data?.items ?? []).map((one) => (
              <Fragment key={one.id}>
                <Line
                  entry={one}
                  open={opened === one.id}
                  onToggle={() => setOpened(opened === one.id ? null : one.id)}
                />
                {opened === one.id && (
                  <TableRow className="hover:bg-transparent">
                    <TableCell colSpan={6} className="whitespace-normal">
                      <Detail entry={one} />
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}

      {/* **없으면 50건이 넘는 순간 나머지를 볼 방법이 없다** — 그리고 목록은
          잘렸다는 말을 하지 않으므로 사람은 그것이 전부라고 읽는다. */}
      {page.data && (
        <Pagination
          total={page.data.total}
          limit={page.data.limit}
          offset={page.data.offset}
          onChange={(next) => setPaging({ key, offset: next })}
        />
      )}
    </div>
  )
}

/** 「한 일」 의 고를 것 — 묶음마다 「… 전부」 를 앞에 두고 그 묶음의 일들. */
function actionOptions(groups: AuditActionGroup[]): PickerOption[] {
  return [
    { value: EVERY, label: '모든 일' },
    ...groups.flatMap((group) => [
      // 하나뿐인 묶음의 「전부」 는 그 하나와 같다.
      ...(group.actions.length > 1
        ? [{ value: GROUP + group.key, label: `${group.label} 전부`, group: group.label }]
        : []),
      ...group.actions.map((one) => ({
        value: one.action,
        label: one.label,
        keywords: one.action,
        group: group.label,
      })),
    ]),
  ]
}

function Filters({
  filter,
  groups,
  narrowed,
  onApply,
}: {
  filter: AuditFilter
  groups: AuditActionGroup[]
  narrowed: boolean
  onApply: (next: AuditFilter) => void
}) {
  const [draft, setDraft] = useState(filter)
  const options = useMemo(() => actionOptions(groups), [groups])
  const chosen = filter.action || (filter.group ? GROUP + filter.group : EVERY)

  function submit(event: FormEvent) {
    event.preventDefault()
    onApply({ ...draft, actor: draft.actor.trim() })
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3" role="search">
      <div className="space-y-1.5">
        <Label htmlFor="audit-action">한 일</Label>
        <SearchablePicker
          id="audit-action"
          className="w-64"
          options={options}
          value={chosen}
          // 링크가 가리킨 일이 아직 한 번도 없었으면 고를 것에 없다 — 코드라도 보인다.
          pinned={{ value: chosen, label: filter.action || filter.group }}
          searchPlaceholder="일의 이름으로 검색"
          emptyText="그런 일의 기록이 없습니다"
          onChange={(value) => {
            const group = value.startsWith(GROUP) ? value.slice(GROUP.length) : ''
            const action = group || value === EVERY ? '' : value
            // 적어 둔 이름 · 날짜도 함께 건다 — 고르는 순간 사라지면 다시 적어야 한다.
            onApply({ ...draft, actor: draft.actor.trim(), action, group })
          }}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="audit-actor">누가</Label>
        <Input
          id="audit-actor"
          value={draft.actor}
          onChange={(event) => setDraft({ ...draft, actor: event.target.value })}
          placeholder="이름의 일부"
          maxLength={100}
          className="w-40"
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="audit-since">기간</Label>
        <div className="flex items-center gap-2">
          <Input
            id="audit-since"
            type="date"
            aria-label="시작 날짜"
            value={draft.since}
            onChange={(event) => setDraft({ ...draft, since: event.target.value })}
            className="w-40"
          />
          <span className="text-muted-foreground text-sm">~</span>
          <Input
            type="date"
            aria-label="끝 날짜"
            value={draft.until}
            onChange={(event) => setDraft({ ...draft, until: event.target.value })}
            className="w-40"
          />
        </div>
      </div>
      <Button type="submit" variant="outline">
        검색
      </Button>
      {narrowed && (
        <Button
          type="button"
          variant="ghost"
          onClick={() => onApply({ action: '', group: '', actor: '', since: '', until: '' })}
        >
          조건 해제
        </Button>
      )}
    </form>
  )
}

function Line({
  entry,
  open,
  onToggle,
}: {
  entry: AuditEntry
  open: boolean
  onToggle: () => void
}) {
  const wrap = 'align-top whitespace-normal break-words'
  return (
    <TableRow>
      <TableCell className="align-top">{shownDateTime(entry.created_at)}</TableCell>
      {/* 코드는 「자세히」 에 — 웹훅의 이벤트 이름이 이것이라 찾는 사람이 있다. */}
      <TableCell className={wrap} title={entry.action}>
        {entry.action_label || entry.action}
      </TableCell>
      <TableCell className={wrap}>
        {entry.actor_label}
        {/* **사람과 통로를 함께 보여 준다.** 「관리자가 바꿨습니다」 만
            말하면, 그 관리자가 직접 눌렀는지 자기 토큰을 쥔 스크립트가
            눌렀는지는 다른 이야기인데 구별할 방법이 없다. */}
        {(entry.actor_client || entry.actor_token) && (
          <p className="text-muted-foreground text-xs">
            {[entry.actor_client, entry.actor_token].filter(Boolean).join(' · ')}
          </p>
        )}
      </TableCell>
      <TableCell className={wrap}>{entry.target_label}</TableCell>
      <TableCell className={`${wrap} text-muted-foreground text-xs`}>
        <p className="line-clamp-2">{changeSummary(changeRows(entry.changes))}</p>
        {entry.reason && <p className="mt-1 line-clamp-2">사유: {entry.reason}</p>}
      </TableCell>
      <TableCell className="text-right align-top">
        <Button size="sm" variant="ghost" aria-expanded={open} onClick={onToggle}>
          {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          자세히
        </Button>
      </TableCell>
    </TableRow>
  )
}

/** 한 기록의 전부 — 칸마다 전 · 후, 사유, 로그와 잇는 요청 ID. */
function Detail({ entry }: { entry: AuditEntry }) {
  const rows = changeRows(entry.changes)
  const hidden = entry.hidden_properties ?? []
  const cell = 'max-h-60 overflow-auto py-1 pr-4 align-top break-words whitespace-pre-wrap'
  return (
    <div className="space-y-3 px-2 py-1 text-xs">
      {rows.length === 0 ? (
        <p className="text-muted-foreground">이 기록에는 바뀐 값이 적혀 있지 않습니다.</p>
      ) : (
        <table className="w-full table-fixed">
          <thead className="text-muted-foreground border-b text-left">
            <tr>
              <th className="w-1/4 py-1 pr-4 font-normal">칸</th>
              {/* 전 · 후가 없는 기록(추가 · 삭제 · 조회)의 값을 「전」 아래에 두면 옛 값으로 읽힌다. */}
              {rows.some((row) => row.diff) ? (
                <>
                  <th className="py-1 pr-4 font-normal">전</th>
                  <th className="py-1 pr-4 font-normal">후</th>
                </>
              ) : (
                <th colSpan={2} className="py-1 pr-4 font-normal">
                  값
                </th>
              )}
            </tr>
          </thead>
          {/* 줄마다 선을 두지 않고 `divide-y` 로 — 바깥 표가 마지막 줄의 선을 지우는 규칙이 이 안까지 닿는다. */}
          <tbody className="divide-y">
            {rows.map((row, index) => (
              <tr key={`${index}:${row.field}`}>
                <td className="py-1 pr-4 align-top break-words">{row.field}</td>
                {row.diff ? (
                  <>
                    <td className="align-top">
                      <div className={`${cell} text-muted-foreground`}>
                        {shownValue(row.before)}
                      </div>
                    </td>
                    <td className="align-top">
                      <div className={cell}>{shownValue(row.after)}</div>
                    </td>
                  </>
                ) : (
                  <td colSpan={2} className="align-top">
                    <div className={cell}>{shownValue(row.value)}</div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {hidden.length > 0 && (
        <p className="text-muted-foreground">
          볼 수 없는 칸 {hidden.length}개 — {hidden.join(', ')}. 열람 제한으로 정한 부서만 봅니다.
        </p>
      )}
      {entry.reason && <p>사유: {entry.reason}</p>}
      {/* **로그와 잇는 끈이다.** 요청 ID 로 app.log 에서 그 요청의 모든 줄을 찾을 수 있다. */}
      <p className="text-muted-foreground">
        코드 <span className="font-mono">{entry.action}</span>
        {' · '}요청 ID <span className="font-mono">{entry.request_id ?? '—'}</span>
      </p>
    </div>
  )
}
