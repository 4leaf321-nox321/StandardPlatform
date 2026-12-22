/**
 * 되돌릴 수 없는 일을 누르기 전에.
 *
 * **무엇이 사라지는지 적는다.** "정말 삭제하시겠습니까" 만 묻는 창은 아무도 안
 * 읽고 예를 누른다 — 읽을 것이 없기 때문이다.
 */

import { useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '@/shared/api/client'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'

interface ConfirmDialogProps {
  open: boolean
  title: string
  /** 무엇이 사라지는가. 숫자가 있으면 숫자를 적는다. */
  description: ReactNode
  confirmLabel?: string
  destructive?: boolean
  /** 아직 누를 수 없다 — 셀 것을 세는 중이거나 막는 것이 있다. 그 이유는 `description` 에 적는다. */
  confirmDisabled?: boolean
  onConfirm: () => Promise<void>
  onClose: () => void
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = '확인',
  destructive = false,
  confirmDisabled = false,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | Error | null>(null)
  // **다시 열면 지난 실패를 지운다.** 부르는 쪽은 창을 놔둔 채 `open` 만 바꾸므로, 안 지우면 다음
  // 대상의 창이 앞 대상의 실패를 띄운 채 열린다 — 사람은 그것을 이 대상의 실패로 읽는다.
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) setError(null)
  }
  // **사라지는 동안에는 열려 있던 말을 붙든다.** 부르는 쪽은 대상을 비우며 닫으므로, 안 붙들면 창이
  // 흐려지는 0.1초 동안 제목이 「undefined 을(를) 제외합니다」 로 바뀐다.
  const words = useRef({ title, description, confirmLabel, destructive })
  if (open) words.current = { title, description, confirmLabel, destructive }
  const shown = words.current

  async function run() {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
      onClose()
    } catch (caught) {
      // **창을 닫지 않는다.** 닫으면 오류가 어디에도 안 남고, 사람은 일이 된 줄 안다.
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{shown.title}</DialogTitle>
          <DialogDescription asChild>
            <div className="text-sm">{shown.description}</div>
          </DialogDescription>
        </DialogHeader>
        <ErrorNotice error={error} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            취소
          </Button>
          <Button
            variant={shown.destructive ? 'destructive' : 'default'}
            onClick={run}
            disabled={busy || confirmDisabled}
          >
            {busy ? '처리 중…' : shown.confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
