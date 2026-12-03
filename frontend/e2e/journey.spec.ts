import { expect, test, type Page } from '@playwright/test'

async function pick(page: Page, mission: string) {
  await page.locator('header select').first().selectOption(mission)
  await page.getByLabel('Display pacing').selectOption('0')
}

test('full judge journey: negotiate, inspect, disrupt, replay', async ({ page }) => {
  const errors: string[] = []
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e) => errors.push(e.message))

  await page.goto('/')
  await expect(page.getByText('IMPOSSIBLE', { exact: true })).toBeVisible()
  await pick(page, 'last-truck')
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()

  // 1. launch the agents and watch real conflicts appear, then a verified agreement
  await page.getByTestId('unleash').click()
  await expect(page.getByTestId('transcript')).toContainText('Reefer-01 is claimed twice', { timeout: 30_000 })
  await expect(page.getByTestId('transcript')).toContainText('passed constraint validation', { timeout: 30_000 })
  await expect(page.getByTestId('decision-headline')).toContainText('Verified agreement: plan covers 3 of 3 orders')
  await expect(page.getByTestId('decision-headline')).not.toContainText('delivered')
  await expect(page.getByTestId('lifecycle').locator('[data-stage="accepted"]')).toHaveAttribute('data-reached', 'yes')
  await expect(page.getByTestId('lifecycle').locator('[data-stage="fulfilled"]')).toHaveAttribute('data-reached', 'no')
  // the technical transcript still has every raw event
  await page.getByTestId('view-technical').click()
  await expect(page.getByTestId('transcript')).toContainText('Verified agreement committed')
  await page.getByTestId('view-story').click()
  await expect(page.getByTestId('graph-counts')).toContainText('nodes')
  await expect(page.getByTestId('agent-status-LEDGER')).toHaveText('agreed')

  // 2. graph evidence: execute a real Cypher query against Relate
  await page.getByTestId('tab-evidence').click()
  await page.getByRole('button', { name: /Conflict evidence/ }).click()
  await page.getByTestId('run-query').click()
  await expect(page.getByTestId('evidence')).toContainText('TRUCK_DOUBLE_BOOKED')

  // 3. chaos: remove the last truck -> graph impact -> different, validated agreement
  await page.getByTestId('tab-chaos').click()
  await page.getByTestId('preset-lose-reefer-01').click()
  await expect(page.getByTestId('chaos')).toContainText('Graph traversal from T1', { timeout: 30_000 })
  await expect(page.locator('header select[aria-label="Run"], header select').last()).toBeVisible()
  await expect(page.getByTestId('transcript')).toContainText('disruption', { timeout: 30_000 })
  await expect(page.getByTestId('transcript')).toContainText(/finished/, { timeout: 30_000 })

  // 4. replay follows persisted event order
  await expect(page.getByTestId('replay')).toBeEnabled({ timeout: 30_000 })
  await page.getByTestId('replay').click()
  await expect(page.getByTestId('replay-bar')).toBeVisible()
  await expect(page.getByTestId('graph-counts')).toContainText('as of event #', { timeout: 10_000 })

  expect(errors.filter((e) => !e.includes('EventSource'))).toEqual([])
})

test('expert mission: proven infeasible, then one authorized change makes it feasible', async ({ page }) => {
  await page.goto('/')
  await pick(page, 'impossible-deadline')
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()
  await page.getByTestId('unleash').click()
  await expect(page.getByTestId('decision-headline')).toContainText('Proven infeasible', { timeout: 40_000 })
  await expect(page.getByTestId('decision')).toContainText('Budget ceiling')
  await page.getByRole('button', { name: 'Apply & renegotiate' }).first().click()
  await expect(page.getByTestId('decision-headline')).toContainText('Verified agreement', { timeout: 40_000 })
})

test('why relate: live head-to-head comparison with the graph-free baseline', async ({ page }) => {
  await page.goto('/')
  await pick(page, 'vanishing-inventory')
  await page.getByTestId('tab-why').click()
  await page.getByTestId('run-compare').click()
  await expect(page.getByTestId('why-relate')).toContainText('NO_VALID_AGREEMENT', { timeout: 40_000 })
  await expect(page.getByTestId('why-relate')).toContainText('FEASIBLE')
})

