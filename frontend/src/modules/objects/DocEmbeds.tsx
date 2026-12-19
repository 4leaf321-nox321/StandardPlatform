/**
 * 문서 속 **뷰 · 저장한 분석**(ADR 0119) — 지표 그림(ADR 0118)과 같은 규칙의 두 줄.
 *
 * - `![캡션](view:<타입 slug>/<뷰 id>)` — 저장된 뷰를 부서 홈의 위젯 모양(그림 · 수 · 몇 줄)으로.
 * - `![캡션](analysis:<지표 slug>/<저장한 분석 id>)` — 저장한 분석을 그 인자로.
 *
 * 둘 다 **열 때마다 보는 사람의 범위로 지금** 센다 — 같은 문서도 보는 사람에 따라 수가 다를 수
 * 있다. 지난 판에서 열어도 지금 값이라고 밝힌다. 못 읽으면(지운 뷰 · 내 것이 아닌 저장한 분석)
 * 캡션과 까닭을 적고 문서는 선다. 남긴 결과(그때의 답)를 문서에 싣지 않는다 — 문서의 판이 그
 * 일을 한다.
 *
 * **본문은 남이 적은 글이다**(2026-12-19 점검 C5) — slug 가 서버의 꼴이 아니거나 id 가 UUID 가 아니면
 * 부르지 않고 「읽을 수 없습니다」 를 적는다(`%2F` · `%3F` 를 푼 slug 로 같은 출처의 아무 GET 이나
 * 부르게 할 수 있었다). 받은 답은 모양을 보고 그리며, 그래도 그리다 멈추면 이 줄 자리만 까닭을 적는다.
 */

import { Suspense, lazy, useState } from 'react'
import { Link } from 'react-router-dom'

import { metricsApi } from '@/modules/metrics/api'
import type { SavedAnalysis } from '@/modules/metrics/api'
import { viewApi } from '@/modules/objects/api'
import type { SavedView } from '@/modules/objects/api'
import { HomeWidget } from '@/modules/objects/HomeWidget'
import { ontologyApi } from '@/modules/ontology/api'
import type { ObjectType } from '@/modules/ontology/api'
import { ErrorBoundary } from '@/shared/components/ErrorBoundary'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'
import { copyText } from '@/shared/lib/clipboard'
import { SLUG_RE, UUID_RE } from '@/shared/lib/ids'

const SavedAnalysisBody = lazy(() => import('@/modules/metrics/analysis/SavedAnalysisBody'))

/** 갈래마다의 말 — 받침에 따라 조사가 달라 통째로 둔다. */
const WORDS = {
  view: { name: '뷰', topic: '뷰는', subject: '뷰가', object: '뷰를', as: '뷰로' },
  analysis: {
    name: '저장한 분석',
    topic: '분석은',
    subject: '분석이',
    object: '저장한 분석을',
    as: '저장한 분석으로',
  },
} as const

export interface EmbedSource {
  kind: 'view' | 'analysis'
  /** 뷰면 타입 slug, 분석이면 지표 slug. */
  owner: string
  id: string
}

/**
 * 그림 주소가 뷰 · 저장한 분석 줄이면 그 둘 — 아니면 null. **slug · id 가 꼴에 맞는지는 그림
 * (`EmbedFigure`)이 부르기 전에 본다** — 꼴이 틀린 줄(조각 수가 다르다 · 못 푸는 `%`)도 뷰 · 분석
 * 줄이라 캡션만 남기지 않고 「읽을 수 없습니다」 로 선다(그때 owner · id 는 빈 글자).
 */
export function embedSource(src: string): EmbedSource | null {
  const text = src.trim()
  const kind = /^(view|analysis):/.exec(text)?.[1] as EmbedSource['kind'] | undefined
  if (!kind) return null
  const found = /^[a-z]+:([^/?\s]+)\/([^/?\s]+)$/.exec(text)
  try {
    return found
      ? {
          kind,
          owner: decodeURIComponent(found[1]),
          // 서버의 id 는 소문자다 — 대문자로 적은 줄도 같은 뷰를 찾게.
          id: decodeURIComponent(found[2]).toLowerCase(),
        }
      : { kind, owner: '', id: '' }
  } catch {
    return { kind, owner: '', id: '' }
  }
}

/** 부르기 전에 — 타입 · 지표 slug 와 UUID 가 아니면 그 까닭. 경로에 그대로 붙으면 다른 API 를
 *  부른다. */
