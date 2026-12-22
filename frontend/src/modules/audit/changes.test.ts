/**
 * 감사 기록의 「바뀐 것」 펴기 — **기록마다 모양이 다르다.** 어느 모양이든 내용을 잃지 않고, 전 · 후를
 * 통째로 담은 것은 달라진 칸만 남긴다.
 */

import { describe, expect, it } from 'vitest'

import { changeRows, changeSummary, shownValue } from '@/modules/audit/changes'

const summary = (changes: Record<string, unknown>) => changeSummary(changeRows(changes))

describe('changeRows', () => {
  it('속성 전체의 전 · 후는 달라진 칸만 남긴다 — 없던 칸 · 없어진 칸도', () => {
    const rows = changeRows({
      properties: {
        before: { severity: '중', model: 'm1', note: '옛 메모' },
        after: { severity: '상', model: 'm1', cost: 12 },
      },
    })
    expect(rows).toEqual([
      { field: '속성 › severity', diff: true, before: '중', after: '상' },
      { field: '속성 › note', diff: true, before: '옛 메모', after: undefined },
      { field: '속성 › cost', diff: true, before: undefined, after: 12 },
    ])
  })

  it('기록 전체가 전 · 후인 것(설정 저장)도 같다', () => {
    expect(
      summary({
        before: { input_keys: [], revision_key: 'family' },
        after: { input_keys: [], revision_key: 'stage' },
      }),
    ).toBe('revision_key: family → stage')
    // 새로 만들었거나 지운 것 — 한쪽만 온다.
    expect(summary({ after: { name: '단가', workspaces: ['hq'] } })).toBe(
      '이름: — → 단가, workspaces: — → ["hq"]',
    )
    expect(summary({ before: { note: '확인함' }, after: null })).toBe('note: 확인함 → —')
  })

  it('켜고 끄기는 전 → 후로 읽는다', () => {
    expect(summary({ was: false, enabled: true })).toBe('활성: 아니오 → 예')
    expect(summary({ was: true, core: false })).toBe('코어 공개: 예 → 아니오')
  })

  it('안에 든 전 · 후 여럿(관계 제안 수정)도 칸마다 편다', () => {
    expect(
      summary({ changed: { confidence: { before: 0.4, after: 0.9 } }, relation: 'made_by' }),
    ).toBe('changed › 확신도: 0.4 → 0.9, 관계 종류: made_by')
  })

  it('타입이 정한 속성의 키는 옮기지 않는다 — 우연히 status 여도 객체의 상태가 아니다', () => {
    const [row] = changeRows({ properties: { before: { status: 'a' }, after: { status: 'b' } } })
    expect(row.field).toBe('속성 › status')
  })

  it('표식(`_` 로 시작)은 칸이 아니고, 모르는 모양은 그대로 보인다', () => {
    expect(changeRows({ _bulk: 'b1' })).toEqual([])
    expect(changeRows(null)).toEqual([])
    // 전 · 후 곁에 다른 것이 섞였으면 펴지 않는다 — 편 것만 보이면 그것을 잃는다.
    expect(summary({ x: { before: 1, after: 2, why: 'z' } })).toBe(
      'x: {"before":1,"after":2,"why":"z"}',
    )
  })
})

describe('changeSummary', () => {
  it('번호뿐인 값은 목록에서 빼고, 긴 값은 자른다', () => {
    const id = '299db682-dae8-4e33-93f9-64902beb4544'
    expect(summary({ dst: id, src: id, src_label: '설명회', dst_label: '색감' })).toBe(
      '출발: 설명회, 도착: 색감',
    )
    // 고친 것이면 번호라도 남긴다 — 바뀌었다는 사실까지 빠지면 안 된다.
    expect(summary({ owner_workspace_id: { before: null, after: id } })).toContain('소유 부서: —')
    const long = summary({ note: { before: '', after: '가'.repeat(500) } })
    expect(long.length).toBeLessThan(100)
    expect(long.endsWith('…')).toBe(true)
    expect(summary({})).toBe('—')
  })
})

describe('shownValue', () => {
  it('객체 · 목록 · 빈 값이 [object Object] 나 빈칸이 되지 않는다', () => {
    expect([null, '', 0, false, [1, 2], { a: 1 }].map(shownValue)).toEqual([
      '—',
      '—',
      '0',
      '아니오',
      '[1,2]',
      '{"a":1}',
    ])
  })
})
