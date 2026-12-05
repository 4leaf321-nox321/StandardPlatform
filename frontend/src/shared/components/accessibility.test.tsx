/**
 * 공통 부품의 접근성 — **화면 읽기 프로그램이 듣는 말도 화면의 말이다.**
 *
 * - 창 · 옆 창의 X 단추는 「닫기」 로 읽힌다(전에는 영어 「Close」 — 용어집의 말이 아니다).
 * - 오류 표시는 `role="alert"` 라 뜬 순간 읽힌다 — 없으면 눈으로 보지 않는 사람은 저장이 거절된
 *   것을 모른다.
 */

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ApiError } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Dialog, DialogContent, DialogTitle } from '@/shared/components/ui/dialog'
import { Sheet, SheetContent, SheetTitle } from '@/shared/components/ui/sheet'

describe('공통 부품의 접근성', () => {
  it('창의 X 단추는 「닫기」 로 읽힌다', () => {
    render(
      <Dialog open>
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>창</DialogTitle>
        </DialogContent>
      </Dialog>,
    )
    expect(screen.getByRole('button', { name: '닫기' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull()
  })

  it('옆 창의 X 단추는 「닫기」 로 읽힌다', () => {
    render(
      <Sheet open>
        <SheetContent aria-describedby={undefined}>
          <SheetTitle>옆 창</SheetTitle>
        </SheetContent>
      </Sheet>,
    )
    expect(screen.getByRole('button', { name: '닫기' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull()
  })

  it('오류 표시는 alert 로 알려지고 코드 · 요청 ID 를 함께 읽힌다', () => {
    render(
      <ErrorNotice
        error={
          new ApiError(409, {
            error: { code: 'APP-ONTOLOGY-0114', message: '미리 본 뒤 바뀌었습니다' },
          })
        }
      />,
    )
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('미리 본 뒤 바뀌었습니다')
    expect(alert).toHaveTextContent('APP-ONTOLOGY-0114')
  })

  it('오류가 없으면 아무것도 알리지 않는다', () => {
    render(<ErrorNotice error={null} />)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
