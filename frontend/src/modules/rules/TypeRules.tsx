/**
 * 정의 › 타입의 「데이터 규칙」(ADR 0120) — 그 타입에 걸린 규칙(AI 스키마의 `rules` 와 같은 것).
 *
 * 속성을 바꾸는 사람이 그 속성을 쓰는 규칙을 본다 — 키 · slug 변경은 규칙의 조건도 함께 바꾸고,
 * 속성 삭제 · 종류 변경은 미리 보기가 「깨집니다」 를 알린다. 규칙이 없으면(또는 읽지 못하면)
 * 아무것도 그리지 않는다 — 곁가지 정보라 창의 본일을 가리지 않는다.
 */

import { Link } from 'react-router-dom'

import { ruleApi } from '@/modules/rules/api'
import { useResource } from '@/shared/hooks/useResource'

export function TypeRules({ typeSlug }: { typeSlug: string }) {
  const found = useResource(() => ruleApi.list(typeSlug), [typeSlug])
  const rules = found.data?.rules ?? []
  if (rules.length === 0) return null
  return (
    <section className="space-y-2 border-t pt-3">
      <h3 className="text-sm font-medium">데이터 규칙 {rules.length}개</h3>
      <ul className="divide-y rounded-md border text-sm">
        {rules.map((rule) => (
          <li key={rule.id} className="flex items-baseline justify-between gap-3 px-3 py-1.5">
            <span className="min-w-0">
              <span className="font-medium">{rule.name}</span>
              <span className="text-muted-foreground ml-2 text-xs">
                {rule.summary} · {rule.workspace_label ?? '전사'}
                {!rule.is_active && ' · 비활성'}
              </span>
            </span>
            <span className="text-muted-foreground shrink-0 text-xs">
              {rule.violations === null ? '—' : `위반 ${rule.violations.toLocaleString()}건`}
            </span>
          </li>
        ))}
      </ul>
      <p className="text-muted-foreground text-xs">
        <Link to="/quality#data-rules" className="underline">
          데이터 품질
        </Link>
        에서 수정 · 비활성화 · 삭제합니다.
      </p>
    </section>
  )
}
