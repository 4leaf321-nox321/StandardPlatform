/**
 * 화면 용어(`docs/용어.md`) — **문맥 없이 판정할 수 있는 말만** 화면 문구에서 찾는다.
 *
 * 「고르세요」 는 2026-11-28 문구 정리에서 「선택하세요」 로 수정한 말인데, 그 뒤에 만든 화면(열람 제한)에
 * 다시 들어왔다. 상태 표시의 「비활성화」 도 같다 — 용어집은 목록 · 배지를 「비활성」, 단추만 「활성화 ·
 * 비활성화」 로 정했는데 행동 · 상태 흐름의 목록이 비활성인 항목을 「비활성화」 로 표시했다(2026-12-19).
 * 사람이 눈으로 잡던 것이라 새 화면마다 되풀이되어 글자로 잡아 둔다.
 *
 * 문자열과 JSX 글만 본다 — 주석은 설명이 우선이라 용어집 밖이고, TypeScript 로 읽어 주석을 뺀다.
 * 「고른 · 골라 · 넣다 · 빼기」 처럼 다른 뜻으로도 쓰이거나(「고르게 퍼진」) 옛 화면에 아직 남은 말은
 * 여기서 보지 않는다 — 문맥 없이 판정하면 거짓 경보가 나고, 거짓 경보가 잦은 시험은 결국 읽히지 않는다.
 */

// 소스 파일을 글자로 읽는 시험 — Node 의 타입이 필요하다(vitest 4 는 그것을 함께 들여오지 않는다).
/// <reference types="node" />
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

interface Spot {
  where: string
  text: string
}

/** 화면 코드 — 시험 · 생성된 타입(`*.d.ts`)은 뺀다. */
function screenFiles(): string[] {
  return readdirSync('src', { recursive: true, encoding: 'utf-8' })
    .filter((name) => /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name))
    .filter((name) => !name.endsWith('.d.ts'))
    .map((name) => join('src', name))
}

function parse(name: string, text: string): ts.SourceFile {
  return ts.createSourceFile(
    name,
    text,
    ts.ScriptTarget.Latest,
    true,
    name.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
}

/** 문자열 · 템플릿 조각 · JSX 글 — 화면에 나갈 수 있는 글자. */
function isText(node: ts.Node): node is ts.LiteralLikeNode {
  return (
    ts.isStringLiteral(node) ||
    ts.isNoSubstitutionTemplateLiteral(node) ||
    ts.isTemplateHead(node) ||
    ts.isTemplateMiddle(node) ||
    ts.isTemplateTail(node) ||
    ts.isJsxText(node)
  )
}

function spot(source: ts.SourceFile, node: ts.Node, text: string): Spot {
  const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1
  return { where: `${source.fileName}:${line}`, text: text.trim() }
}

/** 배지 안의 글 — `<Badge>비활성화</Badge>` · `<Badge>{'비활성화'}</Badge>`. */
function badgeText(node: ts.JsxElement): string {
  return node.children
    .map((child) => {
      if (ts.isJsxText(child)) return child.text
      if (ts.isJsxExpression(child) && child.expression && isText(child.expression)) {
        return child.expression.text
      }
      return ''
    })
    .join('')
    .trim()
}

/** 쓰지 않는 말 — 문맥 없이 어긋난 것으로 판정되는 것만. */
const NEVER: { said: string; instead: string }[] = [
  { said: '고르세요', instead: '선택하세요' },
  { said: '(비활성화)', instead: '(비활성) — 상태 표시는 「비활성」, 단추만 「비활성화」' },
]

function misusesIn(source: ts.SourceFile): Spot[] {
  const found: Spot[] = []
  const visit = (node: ts.Node) => {
    if (isText(node)) {
      for (const one of NEVER) {
        if (node.text.includes(one.said)) {
          found.push(spot(source, node, `「${one.said}」 → ${one.instead}: ${node.text}`))
        }
      }
    }
    if (
      ts.isJsxElement(node) &&
      node.openingElement.tagName.getText(source) === 'Badge' &&
      badgeText(node) === '비활성화'
    ) {
      found.push(spot(source, node, '배지 「비활성화」 → 「비활성」(상태 표시)'))
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  return found
}

describe('화면 용어', () => {
  it('용어집에서 쓰지 않기로 한 말(「고르세요」 · 상태 「비활성화」)이 화면 문구에 없다', () => {
    const files = screenFiles()
    // 아무것도 안 읽고 통과하는 일이 없게 — 경로가 틀어지면 이 시험이 빈다.
    expect(files.length).toBeGreaterThan(100)
    const found = files
      .flatMap((file) => misusesIn(parse(file, readFileSync(file, 'utf-8'))))
      .map((one) => `${one.where} ${one.text}`)
    expect(found).toEqual([])
  })

  it('주석과 단추는 보지 않고, 문자열 · JSX 글 · 배지를 본다', () => {
    const source = parse(
      'snippet.tsx',
      [
        '// 고르세요 — 주석은 설명이라 보지 않는다',
        '/* (비활성화) */',
        'export const Snippet = ({ on }: { on: boolean }) => (',
        '  <div>',
        '    {/* 고르세요 */}',
        '    <option value="">고르세요</option>',
        "    <Button>{on ? '비활성화' : '활성화'}</Button>",
        '    <Badge variant="outline">비활성화</Badge>',
        '    <span>{`행동 「${on}」 로만(비활성화)`}</span>',
        '  </div>',
        ')',
      ].join('\n'),
    )
    expect(misusesIn(source).map((one) => one.where)).toEqual([
      'snippet.tsx:6',
      'snippet.tsx:8',
      'snippet.tsx:9',
    ])
  })
})
