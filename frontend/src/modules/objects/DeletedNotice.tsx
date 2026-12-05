/**
 * 지운 객체의 주소로 들어왔을 때(ADR 0106) — 「객체를 찾을 수 없습니다」 대신 **지웠다는 것과 언제**를
 * 말하고, 되살릴 수 있으면 그 자리에서 되살린다. 문서 속 링크 · 이력 · 알림이 지운 객체를 가리키는
 * 일이 흔하다 — 그때 「없다」 로 읽으면 사람은 같은 것을 새로 만든다.
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Loader2, RotateCcw } from 'lucide-react'

import { objectApi } from '@/modules/objects/api'
import type { UndeleteResult } from '@/modules/objects/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { shownDateTime } from '@/shared/lib/datetime'

interface DeletedNoticeProps {
  typeSlug: string
  objectId: string
  label: string
  deletedAt: string
  canUndelete: boolean
  /** 되살렸다 — 상세를 다시 읽는다. */
  onRestored: () => void
}

export function DeletedNotice({
  typeSlug,
  objectId,
  label,
  deletedAt,
  canUndelete,
  onRestored,
}: DeletedNoticeProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [result, setResult] = useState<UndeleteResult | null>(null)

  async function undelete() {
    setBusy(true)
    setError(null)
    try {
      setResult(await objectApi.undelete(typeSlug, objectId))
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error(String(caught)))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-xl space-y-3 rounded-lg border p-6" role="status">
      <h2 className="text-lg font-semibold">삭제된 객체입니다</h2>
      <p className="text-muted-foreground text-sm">
        {label ? `${label} — ` : ''}삭제한 때 {shownDateTime(deletedAt)}
      </p>
      {result ? (
        <div className="space-y-1 text-sm">
          <p className="text-emerald-700 dark:text-emerald-400">
            되살렸습니다
            {result.aliases_restored > 0 && ` — 별칭 ${result.aliases_restored}개를 돌려놓았습니다`}
          </p>
          {result.notes.map((one) => (
            <p key={one} className="text-muted-foreground text-xs">
              {one}
            </p>
          ))}
          <Button size="sm" onClick={onRestored}>
            객체 보기
          </Button>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          {canUndelete && (
            <Button size="sm" onClick={undelete} disabled={busy}>
              {busy ? (
                <Loader2 className="mr-1 size-4 animate-spin" />
              ) : (
                <RotateCcw className="mr-1 size-4" />
              )}
              되살리기
            </Button>
          )}
          <Button size="sm" variant="outline" asChild>
            <Link to={`/o/${typeSlug}`}>목록으로</Link>
          </Button>
        </div>
      )}
      {error && <ErrorNotice error={error} />}
    </div>
  )
}
