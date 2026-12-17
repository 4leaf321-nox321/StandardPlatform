/**
 * 객체 생성.
 *
 * **`window.prompt` 를 쓰지 않는다** — 서버가 거절했을 때 그 말을 보여 줄 자리가
 * 없어서다. 여기서는 오류가 폼 안에 그대로 선다.
 *
 * ## 파일 칸 — 만든 뒤에 올린다(2026-10-08)
 *
 * 첨부는 객체 id 에 매달린다. 그래서 파일 칸에서 고른 파일은 들고 있다가, 저장할 때 **객체를
 * 만든 뒤** 상세 화면과 같은 업로드 API 로 한 장씩 올린다(임시 표를 따로 두지 않는다 — 업로드
 * 길이 둘이 되면 검사도 둘이 된다). 객체는 만들어졌는데 파일이 실패하면 **창을 닫지 않고
 * 그 사실을 적는다** — 객체는 남고, 상세에서 다시 올리라고 안내한다. 거절되거나 끊긴 업로드의
 * 파일은 아무도 안 가리키고, 고아 정리(`files/gc.py`)가 하루 뒤에 지운다.
 */

import { useState } from 'react'

import { attachmentApi } from '@/modules/files/api'
import { tooLargeMessage, useAttachmentLimit } from '@/modules/files/limit'
import type { ObjectType, PropertyDef } from '@/modules/ontology/api'
import { objectApi } from '@/modules/objects/api'
import type { FlowWarning } from '@/modules/flows/api'
import { FlowWarningsNotice } from '@/modules/flows/ObjectFlows'
import type { RuleWarning, SavedObject } from '@/modules/objects/api'
import { PropertyFields } from '@/modules/objects/PropertyFields'
import type { PickedFiles, PropertyValues } from '@/modules/objects/PropertyFields'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { OwnerWorkspacePicker } from '@/modules/workspaces/OwnerWorkspacePicker'
import { RuleWarningsNotice } from '@/modules/rules/RuleWarningsNotice'
import { useAuth } from '@/shared/auth/AuthContext'
import { defaultOwnerWorkspace, isSystemAdmin } from '@/shared/auth/roles'

interface Props {
  type: ObjectType
  defs: PropertyDef[]
  onClose: () => void
  /** 만든 객체 — 장표가 그 객체를 영역에 잇는다(ADR 0037). 목록은 다시 읽기만 한다. */
  onCreated: (created: { id: string; label: string }) => void
  /** 만든 객체의 상세로 — 파일 업로드가 실패했거나 데이터 규칙에 맞지 않을 때 「상세 열기」 가 쓴다. */
  onOpen?: (id: string) => void
  /** 미리 채운 값 — 장표의 「새 기록」 이 주제 · 따라갈 기록을, 「기록으로 저장」 가 글을 넣는다. */
  initial?: { label?: string; values?: PropertyValues }
  /** 대화상자 제목 — 비우면 「<타입> 생성」. */
  title?: string
}

/**
 * 객체는 만들었는데 알릴 것이 있는 상태 — 파일 일부가 실패했거나, 데이터 규칙에 맞지 않거나(저장 때
 * 경고, ADR 0120), 상태 흐름 밖이다(ADR 0121). 창을 닫지 않고 알린다 — 닫으면 목록으로 돌아가 상세의
 * 위반 띠를 못 본다.
 */
interface PartialFailure {
  id: string
  label: string
  failed: string[]
  warnings: RuleWarning[]
  note: string
  /** 흐름 밖 변경(ADR 0121) — 처음 값이 아닌 값으로 만들었다(경고만). */
  flows: FlowWarning[]
}

