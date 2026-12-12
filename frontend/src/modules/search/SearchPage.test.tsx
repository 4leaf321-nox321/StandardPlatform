/**
 * 검색 화면이 지키는 것 — **왜 걸렸는지 말하고, 주소가 상태고, 좁힐 수 있다.**
 */

import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const searchApi = vi.hoisted(() => ({ find: vi.fn() }))
vi.mock('@/modules/search/api', () => ({ searchApi }))
const ontologyApi = vi.hoisted(() => ({
  groups: vi.fn(async () => [
    { id: 'g1', slug: 'mobile', label: '모바일', icon: '', audience: 'all', sort_order: 0 },
  ]),
  types: vi.fn(async () => [
    { slug: 'vendor', list_view: {} },
    { slug: 'tool', list_view: { search: ['label', 'properties.vendor_code'] } },
  ]),
  properties: vi.fn(async (slug: string) =>
    slug === 'tool' ? [{ key: 'vendor_code', label: '공급사 코드' }] : [],
  ),
}))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))

const RESULT = {
  q: 'ansys',
  total: 3,
  types: [
    { type_slug: 'vendor', type_label: '공급사', icon: 'Building2', count: 2 },
    { type_slug: 'tool', type_label: '툴', icon: 'Cog', count: 1 },
  ],
  items: [
    {
      id: 'a1',
      type_slug: 'vendor',
      type_label: '공급사',
      icon: 'Building2',
      label: 'ANSYS Inc.',
      key: 'V-001',
      matched: 'label',
      matched_text: '',
    },
    {
      id: 'b2',
      type_slug: 'tool',
      type_label: '툴',
      icon: 'Cog',
      label: '구조 해석기',
      key: null,
      matched: 'alias',
      matched_text: 'Ansys Mechanical (plm)',
    },
  ],
  limit: 50,
  offset: 0,
  min_query: 2,
}

