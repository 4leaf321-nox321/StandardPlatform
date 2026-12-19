/**
 * AI 활용 현황 — **AI 가 넣은 것이 얼마나 쓰이고 얼마나 고쳐지나**(ADR 0115).
 *
 * 수만 보인다: 달마다 통로(화면 · 정제 키트 · MCP · 토큰 · 데이터 소스 · 작업)별로 만든 객체 · 관계 수, 화면
 * 밖에서 만든 객체를 사람이 30일 안에 수정한 비율(최솟값)과 그 확신도 구간별 비율, 최근 30일 계획의 끝, 검토함
 * 결정의 출처마다 추천을 따른 몫. 이름 · 값은 없다.
 *
 * 설치 전체를 세므로 시스템 관리자에게만 자리를 띄운다 — 서버도 시스템 관리자만 받고, 그래도 403
 * 이면 내용을 안 띄운다(오류로 읽히지 않게).
 *
 * **접힌 채로 시작하고 펼칠 때 부른다** — 감사 기록 반년치를 세는 무거운 요청이라, 데이터 품질을
 * 열 때마다 부르면 그때마다 서버가 그것을 셌다(2026-12-19 점검 L4). 서버는 센 수를 한 시간
 * 기억하므로 언제 센 수인지 함께 적는다.
 */

import { useState } from 'react'
import { Bot } from 'lucide-react'

import { qualityApi } from '@/modules/objects/api'
import type { AiUsage as AiUsageReport, AiUsageCorrected } from '@/modules/objects/api'
import { ApiError } from '@/shared/api/client'
import { useOptionalAuth } from '@/shared/auth/AuthContext'
import { isSystemAdmin } from '@/shared/auth/roles'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

function percent(part: number, whole: number): string {
  return whole ? `${Math.round((part / whole) * 100)}%` : '—'
}

