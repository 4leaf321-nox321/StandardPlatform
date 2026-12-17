/**
 * 저장 때 경고(ADR 0120 2단계) — 방금 저장한 객체가 맞지 않는 데이터 규칙. 저장은 이미 됐고 막지
 * 않는다. 만들기 창이 닫기 전에 보인다(목록에 머무는 사람은 상세의 위반 띠를 못 본다).
 */

import { ShieldAlert } from 'lucide-react'

import type { RuleWarning } from '@/modules/objects/api'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'

export function RuleWarningsNotice({ warnings, note }: { warnings: RuleWarning[]; note?: string }) {
  if (warnings.length === 0 && !note) return null
  return (
    <Alert className="border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-amber-950/40">
      <ShieldAlert className="size-4 text-amber-600" />
      <AlertTitle>
        {warnings.length > 0
          ? `데이터 규칙 ${warnings.length}개에 맞지 않습니다 — 저장은 됐습니다`
          : '데이터 규칙을 다 확인하지 못했습니다'}
      </AlertTitle>
      <AlertDescription>
        {warnings.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {warnings.map((one) => (
              <li key={one.rule_id}>
                <span className="text-foreground font-medium">{one.name}</span>
                {one.basis && <span className="text-muted-foreground">(근거: {one.basis})</span>}
              </li>
            ))}
          </ul>
        )}
        {note && <p className="text-muted-foreground mt-1 text-xs">{note}</p>}
      </AlertDescription>
    </Alert>
  )
}
