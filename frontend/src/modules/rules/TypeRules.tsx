/**
 * 정의 › 타입의 「데이터 규칙」(ADR 0120) — 그 타입에 걸린 규칙(AI 스키마의 `rules` 와 같은 것).
 * 비활성인 것도 함께 보인다.
 *
 * 속성을 바꾸는 사람이 그 속성을 쓰는 규칙을 본다 — 키 · slug 변경은 규칙의 조건도 함께 바꾸고,
 * 속성 삭제 · 종류 변경은 미리 보기가 「깨집니다」 를 알린다.
 *
 * **규칙은 여기서 만들지 않는다** — 목록에 건 조건으로 만든다. 그래서 비었을 때 그 길을 적는다(탭
 * 하나를 차지하므로 아무것도 안 그리면 고장으로 읽힌다, ADR 0125).
 */

import { Link } from 'react-router-dom'

import { ruleApi } from '@/modules/rules/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { useResource } from '@/shared/hooks/useResource'

export function TypeRules({ typeSlug }: { typeSlug: string }) {
  const found = useResource(() => ruleApi.list(typeSlug), [typeSlug])
  const rules = found.data?.rules ?? []
  if (found.error) return <ErrorNotice error={found.error} />
  if (!found.data) return null
  if (rules.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        이 타입에는 데이터 규칙이 없습니다. 있으면 안 되는 것을 규칙으로 두면(예: 양산인데 규격서가
        비어 있음) 밤마다 확인해 위반을 「데이터 품질」 에 표시합니다. 추가하려면{' '}
        <Link to={`/o/${typeSlug}`} className="underline">
          이 타입의 목록
        </Link>
        에 그 조건을 추가하고 「뷰」 메뉴의 「데이터 규칙으로 저장」 을 클릭합니다.
      </p>
    )
  }
  return (
    <section className="space-y-2">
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
