/**
 * 이관 꾸러미의 계획 — 어디서 왔나 · 절마다 몇 건 · 정의 · 타입마다 · 번호 충돌 · 오류 · 경고.
 *
 * 부서 지정(이 설치에 없는 부서)은 고르는 자리라 가져오기 화면이 따로 그린다. 적용의 결과(절마다
 * 만든 · 수정한 · 그대로)도 여기서 그린다 — 계획과 같은 표 모양이어야 견줘 읽힌다.
 */

import { AlertTriangle } from 'lucide-react'

import { PLAN_SECTIONS, SECTION_LABEL } from '@/modules/migration/api'
import type { MigrationApplyResult, MigrationPlan } from '@/modules/migration/api'
import { ImportPlanView } from '@/modules/ontology/ImportPlanView'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'
import { shownDateTime } from '@/shared/lib/datetime'

/**
 * 번호 충돌의 종류(`planner` 의 `found.conflict`) — 모르는 것은 이름 그대로. `managed` 는 타입만이
 * 아니라 관계 종류 · 문서 · 첨부의 주인이 원천 잠금일 때도 온다.
 */
const CONFLICT_LABEL: Record<string, string> = {
  object_type: '객체 — 다른 타입',
  object_key: '객체 — 식별자',
  duplicate: '꾸러미 안 번호 중복',
  type: '타입',
  managed: '원천 잠금',
  relation: '관계',
  attachment: '첨부',
}

function Count({ value }: { value: number }) {
  return (
    <TableCell
      className={
        value === 0 ? 'text-muted-foreground text-right tabular-nums' : 'text-right tabular-nums'
      }
    >
      {value.toLocaleString()}
    </TableCell>
  )
}

