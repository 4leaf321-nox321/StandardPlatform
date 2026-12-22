/**
 * 확인 창 — **실패하면 닫지 않고 그 말을 보이되, 다음에 열 때는 지운다.**
 *
 * 창은 부르는 쪽에 놓인 채 `open` 만 바뀐다. 실패를 안 지우던 때는 다음 대상의 창이 앞 대상의
 * 실패를 띄운 채 열렸다.
 */

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { ConfirmDialog } from '@/shared/components/ConfirmDialog'

function dialog(open: boolean, title: string, onConfirm: () => Promise<void>) {
  return (
    <ConfirmDialog
      open={open}
      title={title}
      description="무엇이 사라지는지"
      confirmLabel="삭제"
      onConfirm={onConfirm}
      onClose={vi.fn()}
    />
  )
}

describe('확인 창', () => {
  it('실패는 창에 남기고, 닫았다 다시 열면 지난 실패를 보이지 않는다', async () => {
    const refuse = vi.fn().mockRejectedValue(new Error('A 는 쓰이고 있어 삭제할 수 없습니다'))
    const { rerender } = render(dialog(true, 'A 삭제', refuse))
    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    expect(await screen.findByText('A 는 쓰이고 있어 삭제할 수 없습니다')).toBeInTheDocument()

    rerender(dialog(false, 'A 삭제', refuse))
    rerender(dialog(true, 'B 삭제', vi.fn().mockResolvedValue(undefined)))
    expect(screen.getByRole('heading', { name: 'B 삭제' })).toBeInTheDocument()
    expect(screen.queryByText('A 는 쓰이고 있어 삭제할 수 없습니다')).toBeNull()
  })

  it('사라지는 동안에도 열려 있던 말을 보인다 — 부르는 쪽은 대상을 비우며 닫는다', () => {
    // 창은 닫히는 애니메이션이 끝날 때까지 남아 있다. jsdom 에는 애니메이션이 없어 그 이름만 흉내 낸다 —
    // 브라우저처럼 **읽을 때마다** 지금의 것을 답한다(창은 열릴 때 받은 스타일을 닫힐 때 다시 읽는다).
    const real = window.getComputedStyle.bind(window)
    const styles = vi.spyOn(window, 'getComputedStyle').mockImplementation(
      (node, pseudo) =>
        new Proxy(real(node, pseudo), {
          get: (target, key) =>
            key === 'animationName'
              ? node.getAttribute('data-state') === 'closed'
                ? 'exit'
                : 'enter'
              : Reflect.get(target, key, target),
        }),
    )
    try {
      const nobody = undefined as { name: string } | undefined
      const { rerender } = render(dialog(true, '홍길동 을(를) 제외합니다', vi.fn()))
      rerender(dialog(false, `${nobody?.name} 을(를) 제외합니다`, vi.fn()))
      expect(screen.getByText('홍길동 을(를) 제외합니다')).toBeInTheDocument()
      expect(screen.queryByText(/undefined/)).toBeNull()
    } finally {
      styles.mockRestore()
    }
  })
})
