/**
 * 고를 값 다루기 — **이름을 바꾸면 저장된 값도 따라오고, 코드표로 승격할 수 있다.**
 *
 * 위의 「고를 값 (쉼표로)」 칸은 목록을 통째로 다시 적는 자리라, 「스틸」 을 「강」 으로
 * 고치면 정의만 바뀌고 저장된 7개는 「스틸」 로 남는다. 여기서 바꾸면 **함께** 간다.
 *
 * 승격은 목록을 속성 밖 참조 타입으로 꺼내는 것 — 값에 설명·사용 중지·정렬이 생기고,
 * 다른 타입도 같은 코드표를 가리킬 수 있다. 되돌릴 자리(스냅샷)를 남기고 한다.
 *
 * 바꿀 저장값이 많으면(2만 건 넘음) 서버가 ONTOLOGY-0125 로 답한다 — 그때 같은 내용으로 작업을
 * 세워 계획을 받고, 다음 단추는 그 작업을 적용한다(지문이 「미리 본 것과 같은가」 를 지킨다). 키
 * 변경 창(`RenameDialog`)과 같은 무늬다.
 */

import { useState } from 'react'
import { ArrowRight, BookMarked, Loader2, Pencil } from 'lucide-react'

import { jobsApi } from '@/modules/jobs/api'
import type { Job, JobProgress } from '@/modules/jobs/api'
import { ontologyApi } from '@/modules/ontology/api'
import type { ObjectType, PromoteOut, PropertyDef, RenameOptionOut } from '@/modules/ontology/api'
import { ContinueInJobs, useJobWatch } from '@/modules/ontology/jobWatch'
import { ApiError } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'

interface EnumOptionsPanelProps {
  /** 타입의 속성이면 그 타입. */
  type?: ObjectType
  /**
   * 인터페이스의 **공통 속성**이면 그 인터페이스 — 이름을 바꾸면 구현 타입 전부의 저장값이
   * 함께 바뀌고, 코드표 승격은 없다(구현 타입마다 다른 코드표를 가리키면 같은 속성이 아니다).
   */
  interfaceSlug?: string
  property: PropertyDef
  /** 코드표로 쓸 수 있는 타입(kind_class=reference). */
  types: ObjectType[]
  /** 이름을 바꾼 뒤 — 정의를 다시 읽는다. **바뀐 것을 함께 준다**: 이 창이 들고 있는 옛
   *  정의로 「저장」 을 누르면 방금 바꾼 이름이 도로 옛 이름으로 덮인다. */
  onChanged: (renamed?: { from: string; to: string }) => void
  /** 승격이 끝나면 이 창(속성 편집)을 닫는다 — 속성이 더는 enum 이 아니다. */
  onPromoted: () => void
}

export function EnumOptionsPanel({
  type,
  interfaceSlug,
  property,
  types,
  onChanged,
  onPromoted,
}: EnumOptionsPanelProps) {
  const [renaming, setRenaming] = useState<string | null>(null)
  const [promoting, setPromoting] = useState(false)
  // 바꾼 이름을 여기서도 바로 반영한다 — 부모가 정의를 다시 읽기 전에 옛 이름이 남으면
  // 「스틸」 을 또 바꾸려다 「고를 값에 없습니다」 를 본다.
  const [options, setOptions] = useState<string[]>(property.enum_options ?? [])

  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">저장된 선택할 값 다루기</span>
        {type && !interfaceSlug && (
          <Button
            size="xs"
            variant="outline"
            onClick={() => setPromoting(true)}
            disabled={options.length === 0}
          >
            <BookMarked className="mr-1 size-3" />
            코드표로 승격…
          </Button>
        )}
      </div>
      <p className="text-muted-foreground text-xs">
        여기서 이름을 바꾸면 <b>이미 저장된 값도 함께</b> 바뀝니다
        {interfaceSlug ? ' — 구현 타입 전부에서 한 번에' : ''}. 위 칸에서 수정하면 정의만 바뀝니다.
      </p>
      <ul className="space-y-1">
        {options.map((value) => (
          <li key={value} className="flex items-center gap-2 text-sm">
            <span className="flex-1 truncate">{value}</span>
            <Button size="xs" variant="ghost" onClick={() => setRenaming(value)}>
              <Pencil className="mr-1 size-3" />
              이름 변경
            </Button>
          </li>
        ))}
      </ul>

      {renaming !== null && (
        <RenameDialog
          rename={(body) =>
            interfaceSlug
              ? ontologyApi.renameInterfaceOption(interfaceSlug, property.key, body)
              : ontologyApi.renameOption(type?.slug ?? '', property.key, body)
          }
          renameJob={(body) =>
            interfaceSlug
              ? ontologyApi.renameInterfaceOptionJob(interfaceSlug, property.key, body)
              : ontologyApi.renameOptionJob(type?.slug ?? '', property.key, body)
          }
          from={renaming}
          onClose={() => setRenaming(null)}
          onDone={(to) => {
            const from = renaming
            setRenaming(null)
            setOptions((current) => current.map((one) => (one === from ? to : one)))
            onChanged({ from, to })
          }}
        />
      )}
      {promoting && type && (
        <PromoteDialog
          type={type}
          property={property}
          books={types.filter((one) => one.kind_class === 'reference' && one.is_active)}
          onClose={() => setPromoting(false)}
          onDone={() => {
            setPromoting(false)
            onPromoted()
          }}
        />
      )}
    </div>
  )
}