export function MigrationPlanView({ plan }: { plan: MigrationPlan }) {
  const definitionChanges = (plan.definitions?.changes ?? []).filter(
    (one) => one.action !== 'unchanged',
  ).length
  return (
    <div className="space-y-4">
      {plan.source && (
        <dl
          className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm"
          aria-label="내보낸 인스턴스"
        >
          <dt className="text-muted-foreground">내보낸 인스턴스</dt>
          <dd>
            {plan.source.app_name || plan.source.app_slug}
            {plan.source.app_slug && (
              <span className="text-muted-foreground ml-1 font-mono text-xs">
                ({plan.source.app_slug})
              </span>
            )}
          </dd>
          <dt className="text-muted-foreground">판</dt>
          <dd className="font-mono text-xs leading-5">{plan.source.version || '—'}</dd>
          <dt className="text-muted-foreground">내보낸 때</dt>
          <dd>{plan.source.exported_at ? shownDateTime(plan.source.exported_at) : '—'}</dd>
        </dl>
      )}

      {plan.errors.length > 0 && (
        <div
          className="border-destructive/40 bg-destructive/5 space-y-1 rounded border p-3"
          role="alert"
        >
          <p className="text-destructive text-sm font-medium">
            오류가 있어 적용할 수 없습니다 — 아무것도 바꾸지 않습니다.
          </p>
          {plan.errors.map((one) => (
            <p key={one} className="text-destructive text-xs">
              {one}
            </p>
          ))}
        </div>
      )}

      {plan.warnings.length > 0 && (
        <div className="space-y-1 rounded border border-amber-500/40 bg-amber-500/5 p-3">
          <p className="flex items-center gap-1.5 text-sm font-medium text-amber-700 dark:text-amber-400">
            <AlertTriangle className="size-4" />
            적용은 되지만, 읽고 판단하세요
          </p>
          {plan.warnings.map((one) => (
            <p key={one} className="text-xs text-amber-700 dark:text-amber-400">
              {one}
            </p>
          ))}
        </div>
      )}

      <section className="space-y-2" aria-label="절마다">
        <h3 className="text-sm font-semibold">데이터</h3>
        <div className="rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>무엇</TableHead>
                <TableHead className="text-right">새로</TableHead>
                <TableHead className="text-right">고침</TableHead>
                <TableHead className="text-right">그대로</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {PLAN_SECTIONS.map((key) => (
                <TableRow key={key}>
                  <TableCell>{SECTION_LABEL[key]}</TableCell>
                  <Count value={plan.counts[key].create} />
                  <Count value={plan.counts[key].update} />
                  <Count value={plan.counts[key].unchanged} />
                </TableRow>
              ))}
              {plan.extras.map((one) => (
                <TableRow key={one.key}>
                  <TableCell>{SECTION_LABEL[one.key] ?? one.key}</TableCell>
                  <Count value={one.counts.create} />
                  <Count value={one.counts.update} />
                  <Count value={one.counts.unchanged} />
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>

      {plan.conflicts.length > 0 && (
        <section className="space-y-2" aria-label="번호 충돌">
          <h3 className="text-destructive text-sm font-semibold">
            번호 충돌 {Math.max(plan.conflictsTotal, plan.conflicts.length).toLocaleString()}건
          </h3>
          <p className="text-muted-foreground text-xs">
            꾸러미의 것을 이 설치의 어느 것에 맞출지 정할 수 없거나 맞추면 안 되는 것입니다(같은
            번호의 다른 타입 객체 · 같은 식별자의 객체 여럿 · 꾸러미 안에서 같은 번호가 둘 이상 ·
            원천 잠금인 타입 · 관계 종류 등). 하나라도 있으면 적용할 수 없습니다.
            {plan.conflictsTotal > plan.conflicts.length &&
              ` 앞의 ${plan.conflicts.length.toLocaleString()}건만 표시합니다.`}
          </p>
          <div className="rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>무엇</TableHead>
                  <TableHead>번호</TableHead>
                  <TableHead>내용</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plan.conflicts.map((one) => (
                  <TableRow key={`${one.kind}:${one.id}`}>
                    <TableCell>{CONFLICT_LABEL[one.kind] ?? one.kind}</TableCell>
                    <TableCell className="font-mono text-xs">{one.id}</TableCell>
                    <TableCell className="text-destructive text-xs">{one.message}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}

      <section className="space-y-2" aria-label="정의">
        <h3 className="text-sm font-semibold">
          정의
          <span className="text-muted-foreground ml-2 text-xs font-normal">
            {plan.definitions
              ? `바뀌는 것 ${definitionChanges.toLocaleString()}개 — 추가 · 수정만 합니다(삭제하지 않습니다)`
              : '꾸러미에 정의가 없습니다'}
          </span>
        </h3>
        {plan.definitions && <ImportPlanView plan={plan.definitions} />}
      </section>

      {plan.types.length > 0 && (
        <section className="space-y-2" aria-label="타입마다">
          <h3 className="text-sm font-semibold">타입마다 (객체)</h3>
          <div className="rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>타입</TableHead>
                  <TableHead className="text-right">새로</TableHead>
                  <TableHead className="text-right">고침</TableHead>
                  <TableHead className="text-right">그대로</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plan.types.map((one) => (
                  <TableRow key={one.slug}>
                    <TableCell>
                      {one.label}
                      <span className="text-muted-foreground ml-1 font-mono text-xs">
                        {one.slug}
                      </span>
                    </TableCell>
                    <Count value={one.create} />
                    <Count value={one.update} />
                    <Count value={one.unchanged} />
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}
    </div>
  )
}

/** 적용 작업의 결과 — 절마다 만든 · 수정한 · 그대로, 그리고 경고. */
export function MigrationApplyView({ result }: { result: MigrationApplyResult }) {
  const recompute = result.recompute
  const recomputed = recompute
    ? [
        ...(recompute.metrics.length > 0
          ? [`지표 ${recompute.metrics.length.toLocaleString()}개`]
          : []),
        ...(recompute.semantic ? ['뜻으로 찾기'] : []),
        ...(recompute.graphMap ? ['지식 그래프 지도'] : []),
      ]
    : []
  return (
    <div className="space-y-3">
      {result.sections.length > 0 && (
        <div className="rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>무엇</TableHead>
                <TableHead className="text-right">새로</TableHead>
                <TableHead className="text-right">고침</TableHead>
                <TableHead className="text-right">그대로</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.sections.map((one) => (
                <TableRow key={one.key}>
                  <TableCell>{SECTION_LABEL[one.key] ?? one.key}</TableCell>
                  <Count value={one.counts.created} />
                  <Count value={one.counts.updated} />
                  <Count value={one.counts.unchanged} />
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {result.warnings.length > 0 && (
        <div className="space-y-1 rounded border border-amber-500/40 bg-amber-500/5 p-3">
          {result.warnings.map((one) => (
            <p key={one} className="text-xs text-amber-700 dark:text-amber-400">
              {one}
            </p>
          ))}
        </div>
      )}
      {recomputed.length > 0 && (
        <p className="text-muted-foreground text-xs">
          다시 계산을 예약했습니다 — {recomputed.join(' · ')}. 끝날 때까지 그 값은 적용 전의
          것입니다(「내 활동 › 작업」 에서 확인).
        </p>
      )}
      {result.snapshotId && (
        <p className="text-muted-foreground text-xs">
          적용 직전의 정의를 「온톨로지 › 가져오기·이력」 의 정의 이력에 남겼습니다.
        </p>
      )}
    </div>
  )
}
