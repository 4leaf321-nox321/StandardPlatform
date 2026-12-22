/**
 * 온톨로지 › 찾기 설정 — **어느 타입을 무엇으로 찾게 할지** 고르는 두 자리.
 *
 *   뜻으로 찾기         검색에서 글자가 달라도 뜻이 가까운 객체 (ADR 0052 · 0054)
 *   문서 속 이름 찾기   문서 본문에 링크 없이 적힌 객체 이름 (ADR 0122)
 *
 * 둘 다 타입마다 한 줄씩 정하는 설정이라 「서버」 가 아니라 여기 있다(ADR 0125) — 타입을 만든 사람이
 * 그 자리에서 잇달아 정한다. 서버 화면에 있던 때는 타입이 늘수록 표 둘이 길어져, 그 아래의 설정들이
 * 화면 네 장 밖으로 밀려났다. 모델이 준비됐는지(뜻으로 찾기 · 리랭커)는 「서버 › 상태」 가 말한다.
 */

import { useRef } from 'react'
import { Link } from 'react-router-dom'

import { MentionTargetsPanel } from '@/modules/mentions/MentionTargetsPanel'
import { SemanticPanel } from '@/modules/semantic/SemanticPanel'
import { useHashScroll } from '@/shared/hooks/useHashScroll'

export default function OntologySearchPage() {
  const body = useRef<HTMLDivElement>(null)
  useHashScroll(body)

  return (
    <div className="space-y-8 pb-6" ref={body}>
      <p className="text-muted-foreground text-sm">
        어느 타입을 무엇으로 찾을지 선택합니다. 계산에 쓰는 모델이 준비됐는지는{' '}
        <Link to="/admin/server" className="underline underline-offset-4">
          서버 › 상태
        </Link>
        에서 확인합니다.
      </p>
      <div id="semantic" className="scroll-mt-4">
        <SemanticPanel />
      </div>
      <div id="mentions" className="scroll-mt-4">
        <MentionTargetsPanel />
      </div>
    </div>
  )
}
