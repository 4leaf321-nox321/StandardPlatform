/**
 * 이 객체를 언급한 문서(ADR 0053 · 0122) — 상세 오른쪽 단. 문서 본문의 링크
 * `[이름](/o/<타입>/<id>)` 와, 링크 없이 적힌 이름을 사람이 「연결」 한 것(「이름」 표시)을 그
 * 자리의 문장과 함께 모은다. 볼 수 있는 문서만.
 *
 * 이 객체의 이름이 적혔는데 아직 확인 전인 문서는 아래 「이름이 적힌 문서(확인 전)」 에 따로 —
 * 확인 전은 언급이 아니다. 문서나 이 객체를 수정할 수 있는 사람이 「연결」 · 「아님」 을 정한다.
 * 둘 다 없으면 안 선다.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { BookOpen } from 'lucide-react'

import { mentionApi } from '@/modules/mentions/api'
import type { Mention, NameStatus } from '@/modules/mentions/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'

function MentionLine({ one }: { one: Mention }) {
  return (
    <Link to={`/o/${one.type_slug}/${one.object_id}`} className="hover:bg-muted/50 block px-3 py-2">
      <span className="flex items-center gap-1.5">
        <span className="truncate">{one.label}</span>
        {one.via === 'name' && (
          <Badge variant="outline" className="shrink-0 px-1 text-[10px]">
            이름
          </Badge>
        )}
      </span>
      <span className="text-muted-foreground block truncate text-xs">
        {one.type_label} · {one.property_label}
      </span>
      {one.snippet && (
        <span className="text-muted-foreground line-clamp-2 block text-xs">{one.snippet}</span>
      )}
    </Link>
  )
}

export function ObjectMentions({
  objectId,
  reloadKey,
}: {
  objectId: string
  /** 상세가 다시 읽힐 때 함께 — 문서를 고치면 언급이 바뀐다. */
  reloadKey?: unknown
}) {
  const list = useResource(() => mentionApi.ofObject(objectId), [objectId, reloadKey])
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<Error | null>(null)
  const data = list.data
  if (!data || (data.mentions.length === 0 && data.unconfirmed_total === 0)) return null

  async function decide(one: Mention, status: NameStatus) {
    if (!one.link_id) return
    setBusy(true)
    setFailed(null)
    try {
      await mentionApi.decide([{ id: one.link_id, status }])
      list.reload()
    } catch (caught) {
      setFailed(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-2" aria-label="이 객체를 언급한 문서">
      {data.mentions.length > 0 && (
        <>
          <h2 className="flex items-center gap-2 text-sm font-semibold">
            <BookOpen className="size-4" />이 객체를 언급한 문서
            <span className="text-muted-foreground font-normal tabular-nums">
              {data.mentions.length}
            </span>
          </h2>
          <ul className="divide-y rounded-md border text-sm">
            {data.mentions.map((one) => (
              <li key={`${one.object_id}:${one.key}:${one.via}`}>
                <MentionLine one={one} />
              </li>
            ))}
          </ul>
        </>
      )}
      {data.unconfirmed_total > 0 && (
        <div className="space-y-1.5" aria-label="이름이 적힌 문서(확인 전)">
          <h3 className="text-muted-foreground flex items-center gap-2 text-xs font-semibold">
            이름이 적힌 문서(확인 전)
            <span className="font-normal tabular-nums">{data.unconfirmed_total}</span>
          </h3>
          <ErrorNotice error={failed} />
          <ul className="divide-y rounded-md border border-dashed text-sm">
            {data.unconfirmed.map((one) => (
              <li key={one.link_id ?? `${one.object_id}:${one.key}`}>
                <MentionLine one={one} />
                {one.can_decide && (
                  <span className="flex gap-1 px-3 pb-2">
                    <Button size="sm" disabled={busy} onClick={() => void decide(one, 'linked')}>
                      연결
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() => void decide(one, 'dismissed')}
                    >
                      아님
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
          {data.notes.map((note) => (
            <p key={note} className="text-muted-foreground text-xs">
              {note}
            </p>
          ))}
        </div>
      )}
    </section>
  )
}
