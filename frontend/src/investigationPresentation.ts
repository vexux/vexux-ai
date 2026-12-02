type EntityRecord = Record<string, unknown>

function firstText(record: EntityRecord, keys: string[]): string | null {
  for (const key of keys) {
    const candidate = record[key]
    if (typeof candidate === 'string' && candidate.trim()) {
      return candidate.trim()
    }
  }
  return null
}

export function customerDisplayName(name: string | null | undefined, customerId: string): string {
  return name?.trim() || `Customer ${customerId}`
}

export function merchantDisplayName(row: EntityRecord): string {
  const merchantId = firstText(row, ['merchant_id'])
  const merchantName = firstText(row, ['merchant_name', 'name'])
  if (!merchantId) return merchantName ?? '—'
  return merchantName ? `${merchantName} (${merchantId})` : merchantId
}

export function relatedEntityDisplayName(
  entityId: string,
  nodes: EntityRecord[],
  customerId: string,
  customerName: string | null | undefined,
): string {
  const node = nodes.find((candidate) => String(candidate.id ?? '') === entityId)
  const properties = node?.properties as EntityRecord | undefined
  const name = entityId === customerId
    ? customerName?.trim() || null
    : properties
      ? firstText(properties, ['full_name', 'name', 'merchant_name'])
      : null
  return name ? `${name} (${entityId})` : entityId
}