/** 값이 많아 작업으로 가라는 답인가(ONTOLOGY-0125). */
function asJob(caught: unknown): boolean {
  return caught instanceof ApiError && caught.code.endsWith('ONTOLOGY-0125')
}

/** 작업을 기다리는 창의 몫 — 계획 작업 번호, 진행, 그 작업을 끝까지 따라가기. */
function useCodebookJob() {
  /** 계획이 작업으로 섰으면 그 작업 — 적용은 그 작업을 적용한다. */
  const [planJob, setPlanJob] = useState<string | null>(null)
  const [progress, setProgress] = useState<JobProgress | null>(null)
  const watch = useJobWatch()

  async function follow<T>(started: Job): Promise<T> {
    const done = await watch.wait(started.id, (job) => setProgress(job.progress))
    setProgress(null)
    if (done.status !== 'done' || !done.result) {
      throw new Error(done.error ?? '작업이 끝나지 않았습니다.')
    }
    return done.result as unknown as T
  }

  return { planJob, setPlanJob, progress, setProgress, watch, follow }
}

/** 작업으로 진행하는 동안의 한 줄 — 단계와 건수. */
function JobProgressLine({ progress }: { progress: JobProgress | null }) {
  if (!progress) return null
  return (
    <p className="text-muted-foreground flex items-center gap-1.5 text-xs">
      <Loader2 className="size-3.5 animate-spin" />
      값이 많아 작업으로 진행합니다 — {progress.stage || '대기'}{' '}
      {progress.total > 0 &&
        `${progress.done.toLocaleString()} / ${progress.total.toLocaleString()}`}
    </p>
  )
}

interface RenameDialogProps {
  /** 계획(`apply=false`)과 적용을 같은 길로 — 타입의 속성이면 그 타입만, 공통 속성이면 구현 타입
   *  전부. */
  rename: (body: { from: string; to: string; apply: boolean }) => Promise<RenameOptionOut>
  /** 값이 많아(ONTOLOGY-0125) 요청 안에서 안 끝날 때 — 같은 내용의 계획 작업을 세운다. */
  renameJob: (body: { from: string; to: string; apply: boolean }) => Promise<Job>
  from: string
  onClose: () => void
  /** 바뀐 새 이름. */
  onDone: (to: string) => void
}