function Corrections({ title, rows }: { title: string; rows: AiUsageCorrected[] }) {
  if (!rows.length) return null
  return (
    <table className="w-full text-sm">
      <thead className="text-muted-foreground text-left">
        <tr>
          <th className="py-1 font-normal">{title}</th>
          <th className="py-1 text-right font-normal">만든 수</th>
          <th className="py-1 text-right font-normal">사람이 수정</th>
          <th className="py-1 text-right font-normal">비율</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((one) => (
          <tr key={one.key} className="border-t">
            <td className="py-1">{one.label}</td>
            <td className="py-1 text-right">{one.made.toLocaleString()}</td>
            <td className="py-1 text-right">{one.corrected.toLocaleString()}</td>
            <td className="py-1 text-right">{percent(one.corrected, one.made)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/**
 * 읽기 상한에 걸려 세지 못한 구역 — 빈 목록을 「없습니다」 로 읽히지 않게. 서버는 시간 상한(504)
 * 에도 임시 파일 상한(507)에도 끊으므로 어느 상한인지는 말하지 않는다 — 「제한 시간」 이라고 하면
 * 임시 파일 상한에 끊긴 설치의 관리자가 시간 상한을 늘렸다(2026-12-19 재점검). 까닭은 아래 안내
 * (`notes`)가 말한다.
 */
function Uncounted() {
  return (
    <p className="text-muted-foreground text-sm">
      감사 기록이 많아 읽기 상한 안에 세지 못했습니다 — 없는 것이 아닙니다. 서버가 한 시간 뒤에 다시
      셉니다(어느 상한인지는 아래 안내에 있습니다).
    </p>
  )
}

function Made({ report }: { report: AiUsageReport }) {
  const channels = Array.from(new Map(report.made.map((one) => [one.channel, one.label])))
  if (report.uncounted.includes('made')) return <Uncounted />
  if (!channels.length) {
    return (
      <p className="text-muted-foreground text-sm">최근 6개월에 만든 객체 · 관계가 없습니다.</p>
    )
  }
  const cell = (channel: string, month: string) =>
    report.made.find((one) => one.channel === channel && one.month === month)
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-muted-foreground text-left">
          <tr>
            <th className="py-1 font-normal">통로</th>
            {report.months.map((month) => (
              <th key={month} className="py-1 text-right font-normal">
                {month}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {channels.map(([channel, label]) => (
            <tr key={channel} className="border-t">
              <td className="py-1">{label}</td>
              {report.months.map((month) => {
                const one = cell(channel, month)
                return (
                  <td key={month} className="py-1 text-right" title="객체 · 관계">
                    {one
                      ? `${one.objects.toLocaleString()} · ${one.relations.toLocaleString()}`
                      : ''}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function AiUsage() {
  const auth = useOptionalAuth()
  const [open, setOpen] = useState(false)
  if (!isSystemAdmin(auth?.user)) return null

  return (
    <section id="ai_usage" className="scroll-mt-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-base font-medium">
          <Bot className="text-muted-foreground size-4" />
          AI 활용 현황
        </h2>
        <Button
          size="sm"
          variant="outline"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? '접기' : '펼치기'}
        </Button>
      </div>
      <p className="text-muted-foreground text-sm">
        AI(정제 키트 · MCP)가 추가한 객체 · 관계가 얼마나 되고 사람이 얼마나 수정하는지 — 개수만
        표시합니다. 입력이 적은 설치에서는 개수가 작아 의미가 없습니다. 감사 기록을 세는 집계라 펼칠
        때 불러옵니다.
      </p>
      {open && <Report />}
    </section>
  )
}

function Report() {
  const usage = useResource(() => qualityApi.aiUsage(), [])
  if (usage.error instanceof ApiError && usage.error.status === 403) return null
  const report = usage.data

  return (
    <>
      {usage.error && <ErrorNotice error={usage.error} />}
      {!report && !usage.error && <p className="text-muted-foreground text-sm">불러오는 중…</p>}
      {report && (
        <div className="space-y-4 rounded-md border p-3">
          <div className="space-y-1">
            <h3 className="text-sm font-medium">
              달마다 만든 객체 · 관계{' '}
              <span className="text-muted-foreground font-normal">
                ({shownDateTime(report.counted_at)}에 센 수)
              </span>
            </h3>
            <Made report={report} />
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-medium">
              화면 밖에서 만든 객체 중 사람이 수정한 비율{' '}
              <span className="text-muted-foreground font-normal">(만든 때 {report.window})</span>
            </h3>
            {report.uncounted.includes('corrected') ? (
              <Uncounted />
            ) : report.corrected.length ? (
              <Corrections title="통로" rows={report.corrected} />
            ) : (
              <p className="text-muted-foreground text-sm">
                그 기간에 화면 밖에서 만든 객체가 없습니다.
              </p>
            )}
            <Corrections title="확신도" rows={report.calibration} />
          </div>
          {report.plans.length > 0 && (
            <div className="space-y-1">
              <h3 className="text-sm font-medium">최근 30일 계획</h3>
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left">
                  <tr>
                    <th className="py-1 font-normal">통로</th>
                    <th className="py-1 text-right font-normal">계획</th>
                    <th className="py-1 text-right font-normal">적용</th>
                    <th className="py-1 text-right font-normal">취소</th>
                    <th className="py-1 text-right font-normal">실패</th>
                    <th className="py-1 text-right font-normal">진행 중</th>
                    <th className="py-1 text-right font-normal">적용 대기</th>
                    <th
                      className="py-1 text-right font-normal"
                      title="파일 보관 기간이 지나 적용할 수 없음"
                    >
                      만료
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {report.plans.map((one) => (
                    <tr key={one.channel} className="border-t">
                      <td className="py-1">{one.label}</td>
                      <td className="py-1 text-right">{one.planned}</td>
                      <td className="py-1 text-right">{one.applied}</td>
                      <td className="py-1 text-right">{one.cancelled}</td>
                      <td className="py-1 text-right">{one.failed}</td>
                      <td className="py-1 text-right">{one.working}</td>
                      <td className="py-1 text-right">{one.waiting}</td>
                      <td className="py-1 text-right">{one.abandoned}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {report.review.length > 0 && (
            <div className="space-y-1">
              <h3 className="text-sm font-medium">검토함 — 출처별로 추천대로 결정한 비율</h3>
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left">
                  <tr>
                    <th className="py-1 font-normal">출처</th>
                    <th className="py-1 text-right font-normal">결정</th>
                    <th className="py-1 text-right font-normal">추천 있음</th>
                    <th className="py-1 text-right font-normal">추천대로</th>
                  </tr>
                </thead>
                <tbody>
                  {report.review.map((one) => (
                    <tr key={`${one.kind}:${one.origin}`} className="border-t">
                      <td className="py-1">{one.label}</td>
                      <td className="py-1 text-right">{one.decided}</td>
                      <td className="py-1 text-right">{one.recommended}</td>
                      <td className="py-1 text-right">
                        {one.followed} ({percent(one.followed, one.recommended)})
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {report.notes.length > 0 && (
            <ul className="text-muted-foreground list-disc space-y-0.5 pl-5 text-xs">
              {report.notes.map((one) => (
                <li key={one}>{one}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </>
  )
}
