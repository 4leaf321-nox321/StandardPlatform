/**
 * 데이터 이관 — **DB 도 설정도 아닌, 데이터만 그대로 옮긴다**(ADR 0104).
 *
 * 한 인스턴스에서 만든 데이터를 다른 인스턴스(예: 연습 PC → 운영 서버)로 옮기는 자리다. 덤프 ·
 * 복구는 계정 · 토큰 · 설정까지 통째로 가고, 묶음 내보내기는 첨부 · 문서 본문이 안 가며 번호가
 * 새로 생겨 문서 속 링크가 끊긴다 — 그래서 따로 둔다. 시스템 관리자만(서버가 판정한다).
 */

import { MigrationExport } from '@/modules/migration/MigrationExport'
import { MigrationImport } from '@/modules/migration/MigrationImport'
import { PageHeader } from '@/shared/components/PageHeader'

export default function MigrationPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title="데이터 이관"
        description={
          <>
            이 인스턴스의 데이터를 이관 꾸러미(zip) 하나로 내보내고, 다른 인스턴스에서 미리 본 뒤
            적용합니다. 계정 · 토큰 · 설정 · 확장 모듈의 활성 상태 · 작업 기록 · 알림 · 검토함 ·
            변경 이력은 담지 않습니다 — DB 를 통째로 옮기려면 백업 · 복구(<code>restore.sh</code>)를
            사용합니다.
          </>
        }
      />
      <MigrationExport />
      <MigrationImport />
    </div>
  )
}
