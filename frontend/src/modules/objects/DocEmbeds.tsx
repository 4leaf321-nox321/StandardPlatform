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
 */

import { Suspense, lazy, useState } from 'react'
import { Link } from 'react-router-dom'

import { metricsApi } from '@/modules/metrics/api'
import { viewApi } from '@/modules/objects/api'
import type { SavedView } from '@/modules/objects/api'
import { HomeWidget } from '@/modules/objects/HomeWidget'
import { ontologyApi } from '@/modules/ontology/api'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'
import { copyText } from '@/shared/lib/clipboard'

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

/** 그림 주소가 뷰 · 저장한 분석 줄이면 그 둘 — 아니면 null. */
export function embedSource(src: string): EmbedSource | null {
  const found = /^(view|analysis):([^/?\s]+)\/([^/?\s]+)$/.exec(src.trim())
  if (!found) return null
  try {
    return {
      kind: found[1] as EmbedSource['kind'],
      owner: decodeURIComponent(found[2]),
      id: decodeURIComponent(found[3]),
    }
  } catch {
    return null
  }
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
  return (
    <span className="my-3 block" data-testid={`${source.kind}-figure`}>
      {source.kind === 'view' ? (
        <ViewFigure source={source} alt={alt} />
      ) : (
        <AnalysisFigure source={source} alt={alt} />
      )}
      <span className="text-muted-foreground mt-1 block text-xs">
        보는 사람의 부서 범위로 센 지금 값
      </span>
      {past && (
        <span className="mt-1 block text-xs text-amber-700 dark:text-amber-400">
          지난 판을 보는 중이지만 이 {WORDS[source.kind].topic} 지금 값입니다 — 이 판을 쓴 때의 값이
          아닙니다.
        </span>
      )}
    </span>
  )
}

function Unreadable({ kind, alt, why }: { kind: EmbedSource['kind']; alt?: string; why: string }) {
  // 캡션이 있으면 지표 그림과 같은 꼴(「…」 를), 없으면 이름에 맞는 조사.
  const what = alt ? `${WORDS[kind].name} 「${alt}」 를` : WORDS[kind].object
  return (
    <span className="text-muted-foreground block rounded-md border border-dashed p-3 text-xs">
      {what} 읽을 수 없습니다 — {why}
    </span>
  )
}

function ViewFigure({ source, alt }: { source: EmbedSource; alt?: string }) {
  const views = useResource(() => viewApi.list(source.owner), [source.owner])
  const types = useResource(() => ontologyApi.types(), [])
  if (views.error) return <Unreadable kind="view" alt={alt} why={views.error.message} />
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
    () => metricsApi.savedAnalysis(source.owner, source.id),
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
