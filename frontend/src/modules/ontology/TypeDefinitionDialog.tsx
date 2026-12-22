/**
 * 타입의 속성과 **그 값이 지킬 약속** — 속성 · 데이터 규칙 · 상태 흐름 · 행동(ADR 0125).
 *
 * 넷을 한 줄로 쌓아 두던 때는 「속성 7」 을 누르고 속성 목록 끝까지 내려야 나머지 셋이 나왔다. 단추에도
 * 창의 설명에도 그 말이 없어, 있는 줄 모르는 사람은 없는 기능으로 알았다. 그래서 탭으로 나누고 수를
 * 함께 적으며, 타입 목록의 단추가 그 탭으로 곧바로 연다.
 *
 * **탭을 옮겨도 걷지 않는다**(`forceMount`) — 걷으면 옮길 때마다 그 타입의 목록을 다시 부른다.
 */

import { TypeActions } from '@/modules/actions/TypeActions'
import { TypeFlows } from '@/modules/flows/TypeFlows'
import { PropertyEditor } from '@/modules/ontology/PropertyEditor'
import type { OntologySchema } from '@/modules/ontology/api'
import { TypeRules } from '@/modules/rules/TypeRules'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/shared/components/ui/tabs'

export type DefinitionTab = 'properties' | 'rules' | 'flows' | 'actions'

type SchemaType = OntologySchema['types'][number]

/** 탭의 이름과 수 — 수는 목록(타입 화면)과 같은 것을 센다: 규칙 · 행동은 활성인 것만. */
function tabsOf(type: SchemaType): { value: DefinitionTab; label: string; count: number }[] {
  return [
    { value: 'properties', label: '속성', count: type.properties.length },
    { value: 'rules', label: '데이터 규칙', count: type.rules?.length ?? 0 },
    { value: 'flows', label: '상태 흐름', count: type.flows?.length ?? 0 },
    { value: 'actions', label: '행동', count: type.actions?.length ?? 0 },
  ]
}

export function TypeDefinitionDialog({
  type,
  schema,
  tab,
  onTab,
  onClose,
  onChanged,
}: {
  type: SchemaType
  schema: OntologySchema
  tab: DefinitionTab
  onTab: (tab: DefinitionTab) => void
  onClose: () => void
  onChanged: () => void
}) {
  const readOnly = Boolean(type.managed_by)
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>{type.label} 의 속성 · 규칙 · 흐름 · 행동</DialogTitle>
          <DialogDescription>
            {readOnly
              ? `${type.managed_by} 가 관리하는 타입이라 여기서는 볼 수만 있습니다.`
              : '이 타입이 담는 값의 모양(속성)과, 그 값이 지킬 약속(데이터 규칙 · 상태 흐름 · 행동)을 정합니다.'}
          </DialogDescription>
        </DialogHeader>
        {/* 오류는 이 창 안에 선다 — 화면 맨 위로 올리면 창을 보고 있던 사람 눈에 안
            들어온다. */}
        <Tabs value={tab} onValueChange={(value) => onTab(value as DefinitionTab)}>
          <TabsList>
            {tabsOf(type).map((one) => (
              <TabsTrigger key={one.value} value={one.value}>
                {one.label}
                <span className="text-muted-foreground text-xs tabular-nums">{one.count}</span>
              </TabsTrigger>
            ))}
          </TabsList>
          <TabsContent value="properties" forceMount hidden={tab !== 'properties'} className="pt-2">
            <PropertyEditor
              key={type.slug}
              owner={{ kind: 'type', row: type }}
              properties={type.properties}
              types={schema.types}
              interfaces={schema.interfaces ?? []}
              onChanged={onChanged}
              readOnly={readOnly}
            />
          </TabsContent>
          <TabsContent value="rules" forceMount hidden={tab !== 'rules'} className="pt-2">
            <TypeRules key={type.slug} typeSlug={type.slug} />
          </TabsContent>
          <TabsContent value="flows" forceMount hidden={tab !== 'flows'} className="pt-2">
            <TypeFlows
              key={type.slug}
              typeSlug={type.slug}
              typeLabel={type.label}
              properties={type.properties}
              readOnly={readOnly}
              onChanged={onChanged}
            />
          </TabsContent>
          <TabsContent value="actions" forceMount hidden={tab !== 'actions'} className="pt-2">
            <TypeActions
              key={type.slug}
              typeSlug={type.slug}
              typeLabel={type.label}
              properties={type.properties}
              relationTypes={schema.relation_types}
              types={schema.types}
              readOnly={readOnly}
              onChanged={onChanged}
            />
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}
