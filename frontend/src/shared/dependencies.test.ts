/**
 * 운영 의존(`dependencies`)에는 화면에 실려 나가는 것만 둔다 — 릴리스의 의존 취약점 점검은 운영 의존만
 * 본다(`npm audit --omit=dev`, ADR 0113).
 *
 * shadcn 은 빌드 때 스타일 한 줄(`@import "shadcn/tailwind.css"`)에만 쓰이는 CLI 인데 운영 의존에 있어,
 * 배포 번들에 없는 경로(shadcn → @dotenvx/dotenvx → conf → semver)의 경고가 릴리스마다 남아 진짜 경고를
 * 가렸다(2026-12-19 점검 M6). `shadcn add` · `init` 이 다시 운영 의존으로 적을 수 있어 글자로 잡아 둔다.
 */

// 파일을 글자로 읽는 시험 — Node 의 타입이 필요하다(vitest 4 는 그것을 함께 들여오지 않는다).
/// <reference types="node" />
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

interface Manifest {
  dependencies?: Record<string, string>
  devDependencies?: Record<string, string>
}

const manifest = JSON.parse(readFileSync('package.json', 'utf-8')) as Manifest

/** 앱 코드 — 시험 · 생성된 타입(`*.d.ts`)은 뺀다. */
function appFiles(): string[] {
  return readdirSync('src', { recursive: true, encoding: 'utf-8' })
    .filter((name) => /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name))
    .filter((name) => !name.endsWith('.d.ts'))
    .map((name) => join('src', name))
}

describe('프론트 의존', () => {
  it('빌드 때만 쓰는 shadcn CLI 는 개발 의존이다', () => {
    expect(Object.keys(manifest.dependencies ?? {})).not.toContain('shadcn')
    expect(Object.keys(manifest.devDependencies ?? {})).toContain('shadcn')
  })

  it('앱 코드는 shadcn 을 스크립트로 가져오지 않는다 — 가져오면 번들에 실려 운영 의존이 된다', () => {
    const files = appFiles()
    // 아무것도 안 읽고 통과하는 일이 없게 — 경로가 틀어지면 이 시험이 빈다.
    expect(files.length).toBeGreaterThan(100)
    const importing = files.filter((file) =>
      /(?:from\s+|import\s*\(\s*|import\s+)['"]shadcn(?:\/[^'"]*)?['"]/.test(
        readFileSync(file, 'utf-8'),
      ),
    )
    expect(importing).toEqual([])
  })
})