async function open(url: string) {
  const { default: SearchPage } = await import('@/modules/search/SearchPage')
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/search" element={<SearchPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('검색', () => {
  // 부른 횟수를 보는 시험이 있다 — 앞 시험의 호출이 남으면 그 셈이 틀어진다.
  beforeEach(() => searchApi.find.mockClear())

  it('이름에 없는 말로 걸린 줄은 왜 걸렸는지 적는다', async () => {
    // **안 적으면 엉뚱해 보이는 줄이 오류로 읽힌다.** 외부에서 온 것은 저쪽 코드로
    // 기억되고 있어서, 그 별칭이 곧 사람이 아는 유일한 이름일 때가 있다.
    searchApi.find.mockResolvedValue(RESULT)
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText('ANSYS Inc.')).toBeInTheDocument())

    expect(screen.getByText(/별칭: Ansys Mechanical \(plm\)/)).toBeInTheDocument()
    // 이름으로 걸린 줄에는 안 적는다 — 당연한 것을 적으면 그 자리를 아무도 안 읽는다.
    expect(screen.queryByText('이름')).not.toBeInTheDocument()
  })

  it('꼭 맞는 줄에만 「꼭 맞음」 을 적는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      items: [{ ...RESULT.items[0], exact: true }, RESULT.items[1]],
    })
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText('ANSYS Inc.')).toBeInTheDocument())
    expect(screen.getAllByText('꼭 맞음')).toHaveLength(1)
    expect(screen.getByRole('link', { name: /ANSYS Inc\./ })).toHaveTextContent('꼭 맞음')
  })

  it('줄은 그 객체로 간다', async () => {
    searchApi.find.mockResolvedValue(RESULT)
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText('ANSYS Inc.')).toBeInTheDocument())
    expect(screen.getByRole('link', { name: /ANSYS Inc./ })).toHaveAttribute('href', '/o/vendor/a1')
  })

  it('타입 단추로 좁히면 그 타입만 다시 묻는다', async () => {
    searchApi.find.mockResolvedValue(RESULT)
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText('ANSYS Inc.')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: /공급사 2/ }))
    await waitFor(() =>
      expect(searchApi.find).toHaveBeenLastCalledWith('ansys', {
        type: 'vendor',
        offset: 0,
        meaning: true,
      }),
    )
  })

  it('좁히면 그 말로 거른 타입 목록으로 넘기고, 목록이 다른 칸으로 찾으면 말한다', async () => {
    searchApi.find.mockResolvedValue(RESULT)
    await open('/search?q=ansys&type=vendor')
    expect(await screen.findByRole('link', { name: '목록에서 보기' })).toHaveAttribute(
      'href',
      '/o/vendor?q=ansys',
    )
    // 기본(이름 · 식별자)으로 찾는 타입은 더 말하지 않는다.
    expect(screen.queryByText(/목록은 .*(으)로 찾습니다/)).not.toBeInTheDocument()

    await open('/search?q=ansys&type=tool')
    expect(
      await screen.findByText(
        '목록은 이름 · 공급사 코드(으)로 찾습니다 — 수가 여기와 다를 수 있습니다',
      ),
    ).toBeInTheDocument()
  })

  it('좁힌 뒤에도 「전체」 는 전체 수고, 다른 타입 단추가 그대로 선다', async () => {
    // 서버는 좁히면 types · total 을 그 타입 것으로 준다 — 그것을 그대로 쓰던 때는 「전체 3」
    // 이 「전체 2」 가 되고 「툴」 단추가 사라졌다(2026-10-08).
    const narrowed = {
      ...RESULT,
      total: 2,
      types: [RESULT.types[0]],
      items: [RESULT.items[0]],
    }
    searchApi.find.mockImplementation(async (_q: string, options?: { type?: string | null }) =>
      options?.type ? narrowed : RESULT,
    )
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText('ANSYS Inc.')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('button', { name: /공급사 2/ }))
    await waitFor(() => expect(screen.queryByText('구조 해석기')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: '전체 3' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /툴 1/ })).toBeInTheDocument()
  })

  it('좁힌 주소로 바로 들어와도 안 좁힌 수를 따로 물어 단추를 세운다', async () => {
    const narrowed = { ...RESULT, total: 2, types: [RESULT.types[0]], items: [RESULT.items[0]] }
    searchApi.find.mockImplementation(async (_q: string, options?: { type?: string | null }) =>
      options?.type ? narrowed : RESULT,
    )
    await open('/search?q=ansys&type=vendor')
    expect(await screen.findByRole('button', { name: '전체 3' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /툴 1/ })).toBeInTheDocument()
    expect(searchApi.find).toHaveBeenCalledWith('ansys')
  })

  it('아직 안 쳤으면 무엇을 칠 수 있는지 말한다', async () => {
    searchApi.find.mockResolvedValue(RESULT)
    await open('/search')
    expect(screen.getByText('무엇을 찾으시나요')).toBeInTheDocument()
    expect(searchApi.find).not.toHaveBeenCalled()
  })

  it('너무 짧으면 그렇다고 말한다 — 빈 결과를 오류로 읽지 않게', async () => {
    searchApi.find.mockResolvedValue({ ...RESULT, total: 0, types: [], items: [] })
    await open('/search?q=볼')
    await waitFor(() => expect(screen.getByText('2글자 이상 쳐 주세요')).toBeInTheDocument())
  })

  it('섞어 볼 때 잘렸으면 좁히라고 말한다', async () => {
    // 여기에 쪽 넘기기를 붙이면 「몇 건 중 몇 건」 이 거짓말이 된다 — 타입마다 따로
    // 세고 투영 타입은 첫 쪽에만 얹기 때문이다.
    searchApi.find.mockResolvedValue({ ...RESULT, total: 120 })
    await open('/search?q=ansys')
    await waitFor(() => expect(screen.getByText(/120건 중 2건/)).toBeInTheDocument())
  })

  it('「전체」 는 첫 쪽에 얹은 부서 · 계정까지 센다', async () => {
    // 서버의 `total` 은 쪽을 넘겨 닿는 객체 줄의 수다 — 부서 · 계정은 `projected` 로 따로 온다.
    // `total` 만 보이면 「계정」 단추 수가 「전체」 보다 커 보였다.
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 3,
      projected: 4,
      types: [...RESULT.types, { type_slug: 'user', type_label: '계정', icon: 'User', count: 4 }],
    })
    await open('/search?q=ansys')
    expect(await screen.findByRole('button', { name: '전체 7' })).toBeInTheDocument()
    expect(screen.getByText(/7건 중 2건/)).toBeInTheDocument()
  })

  it('기록은 섞지 않고 수로 말하며, 그 타입을 고르면 본다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      types: [
        ...RESULT.types,
        { type_slug: 'case', type_label: '시장 서비스', icon: '', count: 900, usage: 'log' },
      ],
      records: 900,
    })
    await open('/search?q=ansys')
    await waitFor(() =>
      expect(screen.getByText(/기록 900건은 여기 섞지 않았습니다/)).toBeInTheDocument(),
    )
    expect(screen.getByRole('button', { name: /시장 서비스 900/ })).toHaveTextContent('기록')
  })

  it('게시판 글은 따로 서고 그 글로, 나머지는 그 말로 거른 게시판으로 간다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 0,
      types: [],
      items: [],
      posts: [
        {
          id: 'p1',
          title: '핀 문의',
          author_name: '김설계',
          created_at: '2026-10-20T09:00:00+09:00',
          comment_count: 2,
          snippet: '…설명 끝에 ansys 규격서는 어디에…',
        },
      ],
      posts_total: 7,
    })
    await open('/search?q=ansys')
    const section = await screen.findByRole('region', { name: '게시판 글' })
    expect(section).toHaveTextContent('게시판 글 7건')
    expect(screen.getByRole('link', { name: /핀 문의/ })).toHaveAttribute('href', '/board/p1')
    expect(screen.getByText(/ansys 규격서는 어디에/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '게시판에서 7건 모두 보기' })).toHaveAttribute(
      'href',
      '/board?q=ansys',
    )
    // 객체는 없고 글만 있다 — 「맞는 것이 없다」 고 하면 아래의 글과 어긋난다.
    expect(screen.getByText('맞는 객체가 없습니다')).toBeInTheDocument()
  })

  it('정의 · 지표 · 저장된 뷰는 따로 서고, 다른 이름으로 걸렸으면 그 이름을 적는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 0,
      types: [],
      items: [],
      definitions: [
        {
          kind: 'type',
          slug: 'cs_case',
          label: '시장 서비스 건',
          type_slug: 'cs_case',
          type_label: '시장 서비스 건',
          matched: 'alias',
          alias: 'CS 건',
          description: '고객이 맡긴 수리 한 건',
        },
        {
          kind: 'metric',
          slug: 'cs_monthly',
          label: '월별 접수',
          type_slug: 'cs_case',
          type_label: '시장 서비스 건',
          matched: 'label',
          alias: '',
          description: '',
        },
        {
          kind: 'view',
          slug: 'v1',
          label: 'CS 건 이번 달',
          type_slug: 'cs_case',
          type_label: '시장 서비스 건',
          matched: 'label',
          alias: '',
          description: '',
          view_query: {
            q: '',
            conditions: [{ field: 'symptom', op: 'eq', value: '소음' }],
            status: null,
          },
        },
        {
          kind: 'relation',
          slug: 'serviced_by',
          label: 'CS 처리 센터',
          type_slug: '',
          type_label: '',
          matched: 'label',
          alias: '',
          description: '',
        },
      ],
      definitions_total: 4,
    })
    await open('/search?q=CS 건')
    const section = await screen.findByRole('region', { name: '정의 · 지표 · 저장된 뷰' })
    expect(section).toHaveTextContent('정의 · 지표 · 저장된 뷰 4건')
    expect(
      screen.getByRole('link', { name: /시장 서비스 건.*다른 이름 「CS 건」/ }),
    ).toHaveAttribute('href', '/o/cs_case')
    expect(screen.getByRole('link', { name: /월별 접수/ })).toHaveAttribute(
      'href',
      '/metrics/cs_monthly',
    )
    // 저장된 뷰는 그 조건으로 연 목록 — 연도를 걸지 않는다.
    expect(screen.getByRole('link', { name: /CS 건 이번 달/ })).toHaveAttribute(
      'href',
      '/o/cs_case?f.symptom.eq=%EC%86%8C%EC%9D%8C&year=all&view=v1',
    )
    // 관계 종류는 열 화면이 관리 화면뿐이라 줄만 선다.
    expect(screen.getByText('CS 처리 센터').closest('a')).toBeNull()
    expect(screen.getByText('맞는 객체가 없습니다')).toBeInTheDocument()
  })

  it('뜻이 가까운 것은 글자로 찾은 줄과 따로 서고 그 객체로 간다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      meaning: [
        {
          id: 'm1',
          type_slug: 'part',
          type_label: '부품',
          icon: 'Cog',
          label: 'N12 후면 커버',
          key: 'PT-1',
          similarity: 0.66,
        },
      ],
      meaning_state: 'ready',
    })
    await open('/search?q=ansys')
    const section = await screen.findByRole('region', { name: '뜻이 가까운 것' })
    expect(section).toHaveTextContent('뜻이 가까운 것 1건')
    expect(screen.getByRole('link', { name: /N12 후면 커버/ })).toHaveAttribute(
      'href',
      '/o/part/m1',
    )
    // 첫 쪽의 물음에 뜻을 함께 묻는다.
    expect(searchApi.find).toHaveBeenCalledWith('ansys', {
      type: null,
      offset: 0,
      meaning: true,
    })
  })

  it('글자로 없어도 뜻이 가까운 것이 있으면 「없다」 로 끝내지 않는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 0,
      types: [],
      items: [],
      meaning: [
        {
          id: 'm1',
          type_slug: 'code',
          type_label: '불량 코드',
          icon: '',
          label: '침수',
          key: null,
          similarity: 0.47,
        },
      ],
      meaning_state: 'ready',
    })
    await open('/search?q=물에 빠짐')
    expect(await screen.findByRole('link', { name: /침수/ })).toBeInTheDocument()
    expect(screen.queryByText('맞는 것이 없습니다')).not.toBeInTheDocument()
    expect(screen.getByText(/그 글자가 포함된 객체는 없습니다/)).toBeInTheDocument()
  })

  it('관련도로 골랐으면 줄마다 관련도를 보이고 그렇게 골랐다고 말한다', async () => {
    // ADR 0072 — 리랭커가 질문과 함께 읽고 매긴 관련도. 줄은 이미 그 차례로 온다.
    searchApi.find.mockResolvedValue({
      ...RESULT,
      meaning: [
        {
          id: 'm1',
          type_slug: 'part',
          type_label: '부품',
          icon: 'Cog',
          label: 'MIC',
          key: 'PT-7',
          similarity: 0.52,
          relevance: 0.851,
        },
      ],
      meaning_state: 'ready',
      meaning_rerank: 'ready',
    })
    await open('/search?q=마이크')
    const section = await screen.findByRole('region', { name: '뜻이 가까운 것' })
    expect(section).toHaveTextContent('관련도 85%')
    expect(section).toHaveTextContent('질문과 함께 읽고 관련도가 높은 것부터')
  })

  it('관련도로도 없으면 「관련 있는 것이 없다」 고 말한다 — 엉뚱한 것을 늘어놓지 않는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 0,
      types: [],
      items: [],
      meaning: [],
      meaning_state: 'ready',
      meaning_rerank: 'ready',
    })
    await open('/search?q=회의실 예약')
    expect(await screen.findByText('맞는 것이 없습니다')).toBeInTheDocument()
    expect(screen.getByText(/뜻으로 찾았지만 관련 있는 것이 없습니다/)).toBeInTheDocument()
  })

  it('리랭커를 못 불렀으면 거리로만 골랐다고 말한다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      meaning: [
        {
          id: 'm1',
          type_slug: 'part',
          type_label: '부품',
          icon: 'Cog',
          label: 'MIC',
          key: null,
          similarity: 0.52,
          relevance: null,
        },
      ],
      meaning_state: 'ready',
      meaning_rerank: 'unavailable',
    })
    await open('/search?q=마이크')
    expect(await screen.findByText(/관련도를 매기지 못해 뜻의 거리로만/)).toBeInTheDocument()
    expect(screen.queryByText(/관련도 \d+%/)).not.toBeInTheDocument()
  })

  it('뜻 찾기가 오래 걸려 끊겼으면 글자 결과만이라고 말한다 — 「뜻으로는 없다」 가 아니다', async () => {
    searchApi.find.mockResolvedValue({ ...RESULT, meaning: [], meaning_state: 'slow' })
    await open('/search?q=ansys')
    expect(
      await screen.findByText(/뜻으로 찾기가 오래 걸려 이번에는 글자로 찾은 것만/),
    ).toBeInTheDocument()
  })

  it('뜻이 덜 나왔을 수 있으면 줄 아래에 그렇다고 말한다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      meaning: [],
      meaning_state: 'ready',
      meaning_narrowed: true,
    })
    await open('/search?q=뒷면 커버')
    expect(await screen.findByText(/일부만 표시되었을 수 있습니다/)).toBeInTheDocument()
  })

  it('글자 · 뜻 모두 0건이어도 덜 나왔을 수 있으면 「없다」 로 끝내지 않는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      total: 0,
      items: [],
      meaning: [],
      meaning_state: 'ready',
      meaning_narrowed: true,
    })
    await open('/search?q=뒷면 커버&type=part')
    expect(await screen.findByText('글자가 포함된 객체가 없습니다')).toBeInTheDocument()
    expect(screen.getByText(/일부만 확인했습니다/)).toHaveTextContent('그 타입 목록')
    expect(screen.queryByText('맞는 것이 없습니다')).not.toBeInTheDocument()
    expect(screen.queryByText(/일부만 표시되었을 수 있습니다/)).not.toBeInTheDocument()
  })

  it('뜻으로 찾기를 쓸 수 없으면 그렇다고 말한다', async () => {
    searchApi.find.mockResolvedValue({ ...RESULT, meaning: [], meaning_state: 'unavailable' })
    await open('/search?q=ansys')
    expect(await screen.findByText(/뜻으로 찾기를 지금 사용할 수 없어/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '뜻이 가까운 것' })).not.toBeInTheDocument()
  })

  it('뜻으로 찾기가 꺼진 설치에서는 머리 설명이 뜻 찾기를 말하지 않는다', async () => {
    searchApi.find.mockResolvedValue({ ...RESULT, meaning: [], meaning_state: 'ready' })
    await open('/search?q=ansys')
    expect(await screen.findByText(/뜻으로 찾기가 켜져 있으면/)).toBeInTheDocument()
    cleanup()

    searchApi.find.mockResolvedValue({ ...RESULT, meaning: [], meaning_state: 'off' })
    await open('/search?q=ansys')
    expect(await screen.findByText('ANSYS Inc.')).toBeInTheDocument()
    expect(screen.getByText(/게시판 글은 제목·본문으로 함께 찾습니다/)).toBeInTheDocument()
    expect(screen.queryByText(/뜻이 가까운 것을 함께/)).not.toBeInTheDocument()
  })

  it('문서의 절에서 걸리면 그 절로 가고, 같은 글은 수로 말한다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      meaning: [
        {
          id: 'm2',
          type_slug: 'paper',
          type_label: '백서',
          icon: '',
          label: 'N12 백서',
          key: null,
          similarity: 0.64,
          section: 'N12 백서 › 3. 결과 › 3.1 모서리 찍힘',
          anchor: '3-1-모서리-찍힘',
          same: 0,
        },
        {
          id: 'm3',
          type_slug: 'svc',
          type_label: '시장 서비스',
          icon: '',
          label: 'SR-1',
          key: null,
          similarity: 0.6,
          same: 2,
        },
      ],
      meaning_state: 'ready',
    })
    await open('/search?q=ansys')
    const paper = await screen.findByRole('link', { name: /N12 백서/ })
    // 절의 경로 맨 앞(문서 제목 = 객체 이름)은 빼고 적는다.
    expect(paper).toHaveTextContent('N12 백서 › 3. 결과 › 3.1 모서리 찍힘')
    expect(paper).toHaveAttribute('href', `/o/paper/m2#${encodeURIComponent('3-1-모서리-찍힘')}`)
    expect(screen.getByRole('link', { name: /SR-1/ })).toHaveTextContent('같은 내용 2건 더')
  })
})