function embedProblem(source: EmbedSource): string | null {
  if (SLUG_RE.test(source.owner) && UUID_RE.test(source.id)) return null
  return source.kind === 'view'
    ? '표시는 view:<타입 slug>/<뷰 id> 형식이어야 합니다.'
    : '표시는 analysis:<지표 slug>/<저장한 분석 id> 형식이어야 합니다.'
}

/** 문서 본문에 붙일 줄 — 캡션의 `[` · `]` 는 뺀다(마크다운 그림 꼴을 깬다). */
export function embedMarker(kind: EmbedSource['kind'], label: string, owner: string, id: string) {
  const caption = label.replace(/[[\]\n]/g, ' ').trim()
  return `![${caption}](${kind}:${encodeURIComponent(owner)}/${encodeURIComponent(id)})`
}

export function EmbedFigure({
  source,
  alt,
  past = false,
}: {
  source: EmbedSource
  alt?: string
  past?: boolean
}) {
  const problem = embedProblem(source)
  const testId = `${source.kind}-figure`
  return (
    // 이 줄 하나가 그리다 멈춰도 문서 · 화면은 선다 — 그 자리에 까닭만 남긴다.
    <ErrorBoundary
      resetKey={`${source.kind}:${source.owner}/${source.id}`}
      fallback={(error) => (
        <span className="my-3 block" data-testid={testId}>
          <Unreadable kind={source.kind} alt={alt} why={error.message || String(error)} failed />
        </span>
      )}
    >
      <span className="my-3 block" data-testid={testId}>
        {problem ? (
          <Unreadable kind={source.kind} alt={alt} why={problem} />
        ) : source.kind === 'view' ? (
          <ViewFigure source={source} alt={alt} />
        ) : (
          <AnalysisFigure source={source} alt={alt} />
        )}
        {!problem && (
          <span className="text-muted-foreground mt-1 block text-xs">
            보는 사람의 부서 범위로 센 지금 값
          </span>
        )}
        {!problem && past && (
          <span className="mt-1 block text-xs text-amber-700 dark:text-amber-400">
            지난 판을 보는 중이지만 이 {WORDS[source.kind].topic} 지금 값입니다 — 이 판을 쓴 때의
            값이 아닙니다.
          </span>
        )}
      </span>
    </ErrorBoundary>
  )
}

function Unreadable({
  kind,
  alt,
  why,
  failed = false,
}: {
  kind: EmbedSource['kind']
  alt?: string
  why: string
  /** 읽은 것을 그리다 멈췄다 — 「표시하지 못했습니다」. */
  failed?: boolean
}) {
  // 캡션이 있으면 지표 그림과 같은 꼴(「…」 를), 없으면 이름에 맞는 조사.
  const what = alt ? `${WORDS[kind].name} 「${alt}」 를` : WORDS[kind].object
  return (
    <span className="text-muted-foreground block rounded-md border border-dashed p-3 text-xs">
      {what} {failed ? '표시하지 못했습니다' : '읽을 수 없습니다'} — {why}
    </span>
  )
}

/** 목록의 답인가 — 줄마다 객체여야 `find` 가 멈추지 않는다. 아니면 그 까닭으로 던진다. */
function listOf<T>(what: string) {
  return (value: unknown): T[] => {
    if (!Array.isArray(value) || !value.every((one) => one !== null && typeof one === 'object')) {
      throw new Error(`${what}이 아닌 답을 받았습니다.`)
    }
    return value as T[]
  }
}

/** 저장한 분석의 답인가 — 그리는 데 쓰는 칸이 그 모양이어야 한다. */
function savedOf(value: unknown): SavedAnalysis {
  const found = value as Partial<Record<keyof SavedAnalysis, unknown>> | null
  if (
    typeof found?.name !== 'string' ||
    typeof found.link !== 'string' ||
    typeof found.recipe !== 'string' ||
    typeof found.recipe_label !== 'string' ||
    found.params === null ||
    typeof found.params !== 'object' ||
    (found.problem !== null && found.problem !== undefined && typeof found.problem !== 'string')
  ) {
    throw new Error('저장한 분석이 아닌 답을 받았습니다.')
  }
  return value as SavedAnalysis
}