export function ObjectCreateDialog({
  type,
  defs,
  onClose,
  onCreated,
  onOpen,
  initial,
  title,
}: Props) {
  const { user } = useAuth()
  const limit = useAttachmentLimit()
  const [key, setKey] = useState('')
  const [label, setLabel] = useState(initial?.label ?? '')
  const [description, setDescription] = useState('')
  const [values, setValues] = useState<PropertyValues>(initial?.values ?? {})
  /** 파일 칸에서 고른 파일 — 객체를 만든 뒤 올린다. */
  const [files, setFiles] = useState<PickedFiles>({})
  const [error, setError] = useState<Error | null>(null)
  const [saving, setSaving] = useState(false)
  const [progress, setProgress] = useState<string | null>(null)
  const [partial, setPartial] = useState<PartialFailure | null>(null)

  /**
   * 어느 부서 것으로 만들 것인가 — **내가 관리자인 부서 중에서 고른다**(기록은 소속 부서 중에서,
   * ADR 0036).
   *
   * 전역은 여러 부서가 함께 쓰므로 시스템 관리자만 만들고, 기본값으로 두면 아무나 전역을
   * 만들려다 403 을 본다. 대표 소속을 고정으로 보내던 때는 B 의 관리자인데 대표 소속 A 에서는
   * 멤버인 사람이 늘 403 을 봤다(2026-10-08) — 기본은 대표 소속이 관리 부서일 때만 그것이다.
   */
  const record = type.usage === 'log'
  const [owner, setOwner] = useState<string | null>(() =>
    defaultOwnerWorkspace(user, null, type.usage),
  )
  /** 부서 없이(전역) 보낼 수 있나 — 서버가 시스템 관리자에게만 받아 준다. */
  const canGlobal = isSystemAdmin(user)

  const pending = Object.entries(files).flatMap(([field, list]) =>
    list.map((file) => ({ field, file })),
  )

  async function submit() {
    setError(null)
    // **만들기 전에** 크기를 본다 — 만든 뒤에 거절되면 객체만 남는다(서버도 같은 상한으로 막는다).
    const tooBig = tooLargeMessage(
      pending.map((one) => one.file),
      limit,
    )
    if (tooBig) {
      setError(new Error(tooBig))
      return
    }
    setSaving(true)
    let created: SavedObject
    try {
      created = await objectApi.create(type.slug, {
        key: type.key_policy === 'none' ? null : key || null,
        label,
        description,
        properties: values,
        workspace_slug: owner,
      })
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      setSaving(false)
      return
    }
    // 객체는 만들어졌다 — 이제 파일. 한 장씩 차례로, 실패한 것은 이름과 까닭을 남기고 계속한다.
    const failed: string[] = []
    for (const [index, one] of pending.entries()) {
      setProgress(`파일 ${pending.length}개 중 ${index + 1}번째 업로드 중…`)
      try {
        await attachmentApi.upload({
          ownerTable: 'objects',
          ownerId: created.id,
          ownerField: one.field,
          workspaceSlug: owner,
          file: one.file,
        })
      } catch (caught) {
        failed.push(
          `${one.file.name}: ${caught instanceof Error ? caught.message : '알 수 없는 오류'}`,
        )
      }
    }
    setProgress(null)
    setSaving(false)
    const warnings = created.rule_warnings ?? []
    const flows = created.flow_warnings ?? []
    if (failed.length === 0 && warnings.length === 0 && flows.length === 0) {
      onCreated({ id: created.id, label: created.label })
      return
    }
    setPartial({
      id: created.id,
      label: created.label,
      failed,
      warnings,
      note: created.rule_warnings_note ?? '',
      flows,
    })
  }

  if (partial) {
    // 객체는 있다 — 닫으면 목록을 다시 읽는다(onCreated). 다시 「생성」 을 누를 자리는 없다
    // (누르면 같은 것이 둘이 된다).
    return (
      <Dialog open onOpenChange={(open) => !open && onCreated(partial)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{title ?? `${type.label} 생성`}</DialogTitle>
          </DialogHeader>
          {partial.failed.length > 0 && (
            <Alert variant="destructive">
              <AlertTitle>
                「{partial.label}」 은(는) 만들었지만 파일 {partial.failed.length}개를 업로드하지
                못했습니다
              </AlertTitle>
              <AlertDescription>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  {partial.failed.map((one) => (
                    <li key={one}>{one}</li>
                  ))}
                </ul>
                <p className="mt-2">
                  객체는 그대로 있습니다 — 상세 화면의 그 칸에서 다시 업로드하세요.
                </p>
              </AlertDescription>
            </Alert>
          )}
          {(partial.warnings.length > 0 || partial.flows.length > 0) && (
            <p className="text-sm">「{partial.label}」 을(를) 만들었습니다.</p>
          )}
          {partial.warnings.length > 0 && (
            <RuleWarningsNotice warnings={partial.warnings} note={partial.note} />
          )}
          <FlowWarningsNotice warnings={partial.flows} />
          <DialogFooter>
            <Button variant="outline" onClick={() => onCreated(partial)}>
              닫기
            </Button>
            {onOpen && (
              <Button
                onClick={() => {
                  onCreated(partial)
                  onOpen(partial.id)
                }}
              >
                상세 열기
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    )
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{title ?? `${type.label} 생성`}</DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          {error && <ErrorNotice error={error} />}

          {type.key_policy !== 'none' && (
            <div className="space-y-1.5">
              <Label htmlFor="object-key">
                식별자
                {type.key_policy === 'required' && <span className="text-destructive ml-1">*</span>}
              </Label>
              <Input
                id="object-key"
                value={key}
                onChange={(event) => setKey(event.target.value)}
                placeholder={type.key_scope === 'global' ? '전사에서 하나' : '이 부서에서 하나'}
              />
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="object-label">
              이름<span className="text-destructive ml-1">*</span>
            </Label>
            <Input
              id="object-label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="object-description">설명</Label>
            <Textarea
              id="object-description"
              value={description}
              rows={2}
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>

          <PropertyFields
            defs={defs}
            values={values}
            onChange={setValues}
            disabled={saving}
            view={type.form_view}
            files={{
              picked: files,
              onChange: (field, list) => setFiles((before) => ({ ...before, [field]: list })),
            }}
          />

          <div className="space-y-1.5">
            <Label htmlFor="object-owner">소유 부서</Label>
            <OwnerWorkspacePicker
              id="object-owner"
              className="w-full"
              value={owner}
              onChange={setOwner}
              usage={type.usage}
            />
            <p className="text-muted-foreground text-xs">
              {owner
                ? record
                  ? '만든 사람과 이 부서의 관리자가 수정합니다. 소속 부서만 선택할 수 있습니다.'
                  : '이 부서의 관리자가 수정합니다. 관리하는 부서만 선택할 수 있습니다.'
                : canGlobal
                  ? '부서를 선택하지 않으면 전역으로 만듭니다 — 시스템 관리자만 됩니다.'
                  : record
                    ? '소속 부서가 없으면 만들 수 없습니다 — 시스템 관리자에게 요청하세요.'
                    : '관리하는 부서가 없으면 만들 수 없습니다 — 부서 관리자에게 요청하세요.'}
            </p>
          </div>
        </div>

        <DialogFooter>
          {progress && (
            <span className="text-muted-foreground mr-auto self-center text-xs" role="status">
              {progress}
            </span>
          )}
          <Button variant="outline" onClick={onClose} disabled={saving}>
            취소
          </Button>
          <Button onClick={submit} disabled={saving || !label.trim() || (!owner && !canGlobal)}>
            생성
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