test('execute the verified plan: ACCEPTED -> FULFILLED, then reset reopens the shift', async ({ page, request }) => {
  await page.goto('/')
  await pick(page, 'vanishing-inventory')
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()
  await page.getByTestId('unleash').click()
  await expect(page.getByTestId('decision-headline')).toContainText('Verified agreement', { timeout: 30_000 })
  await expect(page.getByTestId('integrity')).toContainText('At most one accepted agreement')
  await expect(page.getByTestId('before-after')).toContainText('Proposed (round 0)')
  // blast radius highlight is driven by persisted DEPENDENCY_ANALYSIS evidence
  await page.getByTestId('show-radius').first().click()
  await expect(page.getByTestId('clear-highlight')).toBeVisible()
  await page.getByTestId('fulfill').click()
  await expect(page.getByTestId('fulfilled-badge')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('agent-status-ATLAS')).toHaveText('executed')
  await expect(page.getByTestId('unleash')).toBeDisabled()
  const integ = await (await request.get('http://127.0.0.1:8788/api/v1/scenarios/vanishing-inventory/integrity')).json()
  expect(integ.ok).toBe(true)
  expect(integ.commitment_status_counts.some((c: any) => c.s === 'FULFILLED')).toBe(true)
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()
  await expect(page.getByTestId('unleash')).toBeEnabled({ timeout: 10_000 })
})

test('every disruption kind replans from the mutated graph state', async ({ request }) => {
  const api = 'http://127.0.0.1:8788/api/v1'
  const sid = 'last-truck'
  const waitDone = async () => {
    for (let i = 0; i < 300; i++) {
      const runs = await (await request.get(`${api}/scenarios/${sid}/runs`)).json()
      const last = runs[runs.length - 1]
      if (last && last.status !== 'RUNNING' && last.duration_ms !== undefined) return last
      await new Promise((r) => setTimeout(r, 100))
    }
    throw new Error('run did not finish')
  }
  await request.post(`${api}/scenarios/${sid}/reset`)
  await request.post(`${api}/scenarios/${sid}/runs`, { data: { pace: 0 } })
  expect((await waitDone()).outcome).toBe('FEASIBLE')
  const cases = [
    { kind: 'reduce_budget', amount: 100 }, { kind: 'advance_deadline', target: 'O1', amount: 20 },
    { kind: 'delay_supplier', target: 'S-POLAR', amount: 30 }, { kind: 'reduce_inventory', target: 'L-FRZ-1', amount: 5 },
    { kind: 'remove_truck', target: 'T1' }, { kind: 'restore_truck', target: 'T1' },
  ]
  for (const c of cases) {
    const before = (await (await request.get(`${api}/scenarios/${sid}/runs`)).json()).length
    const res = await request.post(`${api}/scenarios/${sid}/chaos`, { data: { ...c, pace: 0 } })
    expect(res.status(), c.kind).toBe(200)
    const body = await res.json()
    expect(body.replan_run, c.kind).toBeTruthy()
    const last = await waitDone()
    expect(last.trigger).toContain('disruption')
    expect((await (await request.get(`${api}/scenarios/${sid}/runs`)).json()).length).toBe(before + 1)
    expect(['FEASIBLE', 'INFEASIBLE']).toContain(last.outcome)
    const integ = await (await request.get(`${api}/scenarios/${sid}/integrity`)).json()
    expect(integ.checks.find((x: any) => x.name.startsWith('At most one')).ok).toBe(true)
  }
})

test('chaos replay: starts at the disruption, shows the agreement it hit, flags at-risk commitments, and old vs new', async ({ page }) => {
  await page.goto('/')
  await pick(page, 'vanishing-inventory')
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()
  await page.getByTestId('unleash').click()
  await expect(page.getByTestId('decision-headline')).toContainText('Verified agreement', { timeout: 30_000 })
  await page.getByTestId('tab-chaos').click()
  await page.getByTestId('preset-coldroom-failure').click()
  await expect(page.getByTestId('chaos')).toContainText('agents who must revisit promises', { timeout: 30_000 })
  await expect(page.getByTestId('chaos')).toContainText('qty 70 → 25')
  // the replan finishes and the decision compares the old and new agreements
  await expect(page.getByTestId('after-chaos')).toBeVisible({ timeout: 40_000 })
  await expect(page.getByTestId('decision')).toContainText('Agents that had to change their promises')
  await expect(page.getByTestId('decision')).toContainText('VAULT')
  // replay begins with the disruption, drawn on the previous agreement as it stood then
  await page.getByTestId('replay').click()
  await page.getByRole('button', { name: 'Pause replay' }).click()
  await page.getByRole('button', { name: 'Previous key moment' }).click()
  await page.getByRole('button', { name: 'Previous key moment' }).click()
  await expect(page.getByTestId('replay-caption')).toContainText('Disruption: North DC cold-room failure')
  await expect(page.getByTestId('graph-context')).toContainText('the agreement the disruption hit')
  await expect(page.getByTestId('at-risk')).toHaveCount(0)
  await page.getByRole('button', { name: 'Next event' }).click()
  await expect(page.getByTestId('replay-caption')).toContainText('flagged at risk')
  await expect(page.getByTestId('at-risk')).toContainText('at risk', { timeout: 10_000 })
  // no decision is shown before the replay reaches it (no future state)
  await expect(page.getByTestId('decision-headline')).toHaveCount(0)
  await page.getByTestId('lens-disruption').click()
  await expect(page.getByTestId('graph-counts')).toContainText('showing')
  await page.getByRole('button', { name: 'Exit replay' }).click()
})