function ViewFigure({ source, alt }: { source: EmbedSource; alt?: string }) {
  const views = useResource(
    () => viewApi.list(source.owner).then(listOf<SavedView>('뷰 목록')),
    [source.owner],
  )
  const types = useResource(() => ontologyApi.types().then(listOf<ObjectType>('타입 목록')), [])
  const failed = views.error ?? types.error
  if (failed) return <Unreadable kind="view" alt={alt} why={failed.message} />
  if (!views.data || !types.data) {
    return <span className="text-muted-foreground block h-24 text-xs">불러오는 중…</span>
  }
  const view: SavedView | undefined = views.data.find((one) => one.id === source.id)
  if (!view) {
    return (
      <Unreadable
        kind="view"
        alt={alt}
        why="삭제됐거나, 만든 사람 것이거나 다른 부서와 함께 쓰는 뷰입니다."
      />
    )
  }
  const type = types.data.find((one) => one.slug === view.type_slug)
  return (
    <HomeWidget
      widget={{
        kind: 'view',
        view: alt ? { ...view, name: alt } : view,
        type_label: type?.label ?? view.type_slug,
        icon: type?.icon ?? '',
        workspace_slug: view.workspace_slug ?? '',
        workspace_name: '',
      }}
    />
  )
}

function AnalysisFigure({ source, alt }: { source: EmbedSource; alt?: string }) {
  const saved = useResource(
    () => metricsApi.savedAnalysis(source.owner, source.id).then(savedOf),
    [source.owner, source.id],
  )
  if (saved.error) return <Unreadable kind="analysis" alt={alt} why={saved.error.message} />
  const data = saved.data
  if (!data) return <span className="text-muted-foreground block h-24 text-xs">불러오는 중…</span>
  const title = alt || data.name
  return (
    <span className="block rounded-md border p-3">
      <span className="mb-2 flex items-baseline justify-between gap-2">
        <span className="font-medium">
          {title}
          <span className="text-muted-foreground ml-2 text-xs font-normal">
            {data.recipe_label} · 저장한 분석
          </span>
        </span>
        <Link to={data.link} className="text-xs whitespace-nowrap underline underline-offset-4">
          분석 열기
        </Link>
      </span>
      {data.problem ? (
        <span className="block text-xs text-amber-700 dark:text-amber-400">
          지금 지표 정의로는 이 분석을 그대로 셀 수 없습니다 — {data.problem}
        </span>
      ) : (
        <span className="block">
          <Suspense fallback={<span className="text-muted-foreground text-xs">불러오는 중…</span>}>
            <SavedAnalysisBody
              metricSlug={source.owner}
              recipe={data.recipe}
              params={data.params}
            />
          </Suspense>
        </span>
      )}
    </span>
  )
}

/**
 * 「문서용 표시 복사」 의 결과 — 복사했으면 붙일 곳을 알리고, 복사가 막힌 브라우저면 줄을 글자로
 * 보여 손으로 복사하게 한다. 메뉴 항목에서 부르므로 복사는 부르는 쪽이 하고 결과만 받는다.
 */
export function CopiedMarker({
  marker,
  copied,
  kind,
  personal = false,
}: {
  marker: string
  copied: boolean
  kind: EmbedSource['kind']
  /** 만든 사람만 보는 것 — 다른 사람의 문서에서는 「읽을 수 없습니다」 로 선다. */
  personal?: boolean
}) {
  return (
    <span className="flex w-full flex-wrap items-center gap-2 text-xs">
      {copied ? (
        <span className="text-muted-foreground">
          복사했습니다 — 문서 본문에 붙여넣으면 이 {WORDS[kind].subject} 지금 값으로 표시됩니다.
        </span>
      ) : (
        <Input
          readOnly
          aria-label="문서용 표시"
          className="h-8 w-96 max-w-full font-mono text-xs"
          value={marker}
          onFocus={(event) => event.currentTarget.select()}
        />
      )}
      {personal && (
        <span className="text-amber-700 dark:text-amber-400">
          내 것이라 다른 사람에게는 보이지 않습니다 — 함께 보려면 부서와 함께 쓰는 {WORDS[kind].as}{' '}
          저장합니다.
        </span>
      )}
    </span>
  )
}

/** 메뉴에서 부르는 복사 — 결과를 `CopiedMarker` 로 보인다. */
export function useMarkerCopy() {
  const [shown, setShown] = useState<{
    marker: string
    copied: boolean
    personal: boolean
  } | null>(null)
  /** `personal` — 만든 사람만 보는 것을 복사했다(다른 사람의 문서에서는 안 보인다고 알린다). */
  function copy(marker: string, personal = false) {
    copyText(marker)
      .then(() => setShown({ marker, copied: true, personal }))
      .catch(() => setShown({ marker, copied: false, personal }))
  }
  return { shown, copy, clear: () => setShown(null) }
}
