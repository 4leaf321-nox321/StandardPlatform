/**
 * 화면 안쪽의 자리(ADR 0125) — **「메뉴 찾기」 가 보내는 곳이 실제로 있는가.**
 *
 * 주소에 화면이 없으면 「없는 페이지」 로 떨어지고, `#자리` 가 화면에 없으면 엉뚱한 데서 멈춘다 — 둘 다
 * 찾은 사람에게는 고장으로 보인다. 자리 이름은 여기 목록과 화면의 `id` 두 곳에 있어, 한쪽만 바꾸면
 * 조용히 어긋난다.
 */

import { describe, expect, it } from 'vitest'

import { router } from '@/routes/router'
import {
  ONTOLOGY_PLACES,
  ONTOLOGY_SECTIONS,
  QUALITY_PLACES,
  SERVER_PLACES,
  SERVER_TABS,
  serverTabOf,
} from '@/shared/layout/places'

interface RouteLike {
  path?: string
  children?: RouteLike[]
}

function pathsOf(routes: RouteLike[], prefix = ''): string[] {
  return routes.flatMap((route) => {
    const here =
      route.path === undefined
        ? prefix
        : route.path.startsWith('/')
          ? route.path
          : `${prefix.replace(/\/$/, '')}/${route.path}`
    return [here, ...pathsOf(route.children ?? [], here)]
  })
}

const PLACES = [...SERVER_PLACES, ...ONTOLOGY_PLACES, ...QUALITY_PLACES]

const SOURCES = Object.entries(
  import.meta.glob<string>('/src/modules/**/*.tsx', {
    query: '?raw',
    import: 'default',
    eager: true,
  }),
).filter(([path]) => !path.endsWith('.test.tsx'))

describe('화면 안쪽의 자리', () => {
  it('주소의 화면이 라우터에 있다', () => {
    const known = new Set(pathsOf(router.routes as RouteLike[]))
    for (const place of PLACES) {
      const path = place.to.split(/[?#]/)[0]
      expect(known, `「${place.label}」 의 ${path} 에 대응 라우트가 없습니다`).toContain(path)
    }
  })

  it('`#자리` 가 화면에 실제로 있다', () => {
    const anchored = PLACES.filter((one) => one.to.includes('#'))
    expect(anchored.length).toBeGreaterThan(10)
    for (const place of anchored) {
      const id = place.to.split('#')[1]
      const holds = SOURCES.some(([, source]) => source.includes(`id="${id}"`))
      expect(holds, `「${place.label}」 의 자리 #${id} 를 가진 화면이 없습니다`).toBe(true)
    }
  })

  it('이름이 겹치지 않는다 — 찾은 줄 둘이 같은 말이면 고를 수 없다', () => {
    const shown = PLACES.map((one) => `${one.to.split(/[?#]/)[0]} ${one.under ?? ''} ${one.label}`)
    expect(new Set(shown).size).toBe(shown.length)
  })

  it('탭이 빠진 주소도 그 자리가 든 탭을 안다', () => {
    expect(serverTabOf('#autopipe')).toBe('portal')
    expect(serverTabOf('#call-examples')).toBe('ai')
    expect(serverTabOf('#extensions')).toBe('status')
    expect(serverTabOf('')).toBeUndefined()
    expect(serverTabOf('#없는-자리')).toBeUndefined()
  })

  it('서버의 탭과 온톨로지의 줄이 하나도 빠지지 않았다', () => {
    const labels = SERVER_PLACES.filter((one) => !one.under).map((one) => one.label)
    expect(labels).toEqual(Object.values(SERVER_TABS))
    for (const one of ONTOLOGY_SECTIONS) {
      expect(ONTOLOGY_PLACES.some((place) => place.label === one.label)).toBe(true)
    }
  })
})