function RenameDialog({ rename, renameJob, from, onClose, onDone }: RenameDialogProps) {
  const [to, setTo] = useState(from)
  const [plan, setPlan] = useState<RenameOptionOut | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const { planJob, setPlanJob, progress, setProgress, watch, follow } = useCodebookJob()

  async function call(apply: boolean): Promise<RenameOptionOut> {
    const body = { from, to: to.trim(), apply }
    try {
      return await rename(body)
    } catch (caught) {
      // 값이 많다 — 요청 안에서 안 끝나 작업으로 계획한다(적용은 그 작업으로).
      if (!asJob(caught)) throw caught
      const started = await renameJob({ ...body, apply: false })
      const planned = await follow<RenameOptionOut>(started)
      setPlanJob(started.id)
      return planned
    }
  }

  async function run(apply: boolean) {
    setBusy(true)
    setError(null)
    const viaJob = apply && planJob !== null
    try {
      const result = viaJob
        ? await follow<RenameOptionOut>(await jobsApi.apply(planJob))
        : await call(apply)
      setPlan(result)
      if (result.applied) onDone(result.to_value)
    } catch (caught) {
      // 「작업 화면에서 계속 보기」 · 닫힘으로 기다림을 멈췄다 — 작업은 서버에서 계속 돈다.
      if (watch.stopped()) return
      setProgress(null)
      // 작업의 적용이 멈췄다(미리 본 뒤 바뀜 등) — 그 계획으로 다시 적용하지 않게 비운다.
      if (viaJob) {
        setPlan(null)
        setPlanJob(null)
      }
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  const changed = to.trim() !== '' && to.trim() !== from
  const previewed = plan !== null && plan.to_value === to.trim() && plan.errors.length === 0

  return (
    // 기다리는 동안은 Esc · X · 바깥 클릭으로 닫히지 않는다(`jobWatch`).
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>「{from}」 이름 변경</DialogTitle>
          <DialogDescription>
            정의의 선택할 값과, 이 값을 가진 객체의 저장값이 함께 바뀝니다.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="rename-to">새 이름</Label>
            <Input
              id="rename-to"
              autoFocus
              value={to}
              onChange={(event) => {
                setTo(event.target.value)
                setPlan(null)
                setPlanJob(null)
              }}
            />
          </div>
          {plan && plan.errors.length > 0 && (
            <ul className="text-destructive space-y-0.5 text-sm">
              {plan.errors.map((one) => (
                <li key={one}>{one}</li>
              ))}
            </ul>
          )}
          {previewed && (
            <p className="text-sm">
              <Badge variant="secondary">저장된 값 {plan.objects_with_value}개</Badge> 가 「
              {plan.to_value}」 으로 함께 바뀝니다. 객체마다 변경 이력에 남습니다.
            </p>
          )}
          {previewed && plan.restrictions > 0 && (
            <p className="text-sm">
              <Badge variant="secondary">열람 제한 규칙 {plan.restrictions}개</Badge> 의 값도 「
              {plan.to_value}」 으로 함께 바뀝니다 — 가리던 객체는 그대로 가려집니다.
            </p>
          )}
          <JobProgressLine progress={progress} />
          {error && <ErrorNotice error={error} />}
        </div>
        <DialogFooter>
          {watch.running ? (
            <ContinueInJobs
              job={watch.running}
              onLeave={() => {
                watch.stop()
                onClose()
              }}
            />
          ) : (
            <Button variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
          )}
          {!previewed ? (
            <Button disabled={!changed || busy} onClick={() => void run(false)}>
              {busy && <Loader2 className="mr-1 size-3.5 animate-spin" />}몇 개가 바뀌는지 보기
            </Button>
          ) : (
            <Button disabled={busy} onClick={() => void run(true)}>
              {busy && <Loader2 className="mr-1 size-3.5 animate-spin" />}
              바꾸기 — 저장값 {plan.objects_with_value}개 포함
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface PromoteDialogProps {
  type: ObjectType
  property: PropertyDef
  books: ObjectType[]
  onClose: () => void
  onDone: () => void
}

/** 코드표로 승격 — 새로 만들거나 있는 것에 붙인다. 계획을 보고 누른다. */
function PromoteDialog({ type, property, books, onClose, onDone }: PromoteDialogProps) {
  const [mode, setMode] = useState<'new' | 'existing'>(books.length > 0 ? 'existing' : 'new')
  const [target, setTarget] = useState(books[0]?.slug ?? '')
  const [newSlug, setNewSlug] = useState(`${property.key}_book`)
  const [newLabel, setNewLabel] = useState(property.label)
  const [plan, setPlan] = useState<PromoteOut | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const { planJob, setPlanJob, progress, setProgress, watch, follow } = useCodebookJob()

  /** 무엇이든 고치면 계획은 옛것이다 — 다시 보게 한다. */
  const stale = () => {
    setPlan(null)
    setPlanJob(null)
  }

  const body = (apply: boolean) =>
    mode === 'existing'
      ? { target_type_slug: target, apply }
      : { new_slug: newSlug.trim(), new_label: newLabel.trim(), apply }

  async function call(apply: boolean): Promise<PromoteOut> {
    try {
      return await ontologyApi.promoteProperty(type.slug, property.key, body(apply))
    } catch (caught) {
      // 옮길 값이 많다 — 요청 안에서 안 끝나 작업으로 계획한다(적용은 그 작업으로).
      if (!asJob(caught)) throw caught
      const started = await ontologyApi.promotePropertyJob(type.slug, property.key, body(false))
      const planned = await follow<PromoteOut>(started)
      setPlanJob(started.id)
      return planned
    }
  }

  async function run(apply: boolean) {
    setBusy(true)
    setError(null)
    const viaJob = apply && planJob !== null
    try {
      const result = viaJob
        ? await follow<PromoteOut>(await jobsApi.apply(planJob))
        : await call(apply)
      setPlan(result)
      if (result.applied) onDone()
    } catch (caught) {
      if (watch.stopped()) return
      setProgress(null)
      if (viaJob) stale()
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  const ready = mode === 'existing' ? Boolean(target) : Boolean(newSlug.trim() && newLabel.trim())
  const canApply = plan !== null && !plan.applied && plan.errors.length === 0
  const moved = plan ? plan.options.reduce((sum, one) => sum + one.objects_with_value, 0) : 0

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>「{property.label}」 을 코드표로 승격</DialogTitle>
          <DialogDescription>
            선택할 값마다 객체가 생기고, 저장된 문자열이 그 객체를 가리키게 바뀝니다. 이 속성은
            「객체 참조」 가 됩니다. 정의는 스냅샷으로 되돌릴 수 있지만{' '}
            <b>옮긴 값은 안 돌아옵니다</b>— 계획을 보고 클릭하세요.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3 text-sm">
          <div className="flex gap-2">
            <label className="flex cursor-pointer items-center gap-1.5">
              <input
                type="radio"
                checked={mode === 'existing'}
                disabled={books.length === 0}
                onChange={() => {
                  setMode('existing')
                  stale()
                }}
              />
              기존 코드표에 연결
            </label>
            <label className="flex cursor-pointer items-center gap-1.5">
              <input
                type="radio"
                checked={mode === 'new'}
                onChange={() => {
                  setMode('new')
                  stale()
                }}
              />
              새 코드표 생성
            </label>
          </div>
          {mode === 'existing' ? (
            <Select
              value={target}
              onValueChange={(next) => {
                setTarget(next)
                stale()
              }}
            >
              <SelectTrigger size="sm" className="w-full">
                <SelectValue placeholder="코드표 선택" />
              </SelectTrigger>
              <SelectContent>
                {books.map((one) => (
                  <SelectItem key={one.slug} value={one.slug}>
                    {one.label} <span className="text-muted-foreground">({one.object_count})</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <Label htmlFor="promote-slug">slug</Label>
                <Input
                  id="promote-slug"
                  value={newSlug}
                  onChange={(event) => {
                    setNewSlug(event.target.value)
                    stale()
                  }}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="promote-label">이름</Label>
                <Input
                  id="promote-label"
                  value={newLabel}
                  onChange={(event) => {
                    setNewLabel(event.target.value)
                    stale()
                  }}
                />
              </div>
            </div>
          )}

          {plan && (
            <div className="space-y-2">
              <p>
                {plan.target_new ? '새 코드표' : '있는 코드표'} <b>{plan.target_label}</b> (
                {plan.target_slug})
              </p>
              <table className="w-full text-xs">
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="py-1 text-left font-normal">값</th>
                    <th className="py-1 text-left font-normal">코드표에</th>
                    <th className="py-1 text-right font-normal">옮길 저장값</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.options.map((one) => (
                    <tr key={one.value} className="border-t">
                      <td className="py-1">{one.value}</td>
                      <td className="py-1">
                        <Badge variant={one.action === 'create' ? 'default' : 'outline'}>
                          {one.action === 'create' ? '새로 만듦' : '있는 것에 붙임'}
                        </Badge>
                      </td>
                      <td className="py-1 text-right tabular-nums">{one.objects_with_value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {plan.errors.length > 0 && (
                <ul className="text-destructive space-y-0.5">
                  {plan.errors.map((one) => (
                    <li key={one}>{one}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <JobProgressLine progress={progress} />
          {error && <ErrorNotice error={error} />}
        </div>

        <DialogFooter>
          {watch.running ? (
            <ContinueInJobs
              job={watch.running}
              onLeave={() => {
                watch.stop()
                onClose()
              }}
            />
          ) : (
            <Button variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
          )}
          {!canApply ? (
            <Button disabled={!ready || busy} onClick={() => void run(false)}>
              {busy && <Loader2 className="mr-1 size-3.5 animate-spin" />}
              계획 보기
            </Button>
          ) : (
            <Button disabled={busy} onClick={() => void run(true)}>
              {busy ? (
                <Loader2 className="mr-1 size-3.5 animate-spin" />
              ) : (
                <ArrowRight className="mr-1 size-3.5" />
              )}
              승격 — 저장값 {moved}개 옮김
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
