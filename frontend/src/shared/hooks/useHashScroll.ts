/**
 * 주소의 `#자리` 로 내려간다 — **위의 칸이 늦게 와서 밀려나도 따라간다.**
 *
 * 서버 · 온톨로지 화면의 칸들은 저마다 제 자료를 받아 온다. 열자마자 한 번만 내려가면 그때는 위의
 * 칸이 아직 비어 있어, 채워지는 순간 찾던 칸이 화면 밖으로 밀려난다 — 「자동 파이프라인」 을 눌렀는데
 * 엉뚱한 표가 보인다. 그래서 잠시 동안 높이가 바뀔 때마다 다시 맞춘다.
 *
 * **사람이 움직이기 시작하면 놓는다.** 계속 붙들면 스크롤이 안 되는 화면이 된다.
 */

import { useEffect } from 'react'
import type { RefObject } from 'react'
import { useLocation } from 'react-router-dom'

/** 칸들이 자료를 받아 자리를 잡기까지 — 이 뒤로는 따라가지 않는다. */
const FOLLOW_MS = 5000

/** `#자리` 의 이름 — 못 읽는 주소(`#%E0%A4`)는 자리가 없는 것과 같다. */
function anchorOf(hash: string): string {
  try {
    return decodeURIComponent(hash.slice(1))
  } catch {
    return ''
  }
}

export function useHashScroll(container: RefObject<HTMLElement | null>): void {
  // `key` — 같은 링크를 다시 눌러도 다시 내려간다.
  const { hash, key } = useLocation()

  useEffect(() => {
    const root = container.current
    const id = anchorOf(hash)
    if (!root || !id) return

    const go = () => document.getElementById(id)?.scrollIntoView?.({ block: 'start' })
    go()
    // 시험 환경(jsdom)에는 없다 — 그때는 한 번으로 끝낸다.
    if (typeof ResizeObserver === 'undefined') return

    const watcher = new ResizeObserver(go)
    watcher.observe(root)
    const release = () => watcher.disconnect()
    const timer = window.setTimeout(release, FOLLOW_MS)
    const moves = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const
    for (const one of moves) window.addEventListener(one, release, { passive: true })
    return () => {
      release()
      window.clearTimeout(timer)
      for (const one of moves) window.removeEventListener(one, release)
    }
  }, [container, hash, key])
}
