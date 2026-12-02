import assert from 'node:assert/strict'
import test from 'node:test'
import {
  customerDisplayName,
  merchantDisplayName,
  relatedEntityDisplayName,
} from '../src/investigationPresentation.ts'

test('customer identity uses the supplied name', () => {
  assert.equal(customerDisplayName('Alice Smith', 'C1001'), 'Alice Smith')
})

test('customer identity falls back to the existing customer identifier', () => {
  assert.equal(customerDisplayName(null, 'C1001'), 'Customer C1001')
})

test('merchant evidence shows its resolved name and identifier', () => {
  assert.equal(
    merchantDisplayName({ merchant_id: 'M7001', merchant_name: 'Northwind Electronics' }),
    'Northwind Electronics (M7001)',
  )
})

test('merchant evidence falls back to its identifier when name is missing', () => {
  assert.equal(merchantDisplayName({ merchant_id: 'M7001' }), 'M7001')
})

test('related graph entities show names only when the response provides them', () => {
  const nodes = [
    { id: 'C1001', properties: { full_name: 'Alice Smith' } },
    { id: 'M7001', properties: { merchant_name: 'Northwind Electronics' } },
  ]
  assert.equal(
    relatedEntityDisplayName('C1001', nodes, 'C1001', 'Alice Smith'),
    'Alice Smith (C1001)',
  )
  assert.equal(
    relatedEntityDisplayName('M7001', nodes, 'C1001', 'Alice Smith'),
    'Northwind Electronics (M7001)',
  )
  assert.equal(
    relatedEntityDisplayName('D5001', nodes, 'C1001', 'Alice Smith'),
    'D5001',
  )
})
