/**
 * 데이터 품질의 「데이터 규칙」 구역(ADR 0120) — 규칙마다 위반 수 · 새 위반 · 추이 · 지난 확인 ·
 * 근거 · 범위. 하나를 펼치면 위반 객체(처음 본 때)와 「목록에서 보기」 · 「지금 확인」 ·
 * 「알림 받기」.
 *
 * 위반 수 · 「새 위반」 은 **보는 사람의 눈으로** 다시 센 것이다 — 볼 수 없는 칸을 쓰는 규칙은
 * 나오지 않고, 볼 수 없는 객체는 목록에 나오지 않는다. 규칙을 만들고 수정하는 것은 그 범위의
 * 관리자다.
 */

import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Bell, BellOff, ChevronDown, ChevronRight, ShieldAlert } from 'lucide-react'

import { ruleApi, runText } from '@/modules/rules/api'
import type { DataRule, DataRuleCheck, RuleSeverity } from '@/modules/rules/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/** 최근 확인의 위반 수 — 작은 꺾은선. 점이 둘 미만이면 그리지 않는다. */
function Trend({ values }: { values: number[] }) {
  if (values.length < 2) return null
  const width = 72
  const height = 18
  const top = Math.max(...values, 1)
  const step = width / (values.length - 1)
  const points = values
    .map(
      (one, index) => `${(index * step).toFixed(1)},${(height - (one / top) * height).toFixed(1)}`,
    )
    .join(' ')
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className="text-muted-foreground shrink-0"
      role="img"
      aria-label={`최근 ${values.length}번의 위반 수 추이`}
    >
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}

function count(rule: DataRule): string {
  if (rule.violations === null) return '—'
  return rule.over
    ? `${rule.violations.toLocaleString()}건 넘음`
    : `${rule.violations.toLocaleString()}건`
}