describe('제외하고 찾기', () => {
  beforeEach(() => searchApi.find.mockReset())

  it('타입 곁의 「제외」 는 그 타입을 빼고 다시 찾고, 「제외한 것」 에서 제외 해제한다', async () => {
    searchApi.find.mockImplementation(async (_q: string, options?: { excludeTypes?: string[] }) =>
      options?.excludeTypes?.includes('vendor')
        ? {
            ...RESULT,
            total: 1,
            types: [RESULT.types[1]],
            items: [RESULT.items[1]],
            excluded: [{ slug: 'vendor', label: '공급사', kind: 'type', types: 1 }],
          }
        : RESULT,
    )
    await open('/search?q=ansys')
    await userEvent.click(await screen.findByRole('button', { name: '공급사 제외' }))
    await waitFor(() =>
      expect(searchApi.find).toHaveBeenLastCalledWith(
        'ansys',
        expect.objectContaining({ excludeTypes: ['vendor'] }),
      ),
    )
    // 뺀 타입은 수 · 줄에서 빠지고, 「뺀 것」 줄에 이름으로 선다.
    expect(await screen.findByRole('button', { name: '공급사 제외 해제' })).toBeInTheDocument()
    expect(screen.queryByText('ANSYS Inc.')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '공급사 제외 해제' }))
    // 다 다시 넣으면 전과 같은 요청이다 — 뺀 것을 싣지 않는다.
    await waitFor(() =>
      expect(searchApi.find).toHaveBeenLastCalledWith('ansys', {
        type: null,
        offset: 0,
        meaning: true,
      }),
    )
    expect(await screen.findByText('ANSYS Inc.')).toBeInTheDocument()
  })

  it('사이드바 묶음을 골라 제외하고, 주소에 남은 제외로 다시 찾는다', async () => {
    searchApi.find.mockResolvedValue({
      ...RESULT,
      excluded: [
        { slug: 'tool', label: '툴', kind: 'type', types: 1 },
        { slug: 'mobile', label: '모바일', kind: 'group', types: 3 },
      ],
    })
    await open('/search?q=ansys&exclude_types=tool')
    await waitFor(() =>
      expect(searchApi.find).toHaveBeenCalledWith(
        'ansys',
        expect.objectContaining({ excludeTypes: ['tool'] }),
      ),
    )
    await userEvent.selectOptions(
      await screen.findByRole('combobox', { name: '사이드바 묶음 제외' }),
      'mobile',
    )
    await waitFor(() =>
      expect(searchApi.find).toHaveBeenLastCalledWith(
        'ansys',
        expect.objectContaining({ excludeTypes: ['tool'], excludeGroups: ['mobile'] }),
      ),
    )
    expect(
      await screen.findByRole('button', { name: '모바일 (사이드바 묶음) 제외 해제' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '툴 제외 해제' })).toBeInTheDocument()
    // 이미 뺀 묶음은 고를 거리에서 빠진다.
    expect(screen.queryByRole('combobox', { name: '사이드바 묶음 제외' })).not.toBeInTheDocument()
  })
})
