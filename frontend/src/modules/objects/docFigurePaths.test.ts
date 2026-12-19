/**
 * 문서 속 그림이 부르는 API 경로 — **slug · id 는 조각마다 인코딩해 붙인다**(2026-12-19 점검 C5).
 *
 * 본문의 표시에서 푼 `/` · `?` 가 경로에 그대로 붙으면 브라우저가 `..` 를 정리해 같은 출처의 다른
 * API 를 불렀다(`/api/metrics/../health?/series` → `/api/health`). 그림이 꼴을 먼저 보지만
 * (`MetricFigure` · `EmbedFigure`), 길 자체도 조각을 바꾸지 않는다.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const client = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/shared/api/client', () => ({ api: { get: client.get }, downloadFile: vi.fn() }))

import { metricsApi } from '@/modules/metrics/api'
import { viewApi } from '@/modules/objects/api'

/** fetch 가 실제로 부를 경로 — 브라우저처럼 `..` 를 정리한다. */
function pathnameOf(path: string): string {
  return new URL(`/api${path}`, 'http://sp.example').pathname
}

function asked(): string[] {
  return client.get.mock.calls.map(([path]) => String(path))
}

describe('문서 속 그림이 부르는 API 경로', () => {
  beforeEach(() => client.get.mockReset())

  it('표시에서 푼 / · ? 가 든 slug · id 도 제 경로 안에 머문다', () => {
    metricsApi.series('../health?')
    metricsApi.get('../health?')
    metricsApi.savedAnalysis('claims', '../../health')
    viewApi.list('../graph/overview?')
    expect(asked()).toEqual([
      '/metrics/..%2Fhealth%3F/series',
      '/metrics/..%2Fhealth%3F',
      '/metrics/claims/saved-analyses/..%2F..%2Fhealth',
      '/objects/..%2Fgraph%2Foverview%3F/views',
    ])
    // 전에는 `/api/health` · `/api/graph/overview` 가 됐다.
    expect(asked().map(pathnameOf)).toEqual([
      '/api/metrics/..%2Fhealth%3F/series',
      '/api/metrics/..%2Fhealth%3F',
      '/api/metrics/claims/saved-analyses/..%2F..%2Fhealth',
      '/api/objects/..%2Fgraph%2Foverview%3F/views',
    ])
  })

  it('보통 slug · id 는 그대로다', () => {
    const id = '1d2c3b4a-5e6f-4a7b-8c9d-0e1f2a3b4c01'
    metricsApi.series('cases', { split: 'symptom' })
    metricsApi.savedAnalysis('claims', id)
    viewApi.list('claim')
    expect(asked()).toEqual([
      '/metrics/cases/series?split=symptom',
      `/metrics/claims/saved-analyses/${id}`,
      '/objects/claim/views',
    ])
  })
})