export function DataRulesSection() {
  const rules = useResource(() => ruleApi.list(), [])
  const [open, setOpen] = useState<string | null>(null)
  const location = useLocation()

  useEffect(() => {
    if (rules.data && location.hash === '#data-rules') {
      document.getElementById('data-rules')?.scrollIntoView({ block: 'start' })
    }
  }, [rules.data, location.hash])

  if (rules.error) return <ErrorNotice error={rules.error} />
  if (!rules.data) return null
  const list = rules.data.rules
  // 규칙이 없고 만들 수도 없는 사람에게는 자리를 띄우지 않는다.
  if (list.length === 0 && !rules.data.can_create) return null
  const total = list.reduce((sum, one) => sum + (one.is_active ? (one.violations ?? 0) : 0), 0)

  return (
    <section id="data-rules" className="scroll-mt-4 space-y-3">
      <h2 className="flex items-center gap-2 text-base font-medium">
        <ShieldAlert className="text-muted-foreground size-4" />
        데이터 규칙
        {total > 0 && <Badge variant="secondary">{total.toLocaleString()}</Badge>}
      </h2>
      <p className="text-muted-foreground text-sm">
        「이 조건에 맞는 객체가 있으면 안 된다」 를 밤마다 확인합니다. 수는 내가 볼 수 있는 객체로
        다시 센 것입니다.
      </p>
      {list.length === 0 ? (
        <p className="text-muted-foreground rounded-md border px-3 py-2 text-sm">
          목록에 조건을 추가하고 「뷰」 메뉴의 「데이터 규칙으로 저장」 을 클릭하면 밤마다
          확인합니다.
        </p>
      ) : (
        <ul className="divide-y rounded-md border text-sm">
          {list.map((rule) => (
            <li key={rule.id}>
              <button
                type="button"
                className="hover:bg-muted/60 flex w-full items-start gap-2 px-3 py-2 text-left"
                aria-expanded={open === rule.id}
                onClick={() => setOpen((before) => (before === rule.id ? null : rule.id))}
              >
                {open === rule.id ? (
                  <ChevronDown className="mt-0.5 size-4 shrink-0" />
                ) : (
                  <ChevronRight className="mt-0.5 size-4 shrink-0" />
                )}
                <span className="min-w-0 flex-1 space-y-0.5">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">{rule.name}</span>
                    <Badge variant={rule.severity === 'warning' ? 'destructive' : 'secondary'}>
                      {rule.severity === 'warning' ? '경고' : '주의'}
                    </Badge>
                    {!rule.is_active && <Badge variant="outline">비활성</Badge>}
                    <span className="text-muted-foreground text-xs">
                      {rule.type_label} · {rule.workspace_label ?? '전사'}
                    </span>
                  </span>
                  <span className="text-muted-foreground block truncate text-xs">
                    {rule.summary}
                    {rule.basis && ` — 근거: ${rule.basis}`}
                  </span>
                  <span className="text-muted-foreground block text-xs">
                    {runText(rule.last_run)}
                    {rule.last_run && ` · ${shownDateTime(rule.last_run.started_at)}`}
                  </span>
                </span>
                <Trend values={rule.trend} />
                <span className="w-24 shrink-0 text-right font-medium tabular-nums">
                  {rule.is_active ? count(rule) : '—'}
                </span>
              </button>
              {open === rule.id && <RuleDetail id={rule.id} onChanged={() => rules.reload()} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function RuleDetail({ id, onChanged }: { id: string; onChanged: () => void }) {
  const detail = useResource(() => ruleApi.get(id), [id])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  /** 이름 · 근거 · 심각도 수정 — 조건은 목록에서 수정해 새 규칙으로(뜻이 바뀌면 기준선부터). */
  const [editing, setEditing] = useState<{
    name: string
    basis: string
    severity: RuleSeverity
  } | null>(null)

  async function act(step: () => Promise<unknown>, after?: string | ((done: unknown) => string)) {
    setBusy(true)
    setError(null)
    setNote(null)
    try {
      const done = await step()
      if (after) setNote(typeof after === 'function' ? after(done) : after)
      detail.reload()
      onChanged()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  if (detail.error) return <ErrorNotice error={detail.error} className="m-3" />
  const rule = detail.data
  if (!rule) return <p className="text-muted-foreground px-9 py-2 text-xs">불러오는 중…</p>

  return (
    <div className="bg-muted/30 space-y-3 border-t px-9 py-3">
      <div className="flex flex-wrap gap-2">
        <Button asChild size="sm" variant="outline">
          <Link to={rule.list_url}>목록에서 보기</Link>
        </Button>
        <Button
          size="sm"
          variant={rule.watching ? 'secondary' : 'outline'}
          aria-pressed={rule.watching}
          disabled={busy}
          onClick={() => void act(() => ruleApi.watch(rule.id, !rule.watching))}
        >
          {rule.watching ? <Bell className="mr-1 size-4" /> : <BellOff className="mr-1 size-4" />}
          {rule.watching ? '알림 해제' : '알림 받기'}
        </Button>
        {rule.can_edit && !editing && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() =>
              setEditing({ name: rule.name, basis: rule.basis, severity: rule.severity })
            }
          >
            수정
          </Button>
        )}
        {rule.can_edit && rule.is_active && (
          // 확인이 대기 중이면 비활성화 — 그 확인이 시작될 때의 조건으로 세므로 더 넣어도 같은
          // 확인이 하나뿐인 워커에 줄을 설 뿐이다(서버도 더 넣지 않는다).
          <Button
            size="sm"
            variant="outline"
            disabled={busy || rule.check_queued}
            title={
              rule.check_queued
                ? '확인이 대기 중입니다 — 작업이 시작되면 다시 실행할 수 있습니다.'
                : undefined
            }
            onClick={() =>
              void act(
                () => ruleApi.check(rule.id),
                (done) =>
                  (done as DataRuleCheck | undefined)?.already
                    ? '이미 대기 중인 확인이 있습니다 — 그 작업이 끝나면 수가 바뀝니다.'
                    : '확인을 시작했습니다 — 작업이 끝나면 수가 바뀝니다.',
              )
            }
          >
            {rule.check_queued ? '확인 대기 중' : '지금 확인'}
          </Button>
        )}
        {rule.can_edit && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void act(() => ruleApi.update(rule.id, { is_active: !rule.is_active }))}
          >
            {rule.is_active ? '비활성화' : '활성화'}
          </Button>
        )}
        {rule.can_edit &&
          (deleting ? (
            <>
              <Button
                size="sm"
                variant="destructive"
                disabled={busy}
                onClick={() => void act(() => ruleApi.remove(rule.id))}
              >
                「{rule.name}」 삭제 — 확인 기록도 함께
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setDeleting(false)}>
                취소
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              className="text-destructive"
              onClick={() => setDeleting(true)}
            >
              삭제
            </Button>
          ))}
      </div>
      {editing && (
        <form
          className="bg-background space-y-2 rounded-md border p-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!editing.name.trim()) return
            void act(async () => {
              await ruleApi.update(rule.id, {
                name: editing.name.trim(),
                basis: editing.basis.trim(),
                severity: editing.severity,
              })
              setEditing(null)
            })
          }}
        >
          <div className="space-y-1">
            <Label htmlFor={`rule-name-${rule.id}`}>이름</Label>
            <Input
              id={`rule-name-${rule.id}`}
              value={editing.name}
              onChange={(event) => setEditing({ ...editing, name: event.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`rule-basis-${rule.id}`}>근거</Label>
            <Textarea
              id={`rule-basis-${rule.id}`}
              rows={2}
              value={editing.basis}
              onChange={(event) => setEditing({ ...editing, basis: event.target.value })}
            />
          </div>
          <fieldset className="flex gap-4 text-sm">
            <legend className="sr-only">심각도</legend>
            {(['warning', 'info'] as const).map((one) => (
              <label key={one} className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="radio"
                  name={`rule-severity-${rule.id}`}
                  checked={editing.severity === one}
                  onChange={() => setEditing({ ...editing, severity: one })}
                />
                {one === 'warning' ? '경고' : '주의'}
              </label>
            ))}
          </fieldset>
          <p className="text-muted-foreground text-xs">
            조건을 바꾸려면 「목록에서 보기」 에서 조건을 수정해 새 규칙으로 저장하고 이 규칙을
            삭제합니다 — 뜻이 바뀐 규칙은 기준선부터 다시 셉니다.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(null)}>
              취소
            </Button>
            <Button type="submit" size="sm" disabled={busy || !editing.name.trim()}>
              저장
            </Button>
          </div>
        </form>
      )}
      {note && <p className="text-muted-foreground text-xs">{note}</p>}
      {error && <ErrorNotice error={error} />}
      <p className="text-muted-foreground text-xs">
        {rule.created_by && `${rule.created_by} · `}
        {shownDateTime(rule.created_at)}
        {rule.via === 'mcp' && ' · AI 가 사람의 확인을 받고 저장'}
      </p>
      {/* 끝까지 센 확인의 말(넘었다가 내려와 기준선으로 다시 셈 · 알리지 못함)도 — 서버는 그 말을
          모든 것을 보는 사람에게만 싣는다(밤의 전체 수에 따라 서는 말이다). */}
      {rule.last_run?.message && (
        <p className="text-amber-700 dark:text-amber-400 text-xs">{rule.last_run.message}</p>
      )}
      {rule.hidden_note && <p className="text-muted-foreground text-xs">{rule.hidden_note}</p>}
      {rule.is_active && rule.objects.length > 0 ? (
        <ul className="divide-y rounded-md border bg-background">
          {rule.objects.map((one) => (
            <li key={one.id}>
              <Link
                to={`/o/${one.type_slug}/${one.id}`}
                className="hover:bg-muted/60 flex items-baseline justify-between gap-3 px-3 py-1.5"
              >
                <span className="min-w-0 truncate">{one.label}</span>
                <span className="text-muted-foreground shrink-0 text-xs">
                  {one.first_seen_at && `처음 본 때 ${shownDateTime(one.first_seen_at)}`}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        rule.is_active &&
        rule.last_run?.state === 'ok' && (
          <p className="text-muted-foreground text-xs">위반 객체가 없습니다.</p>
        )
      )}
    </div>
  )
}
