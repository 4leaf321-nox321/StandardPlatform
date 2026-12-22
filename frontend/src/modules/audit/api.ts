/** 변경 이력 API — 읽기만 있다(고칠 수 있으면 감사가 아니다). */

import { api } from '@/shared/api/client'
import type { Page } from '@/shared/api/paging'
import type { AuditActionGroup, AuditEntry } from '@/shared/api/types'

export type { AuditActionGroup, AuditEntry }

/** 거르는 조건 — 빈 글자는 「안 건다」. 주소(`/audit?…`)의 이름과 같다. */
export interface AuditFilter {
  /** 일 하나 — `core.pull`. `group` 과 함께 쓰지 않는다. */
  action: string
  /** 일 묶음 하나 — `ontology`(정의) · `account` … */
  group: string
  /** 누가 — 이름의 일부. */
  actor: string
  /** `YYYY-MM-DD`. 끝 날짜도 그날 끝까지 든다. */
  since: string
  until: string
}

export const auditApi = {
  entries: (filter: AuditFilter, page: { limit: number; offset: number }) => {
    const params = new URLSearchParams({
      limit: String(page.limit),
      offset: String(page.offset),
    })
    for (const [name, value] of Object.entries(filter)) if (value) params.set(name, value)
    return api.get<Page<AuditEntry>>(`/audit/entries?${params}`)
  },
  /** 볼 수 있는 기록에 **있는** 일만 — 0건인 것을 늘어놓지 않는다. */
  actions: () => api.get<AuditActionGroup[]>('/audit/actions'),
}
