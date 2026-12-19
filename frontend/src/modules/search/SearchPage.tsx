/**
 * 검색 — **타입을 모르는 사람이 서는 자리.**
 *
 * 목록은 타입마다 따로다. 그런데 무엇을 찾을 때 그것이 어느 타입인지 아는 경우는
 * 드물다 — 알았다면 이미 그 목록에 가 있었을 것이다.
 *
 * ## 주소가 곧 상태다
 *
 * `?q=` 와 `?type=` 이 주소에 남는다. 찾은 화면을 그대로 복사해 보낼 수 있고,
 * 뒤로가기가 이전 검색으로 돌아간다. 헤더의 칸이 결과를 드롭다운에 떨구지 않고
 * 이 화면으로 넘기는 이유가 그것이다. 뺀 타입 · 묶음(`?exclude_types=` ·
 * `?exclude_groups=`)도 주소에 남는다.
 *
 * ## 어디를 제외하고 찾는다
 *
 * 「스마트폰 군만 빼고」 — 타입 단추 곁의 「제외」 와 「사이드바 묶음 제외」. 제외한 것은 수 · 줄 ·
 * 부서 · 계정 · 뜻이 가까운 것에서 함께 빠지고, 「제외한 것」 줄에 서서 하나씩 「제외 해제」 한다.
 *
 * ## 왜 걸렸는지 함께 보여 준다
 *
 * 「Ansys」 를 쳤는데 이름에 그 글자가 없는 줄이 나오면 사람은 그것을 오류로 읽는다.
 * 별칭으로 걸렸다면 그 별칭을 적는다 — 그러면 같은 결과가 답이 된다.
 */

import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { BookOpen, Loader2, MessagesSquare, Minus, Search, Sparkles, X } from 'lucide-react'

import { ontologyApi } from '@/modules/ontology/api'
import type { ListView, PropertyDef } from '@/modules/ontology/api'
import { searchApi } from '@/modules/search/api'
import type { SearchDefinition, SearchResult } from '@/modules/search/api'
import { conditionKey } from '@/modules/objects/urlConditions'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { Pagination } from '@/shared/components/Pagination'
import { TypeIcon } from '@/shared/components/TypeIcon'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { shownDateTime } from '@/shared/lib/datetime'
import { useResource } from '@/shared/hooks/useResource'
import { cn } from '@/shared/lib/utils'

const MATCHED: Record<string, string> = {
  label: '이름',
  key: '식별자',
  alias: '별칭',
}

