/**
 * 객체 상세의 「데이터 규칙 위반」 띠(ADR 0120) — 이 객체가 지금 위반 중인 규칙과 근거.
 *
 * 따로 묻는 경로라 상세 응답의 모양은 그대로다. 보는 사람의 눈으로 다시 센 것만 오고, 없으면
 * 아무것도 띄우지 않는다 — 수정하면 다음 확인에서 빠진다.
 */

import { ShieldAlert } from 'lucide-react'
import { Link } from 'react-router-dom'

import { ruleApi } from '@/modules/rules/api'
import { useResource } from '@/shared/hooks/useResource'

export function RuleViolations({ objectId }: { objectId: string }) {
  const found = useResource(() => ruleApi.ofObject(objectId), [objectId])
  const rows = found.data ?? []
  if (rows.length === 0) return null
  const warning = rows.some((one) => one.severity === 'warning')
  return (
    <div
      role="status"
      className={
        warning
          ? 'space-y-1 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm dark:border-amber-700 dark:bg-amber-950/40'
          : 'bg-muted/40 space-y-1 rounded-md border px-3 py-2 text-sm'
      }
    >
      {rows.map((one) => (
        <p key={one.rule_id} className="flex items-start gap-2">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-600" />
          <span>
            데이터 규칙 위반 — <span className="font-medium">{one.name}</span>
            {one.basis && <span className="text-muted-foreground">(근거: {one.basis})</span>}
          </span>
        </p>
      ))}
      <p className="text-muted-foreground text-xs">
        수정하면 다음 확인에서 빠집니다.{' '}
        <Link to="/quality#data-rules" className="underline">
          데이터 규칙
        </Link>
      </p>
    </div>
  )
}