test('judge tour uses live data and scenario switching never mixes scenarios', async ({ page }) => {
  const wrong: string[] = []
  let current = 'last-truck'
  page.on('request', (r) => {
    const m = r.url().match(/scenarios\/([a-z-]+)\/runs\/(run-\d+)\/decision/)
    if (m && m[1] !== current) wrong.push(r.url())
  })
  page.on('response', (r) => { if (r.url().includes('/api/') && r.status() === 404) wrong.push(`404 ${r.url()}`) })
  await page.goto('/')
  await pick(page, 'last-truck')
  await page.getByRole('button', { name: 'Reset scenario', exact: true }).click()
  await page.getByTestId('unleash').click()
  await expect(page.getByTestId('decision-headline')).toContainText('Verified agreement', { timeout: 30_000 })
  await page.getByTestId('tour-toggle').click()
  await expect(page.getByTestId('judge-tour')).toContainText('The business problem')
  await expect(page.getByTestId('judge-tour')).toContainText('$1,700')
  await page.getByTestId('tour-next').click()
  await expect(page.getByTestId('judge-tour')).toContainText('Reefer-01 is claimed twice')
  for (let i = 0; i < 3; i++) await page.getByTestId('tour-next').click()
  await expect(page.getByTestId('tour-title')).toContainText('validator proves feasibility')
  await expect(page.getByTestId('judge-tour')).toContainText('0 rows')
  await page.getByRole('button', { name: 'Close tour' }).click()
  for (const sid of ['vanishing-inventory', 'impossible-deadline', 'last-truck', 'vanishing-inventory']) {
    current = sid
    await page.locator('header select').first().selectOption(sid)
    await page.waitForTimeout(150)
  }
  await page.waitForTimeout(1500)
  expect(wrong).toEqual([])
})

test('pause, step and resume control the LangGraph workflow one node at a time', async ({ request }) => {
  const api = 'http://127.0.0.1:8788/api/v1'
  const sid = 'impossible-deadline'
  const count = async () => (await (await request.get(`${api}/scenarios/${sid}/events?after=0`)).json()).length
  const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
  await request.post(`${api}/scenarios/${sid}/reset`)
  await request.post(`${api}/scenarios/${sid}/runs`, { data: { pace: 1.1 } })
  expect((await (await request.post(`${api}/scenarios/${sid}/control`, { data: { action: 'pause' } })).json()).mode).toBe('paused')
  await sleep(2500) // let a node that was already executing finish
  const c1 = await count()
  await sleep(1500)
  expect(await count(), 'no progress while paused').toBe(c1)
  await request.post(`${api}/scenarios/${sid}/control`, { data: { action: 'step' } })
  await sleep(2500)
  const c2 = await count()
  expect(c2, 'one step advances the workflow').toBeGreaterThan(c1)
  await sleep(1500)
  expect(await count(), 'paused again after one node').toBe(c2)
  await request.post(`${api}/scenarios/${sid}/control`, { data: { action: 'resume' } })
  for (let i = 0; i < 400; i++) {
    const runs = await (await request.get(`${api}/scenarios/${sid}/runs`)).json()
    const last = runs[runs.length - 1]
    if (last.status !== 'RUNNING' && last.duration_ms !== undefined) { expect(last.outcome).toBe('INFEASIBLE'); return }
    await sleep(150)
  }
  throw new Error('run did not finish after resume')
})