export default function SearchPage() {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const type = params.get('type')
  const offset = Number(params.get('offset') ?? 0)
  const excludeTypes = params.getAll('exclude_types')
  const excludeGroups = params.getAll('exclude_groups')
  /** 뺀 것의 한 줄 이름 — 배열은 그릴 때마다 새것이라 효과의 의존으로 이것을 쓴다. */
  const excludeKey = JSON.stringify([excludeTypes, excludeGroups])
  /** 찾기에 실을 뺀 것 — 없으면 아무것도 안 싣는다(전과 같은 요청). */
  function dropOptions(): { excludeTypes?: string[]; excludeGroups?: string[] } {
    const [dropTypes, dropGroups] = JSON.parse(excludeKey) as [string[], string[]]
    return {
      ...(dropTypes.length ? { excludeTypes: dropTypes } : {}),
      ...(dropGroups.length ? { excludeGroups: dropGroups } : {}),
    }
  }
  /** 사이드바 묶음 — 「사이드바 묶음 제외」 의 고를 거리. 못 받으면 그 고르기만 안 선다. */
  const groups = useResource(() => ontologyApi.groups(), [])
  /**
   * 좁힌 타입의 목록이 무엇으로 찾나(`list_view.search`) — 「목록에서 보기」 옆에, 목록이 다른
   * 칸으로 찾아 수가 다를 수 있으면 말한다(ADR 0117). 못 받으면 그 말만 안 선다.
   */
  const listSearch = useResource(
    () =>
      type
        ? Promise.all([ontologyApi.types(), ontologyApi.properties(type)]).then(
            ([types, properties]) =>
              listSearchNote(types.find((one) => one.slug === type)?.list_view, properties),
          )
        : Promise.resolve(null),
    [type],
  )

  // 칸에 친 글자는 따로 든다 — 한 글자 칠 때마다 주소를 바꾸면 뒤로가기가
  // 글자 수만큼 쌓여 이전 검색으로 못 돌아간다.
  const [typed, setTyped] = useState(q)
  const [data, setData] = useState<SearchResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  /**
   * **안 좁힌 결과의 타입별 수 · 전체 수** — 이 말(`q`)에 대해.
   *
   * 서버는 좁히면 `types` 를 그 타입 하나로 줄이고 `total` 도 그 타입의 수로 준다. 그것을 그대로
   * 쓰던 때는 타입을 고르는 순간 「전체 N」 이 좁힌 수가 되고 다른 타입 단추가 사라져, 옆 타입으로
   * 옮기려면 「전체」 로 돌아갔다 와야 했다(2026-10-08). 그래서 안 좁힌 결과를 들고 있는다.
   */
  const [overview, setOverview] = useState<{
    q: string
    excluded: string
    result: SearchResult
  } | null>(null)

  useEffect(() => setTyped(q), [q])

  useEffect(() => {
    if (!q) {
      setData(null)
      return
    }
    let cancelled = false
    setLoading(true)
    searchApi
      // 뜻이 가까운 것도 — 첫 쪽에만(서버가 쪽을 넘기면 안 붙인다).
      .find(q, { type, offset, meaning: true, ...dropOptions() })
      .then((found) => {
        if (cancelled) return
        setData(found)
        setError(null)
        if (!type) setOverview({ q, excluded: excludeKey, result: found })
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [q, type, offset, excludeKey])

  // 좁힌 주소로 바로 들어왔으면(링크 · 새로 고침) 안 좁힌 수를 한 번 따로 묻는다.
  const known = overview?.q === q && overview.excluded === excludeKey
  useEffect(() => {
    if (!q || !type || known) return
    let cancelled = false
    const drop = dropOptions()
    ;(Object.keys(drop).length ? searchApi.find(q, drop) : searchApi.find(q))
      .then((found) => {
        if (!cancelled) setOverview({ q, excluded: excludeKey, result: found })
      })
      .catch(() => {
        // 못 받으면 좁힌 결과의 단추로 남는다 — 목록 자체는 이미 섰다.
      })
    return () => {
      cancelled = true
    }
  }, [q, type, known, excludeKey])
  /** 타입 단추 · 「전체」 의 수 — 안 좁힌 결과가 있으면 그것, 아직이면 지금 결과. */
  const counted = known ? overview.result : data
  /** 섞어 볼 때 걸린 것 전부 — 쪽을 넘겨 닿는 객체 줄(`total`)과 첫 쪽에 얹는 부서 · 계정
   *  (`projected`). 기록은 따로 말한다. */
  const everything = (one: SearchResult) => one.total + (one.projected ?? 0)

  function go(next: {
    q?: string
    type?: string | null
    offset?: number
    excludeTypes?: string[]
    excludeGroups?: string[]
  }) {
    const copy = new URLSearchParams()
    const word = next.q ?? q
    if (word) copy.set('q', word)
    const narrowed = next.type === undefined ? type : next.type
    if (narrowed) copy.set('type', narrowed)
    if (next.offset) copy.set('offset', String(next.offset))
    // 뺀 것은 새로 찾아도 남는다 — 「스마트폰 빼고」 를 정해 두고 말을 바꿔 가며 찾는다.
    for (const one of next.excludeTypes ?? excludeTypes) copy.append('exclude_types', one)
    for (const one of next.excludeGroups ?? excludeGroups) copy.append('exclude_groups', one)
    setParams(copy)
  }

  /** 이 타입을 빼고 다시 찾는다 — 그 타입으로 좁혀 있었으면 좁힘도 푼다. */
  function dropType(slug: string) {
    go({
      type: type === slug ? null : undefined,
      offset: 0,
      excludeTypes: [...excludeTypes.filter((one) => one !== slug), slug],
    })
  }

  /** 뺀 것의 이름 — 답이 말한 것(`excluded`), 아직 없으면 slug. */
  const dropLabel = new Map((data?.excluded ?? []).map((one) => [`${one.kind}:${one.slug}`, one]))
  const dropped = [
    ...excludeTypes.map((slug) => {
      const said = dropLabel.get(`type:${slug}`) ?? dropLabel.get(`interface:${slug}`)
      return {
        slug,
        group: false,
        label: said ? `${said.label}${said.kind === 'interface' ? ' (인터페이스)' : ''}` : slug,
      }
    }),
    ...excludeGroups.map((slug) => {
      const said = dropLabel.get(`group:${slug}`)
      return { slug, group: true, label: `${said?.label ?? slug} (사이드바 묶음)` }
    }),
  ]
  const groupChoices = (groups.data ?? []).filter((one) => !excludeGroups.includes(one.slug))

  const tooShort = Boolean(q) && data !== null && q.length < data.min_query
  const posts = data && !type ? (data.posts ?? []) : []
  const definitions = data && !type ? (data.definitions ?? []) : []
  const meaning = data?.meaning ?? []

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="검색"
        description={
          '타입을 가리지 않고 이름·식별자·별칭으로 찾습니다. 띄어 쓴 낱말은 모두 포함된 것을 찾습니다. 볼 수 있는 것만 나옵니다. 게시판 글은 제목·본문으로 함께 찾습니다.' +
          // 뜻으로 찾기가 꺼진 설치(대상 타입 없음 · 임베딩 끔)에서는 말하지 않는다 — 찾기 전에는
          // 모르므로 조건으로 말한다.
          (data?.meaning_state === 'off'
            ? ''
            : ' 뜻으로 찾기가 켜져 있으면 관리자가 대상으로 지정한 타입에서 글자가 달라도 뜻이 가까운 것을 함께 표시합니다.')
        }
      />

      <form
        className="mb-4 flex gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          go({ q: typed, type: null, offset: 0 })
        }}
      >
        <div className="relative flex-1">
          <Search className="text-muted-foreground absolute top-1/2 left-2 size-4 -translate-y-1/2" />
          <Input
            autoFocus
            className="pl-8"
            value={typed}
            placeholder="이름·식별자·별칭"
            aria-label="찾을 말"
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
        <Button type="submit" disabled={loading}>
          {loading ? <Loader2 className="size-4 animate-spin" /> : '검색'}
        </Button>
      </form>

      <ErrorNotice error={error} />

      {counted && counted.types.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          {/* **타입마다 몇 건인지가 곧 좁히는 단추다.** 상한에 걸렸을 때 나머지가
              어디 있는지 이것만이 말해 준다. 좁힌 뒤에도 그대로 선다 — 옆 타입으로 바로 옮긴다. */}
          <Button
            variant={type ? 'outline' : 'secondary'}
            size="sm"
            onClick={() => go({ type: null, offset: 0 })}
          >
            전체 {everything(counted)}
          </Button>
          {counted.types.map((one) => (
            <span key={one.type_slug} className="inline-flex">
              <Button
                variant={type === one.type_slug ? 'secondary' : 'outline'}
                size="sm"
                className="rounded-r-none"
                onClick={() => go({ type: one.type_slug, offset: 0 })}
              >
                <TypeIcon name={one.icon} />
                {one.type_label} {one.count}
                {one.usage === 'log' && (
                  <span className="text-muted-foreground rounded border px-1 text-[10px]">
                    기록
                  </span>
                )}
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="rounded-l-none border-l-0 px-1.5"
                aria-label={`${one.type_label} 제외`}
                title={`${one.type_label} 제외하고 검색`}
                onClick={() => dropType(one.type_slug)}
              >
                <Minus className="size-3.5" />
              </Button>
            </span>
          ))}
        </div>
      )}
      {q && (dropped.length > 0 || groupChoices.length > 0) && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          {dropped.length > 0 && <span className="text-muted-foreground">제외한 것</span>}
          {dropped.map((one) => (
            <span
              key={`${one.group ? 'g' : 't'}:${one.slug}`}
              className="bg-muted inline-flex items-center gap-1 rounded-full py-0.5 pr-1 pl-2.5 text-xs"
            >
              {one.label}
              <button
                type="button"
                className="hover:bg-background rounded-full p-0.5"
                aria-label={`${one.label} 제외 해제`}
                title="제외 해제"
                onClick={() =>
                  go(
                    one.group
                      ? { offset: 0, excludeGroups: excludeGroups.filter((x) => x !== one.slug) }
                      : { offset: 0, excludeTypes: excludeTypes.filter((x) => x !== one.slug) },
                  )
                }
              >
                <X className="size-3" />
              </button>
            </span>
          ))}
          {groupChoices.length > 0 && (
            <select
              aria-label="사이드바 묶음 제외"
              className="border-input bg-background h-7 rounded-md border px-2 text-xs"
              value=""
              onChange={(event) => {
                const slug = event.target.value
                if (slug) go({ offset: 0, excludeGroups: [...excludeGroups, slug] })
              }}
            >
              <option value="">사이드바 묶음 제외…</option>
              {groupChoices.map((one) => (
                <option key={one.slug} value={one.slug}>
                  {one.label}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      {/* 기록(시장 서비스 건 · 시험 결과)은 수백만 건이라 섞으면 찾던 것이 묻힌다 — 수만 말하고
          그 타입을 고르면 줄을 보인다(ADR 0011). */}
      {data && !type && (data.records ?? 0) > 0 && (
        <p className="text-muted-foreground mb-3 text-xs">
          기록 {(data.records ?? 0).toLocaleString()}건은 여기 섞지 않았습니다 — 위에서 그 타입을
          선택하면 봅니다.
        </p>
      )}

      {!q ? (
        <EmptyState
          title="무엇을 찾으시나요"
          hint="이름 일부, 식별자, 또는 다른 시스템에서 사용하던 코드를 입력해 보세요. 타입은 선택하지 않아도 됩니다."
        />
      ) : tooShort ? (
        <EmptyState
          title={`${data?.min_query ?? 2}글자 이상 쳐 주세요`}
          hint="한 글자로는 거의 모든 것이 걸려 검색이 아니라 목록이 됩니다."
        />
      ) : data && data.items.length === 0 ? (
        meaning.length > 0 ? (
          // 글자로는 없어도 뜻이 가까운 것이 있으면 「없다」 로 끝내지 않는다 — 아래에 선다.
          <p className="text-muted-foreground text-sm">
            이름 · 식별자 · 별칭에 그 글자가 포함된 객체는 없습니다.
          </p>
        ) : data.meaning_narrowed ? (
          // 뜻으로 찾기가 범위를 다 보지 못했다 — 「없다」 로 끝내지 않는다(ADR 0052 「추가」).
          <EmptyState
            title="글자가 포함된 객체가 없습니다"
            hint={
              type
                ? '뜻이 가까운 것은 일부만 확인했습니다 — 더 구체적인 말로 다시 찾거나, 그 타입 목록에서 다른 말로 찾아 보세요.'
                : '뜻이 가까운 것은 일부만 확인했습니다 — 더 구체적인 말로 다시 찾아 보세요.'
            }
          />
        ) : (
          <EmptyState
            title={
              posts.length > 0 || definitions.length > 0
                ? '맞는 객체가 없습니다'
                : '맞는 것이 없습니다'
            }
            hint={
              // **관련도로도 없다**(ADR 0072) — 리랭커가 질문과 함께 읽고 관련 있는 것이 없다고
              // 했다. 「회의실 예약」 을 기술 문서에 물은 꼴이다 — 엉뚱한 것을 늘어놓지 않는다.
              data.meaning_rerank === 'ready'
                ? '이름 · 식별자 · 별칭과 뜻으로 찾았지만 관련 있는 것이 없습니다 — 다른 말로 찾아 보세요.'
                : '다른 말로 찾아 보세요 — 이름 · 식별자 · 별칭으로 찾습니다.'
            }
          />
        )
      ) : (
        <ul className="divide-y rounded-md border">
          {(data?.items ?? []).map((one) => (
            <li key={`${one.type_slug}:${one.id}`}>
              <Link
                to={`/o/${one.type_slug}/${one.id}`}
                className="hover:bg-muted/50 flex items-center gap-3 px-3 py-2"
              >
                <TypeIcon name={one.icon} className="shrink-0" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{one.display_label || one.label}</span>
                  <span className="text-muted-foreground block truncate text-xs">
                    {one.type_label}
                    {one.key && <span className="ml-2 font-mono">{one.key}</span>}
                  </span>
                </span>
                {/* 꼭 맞는 줄은 맨 위에 선다 — 그 줄이 찾던 것임을 적는다(「BT-2041」 을 쳤는데
                    맨 위가 「BT-2041」 이면 사람은 옆의 「BT-20411」 들을 볼 까닭이 없다). */}
                {one.exact && (
                  <span className="shrink-0 rounded border border-emerald-600/40 px-1 text-[10px] text-emerald-700 dark:text-emerald-400">
                    꼭 맞음
                  </span>
                )}
                {/* 이름에 없는 말로 걸린 줄은 **왜 걸렸는지**를 오른쪽에 적는다. */}
                {one.matched !== 'label' && (
                  <span
                    className={cn(
                      'text-muted-foreground shrink-0 text-xs',
                      one.matched === 'alias' && 'text-amber-700 dark:text-amber-400',
                    )}
                  >
                    {MATCHED[one.matched] ?? one.matched}
                    {one.matched_text && `: ${one.matched_text}`}
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}

      {/* **쪽 넘기기는 좁혔을 때만.** 섞어 볼 때는 타입마다 따로 세고 투영 타입은
          첫 쪽에만 얹으므로, 여기에 쪽을 붙이면 「몇 건 중 몇 건」 이 거짓말이 된다 —
          대신 좁히라고 말한다. */}
      {data && data.items.length > 0 && type && (
        <Pagination
          total={data.total}
          limit={data.limit}
          offset={offset}
          onChange={(next) => go({ offset: next })}
        />
      )}
      {/* **좁혔으면 그 타입의 목록으로 넘긴다**(ADR 0117) — 조건 · 통계 · 내보내기는 목록에
          있다. 게시판의 「모두 보기」 와 같은 꼴. */}
      {data && type && q && (
        <p className="mt-3 text-sm">
          <Link
            to={`/o/${type}?q=${encodeURIComponent(q)}`}
            className="text-primary underline-offset-4 hover:underline"
          >
            목록에서 보기
          </Link>
          <span className="text-muted-foreground"> — 조건 · 통계 · 내보내기는 목록에서</span>
          {listSearch.data && (
            <span className="text-muted-foreground block text-xs">{listSearch.data}</span>
          )}
        </p>
      )}
      {data && !type && everything(data) > data.items.length && (
        <p className="text-muted-foreground mt-3 text-sm">
          {everything(data).toLocaleString()}건 중 {data.items.length}건을 보고 있습니다. 위에서
          타입을 선택해 좁히면 나머지까지 쪽을 넘겨 볼 수 있습니다.
        </p>
      )}

      {/* **뜻이 가까운 것은 따로 선다**(ADR 0052) — 글자는 안 겹쳐도 뜻이 가까워 걸린 것이라,
          글자로 찾은 줄에 섞으면 「왜 이게 나왔나」 를 말할 수 없다. 가까운 것부터. */}
      {meaning.length > 0 && (
        <section aria-label="뜻이 가까운 것" className="mt-6">
          <h2 className="mb-1 flex items-center gap-2 text-sm font-medium">
            <Sparkles className="size-4" />
            뜻이 가까운 것 {meaning.length}건
          </h2>
          <p className="text-muted-foreground mb-2 text-xs">
            {data?.meaning_rerank === 'ready'
              ? '글자는 달라도 뜻이 맞는 객체입니다 — 질문과 함께 읽고 관련도가 높은 것부터 표시합니다.'
              : '글자는 달라도 뜻이 가까운 객체입니다 — 관리자가 대상으로 지정한 타입에서 가까운 것부터 표시합니다.'}
          </p>
          <ul className="divide-y rounded-md border">
            {meaning.map((one) => {
              // 문서의 절에서 걸렸으면 그 절로 — 절의 경로 맨 앞이 객체 이름(문서 제목)이면 뺀다.
              const steps = (one.section ?? '').split(' › ').filter(Boolean)
              const path = (steps[0] === one.label ? steps.slice(1) : steps).join(' › ')
              const hash = one.anchor ? `#${encodeURIComponent(one.anchor)}` : ''
              return (
                <li key={`${one.type_slug}:${one.id}`}>
                  <Link
                    to={`/o/${one.type_slug}/${one.id}${hash}`}
                    className="hover:bg-muted/50 flex items-center gap-3 px-3 py-2"
                  >
                    <TypeIcon name={one.icon} className="shrink-0" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">
                        {one.display_label || one.label}
                        {path && <span className="text-muted-foreground"> › {path}</span>}
                      </span>
                      <span className="text-muted-foreground block truncate text-xs">
                        {one.type_label}
                        {one.key && <span className="ml-2 font-mono">{one.key}</span>}
                      </span>
                    </span>
                    {(one.same ?? 0) > 0 && (
                      <span className="text-muted-foreground shrink-0 text-xs">
                        같은 내용 {(one.same ?? 0).toLocaleString()}건 더
                      </span>
                    )}
                    {one.relevance != null && (
                      <span
                        className="text-muted-foreground shrink-0 text-xs tabular-nums"
                        title="질문과 함께 읽고 매긴 관련도"
                      >
                        관련도 {Math.round(one.relevance * 100)}%
                      </span>
                    )}
                  </Link>
                </li>
              )
            })}
          </ul>
        </section>
      )}
      {/* 뜻으로 찾기가 범위를 다 보지 못했으면 말한다 — 줄이 있을 때(없으면 위의 빈 목록이 말한다). */}
      {data?.meaning_narrowed && (data.items.length > 0 || meaning.length > 0) && (
        <p className="text-muted-foreground mt-3 text-xs">
          뜻이 가까운 것이 일부만 표시되었을 수 있습니다 — 더 구체적인 말로 다시 찾으면 다른 결과가
          표시될 수 있습니다.
        </p>
      )}
      {/* 리랭커를 못 불렀으면 말한다 — 이번 줄은 거리로만 골라 관계없는 것이 섞일 수 있다. */}
      {data?.meaning_rerank === 'unavailable' && meaning.length > 0 && (
        <p className="text-muted-foreground mt-3 text-xs">
          관련도를 매기지 못해 뜻의 거리로만 골랐습니다 — 관계없는 것이 섞일 수 있습니다. 관리자는
          서버 화면의 「리랭커」 를 확인하세요.
        </p>
      )}
      {/* 모델에 못 닿으면 말한다 — 안 말하면 「뜻으로는 없다」 로 읽힌다. */}
      {data?.meaning_state === 'unavailable' && (
        <p className="text-muted-foreground mt-3 text-xs">
          뜻으로 찾기를 지금 사용할 수 없어 글자로 찾은 것만 표시합니다 — 관리자는 서버 화면의
          「뜻으로 찾기」 를 확인하세요.
        </p>
      )}
      {/* 뜻 찾기 질의가 시간 상한을 넘었다(ADR 0117) — 「뜻으로는 없다」 가 아니다. */}
      {data?.meaning_state === 'slow' && (
        <p className="text-muted-foreground mt-3 text-xs">
          뜻으로 찾기가 오래 걸려 이번에는 글자로 찾은 것만 표시합니다 — 잠시 뒤 다시 찾거나 타입을
          선택해 범위를 좁혀 보세요.
        </p>
      )}

      {/* **정의 · 지표 · 저장된 뷰도 따로 선다**(ADR 0114) — 「CS 건」 처럼 현업 말이 정의 이름과
          다를 때 그 말이 무엇을 부르는지 보인다. 설명 첫 줄의 「다른 이름」 으로 걸렸으면 그 이름을
          함께 적는다. */}
      {definitions.length > 0 && (
        <section aria-label="정의 · 지표 · 저장된 뷰" className="mt-6">
          <h2 className="mb-2 flex items-center gap-2 text-sm font-medium">
            <BookOpen className="size-4" />
            정의 · 지표 · 저장된 뷰{' '}
            {(data?.definitions_total ?? definitions.length).toLocaleString()}건
          </h2>
          <ul className="divide-y rounded-md border">
            {definitions.map((one) => {
              const to = definitionHref(one)
              const body = (
                <>
                  <span className="flex items-center gap-2">
                    <span className="text-muted-foreground shrink-0 rounded border px-1.5 text-xs">
                      {DEFINITION_KIND[one.kind]}
                    </span>
                    <span className="truncate">{one.label}</span>
                    {one.type_label && one.kind !== 'type' && (
                      <span className="text-muted-foreground shrink-0 text-xs">
                        {one.kind === 'metric' ? `원천 ${one.type_label}` : one.type_label}
                      </span>
                    )}
                  </span>
                  {(one.alias || one.description) && (
                    <span className="text-muted-foreground mt-0.5 block truncate text-xs">
                      {one.alias && `다른 이름 「${one.alias}」`}
                      {one.alias && one.description && ' · '}
                      {one.description}
                    </span>
                  )}
                </>
              )
              return (
                <li key={`${one.kind}:${one.type_slug}:${one.slug}`}>
                  {to ? (
                    <Link to={to} className="hover:bg-muted/50 block px-3 py-2">
                      {body}
                    </Link>
                  ) : (
                    <div className="px-3 py-2">{body}</div>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {/* **게시판 글은 따로 선다** — 객체가 아니라 사람이 쓴 글이다(ADR 0033). 맞은 자리 앞뒤를
          보여 왜 걸렸는지 말하고, 나머지는 그 말로 거른 게시판으로 이어 준다. */}
      {posts.length > 0 && (
        <section aria-label="게시판 글" className="mt-6">
          <h2 className="mb-2 flex items-center gap-2 text-sm font-medium">
            <MessagesSquare className="size-4" />
            게시판 글 {(data?.posts_total ?? posts.length).toLocaleString()}건
          </h2>
          <ul className="divide-y rounded-md border">
            {posts.map((one) => (
              <li key={one.id}>
                <Link to={`/board/${one.id}`} className="hover:bg-muted/50 block px-3 py-2">
                  <span className="block truncate">{one.title}</span>
                  <span className="text-muted-foreground block truncate text-xs">
                    {one.author_name} · {shownDateTime(one.created_at)}
                    {one.comment_count > 0 && ` · 댓글 ${one.comment_count}`}
                  </span>
                  {one.snippet && (
                    <span className="text-muted-foreground mt-0.5 block truncate text-xs">
                      {one.snippet}
                    </span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
          {(data?.posts_total ?? 0) > posts.length && (
            <Link
              to={`/board?q=${encodeURIComponent(q)}`}
              className="text-primary mt-2 inline-block text-sm underline-offset-4 hover:underline"
            >
              게시판에서 {(data?.posts_total ?? 0).toLocaleString()}건 모두 보기
            </Link>
          )}
        </section>
      )}
    </div>
  )
}

/**
 * 목록이 통합 검색과 다른 칸으로 찾으면 그 말 — 같으면(이름 · 식별자, 기본) null. 통합 검색은
 * 이름 · 식별자 · 별칭으로 찾고, 목록은 `list_view.search` 의 칸(과 별칭)으로 찾는다.
 */
function listSearchNote(
  view: ListView | undefined,
  properties: Pick<PropertyDef, 'key' | 'label'>[],
): string | null {
  const chosen = view?.search ?? ['label', 'key']
  if (chosen.length === 2 && chosen.includes('label') && chosen.includes('key')) return null
  const names = chosen.map((id) => {
    if (id === 'label') return '이름'
    if (id === 'key') return '식별자'
    const key = id.replace(/^properties\./, '')
    return properties.find((one) => one.key === key)?.label ?? key
  })
  return `목록은 ${names.join(' · ')}(으)로 찾습니다 — 수가 여기와 다를 수 있습니다`
}

const DEFINITION_KIND: Record<SearchDefinition['kind'], string> = {
  type: '타입',
  property: '속성',
  relation: '관계 종류',
  metric: '지표',
  view: '저장된 뷰',
}

/**
 * 정의 줄이 여는 화면 — 타입 · 속성은 그 타입의 목록, 지표는 지표 화면, 저장된 뷰는 그 조건으로 연
 * 목록(홈 위젯과 같이 연도를 걸지 않는다). 관계 종류는 열 화면이 관리 화면뿐이라 잇지 않는다.
 */
function definitionHref(one: SearchDefinition): string | null {
  if (one.kind === 'type') return `/o/${one.slug}`
  if (one.kind === 'property') return `/o/${one.type_slug}`
  if (one.kind === 'metric') return `/metrics/${one.slug}`
  if (one.kind === 'view') {
    const params = new URLSearchParams()
    const query = one.view_query
    if (query?.q) params.set('q', query.q)
    for (const condition of query?.conditions ?? []) {
      params.append(conditionKey(condition), condition.value)
    }
    if (query?.status) params.set('status', query.status)
    params.set('year', 'all')
    params.set('view', one.slug)
    return `/o/${one.type_slug}?${params.toString()}`
  }
  return null
}
