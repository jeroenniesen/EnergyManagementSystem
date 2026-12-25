// On-demand prototype test. Run with the frontend's Playwright installation.
const { createRequire } = require('node:module')
const { pathToFileURL } = require('node:url')
const path = require('node:path')
const assert = require('node:assert/strict')
const frontend = createRequire(path.resolve(__dirname, '../../ems/web/frontend/package.json'))
const { chromium, webkit } = frontend('@playwright/test')

async function walkthrough(page) {
  const choose = (id, value) => page.selectOption('#' + id, value)
  const tap = action => page.locator('[data-do="' + action + '"]').first().click()
  const shown = () => page.locator('#ems58-screen').innerText()
  await tap('open-car')
  await choose('device', 'book')
  assert.match(await shown(), /08:00/)
  await tap('back')
  await choose('entry', 'widgets')
  await choose('example', 'old')
  await tap('open-car')
  await tap('retry')
  assert.match(await shown(), /07:15/)
  await tap('back')
  await choose('entry', 'alert')
  await choose('example', 'cable')
  await tap('later')
  assert.match(await shown(), /07:25/)
  await tap('undo')
  await choose('entry', 'watch')
  await tap('wrist-car')
  await tap('back')
  await choose('entry', 'island')
  await choose('example', 'house')
  await tap('expand')
  await tap('open-home')
  assert.match(await shown(), /09:00/)
  await choose('example', 'old')
  await choose('entry', 'voice')
  await tap('ask-home')
  await tap('ask-car')
  assert.match(await shown(), /05:10/)
  assert.doesNotMatch(await shown(), /72%/)
  await choose('entry', 'widgets')
  await choose('example', 'charging')
  await tap('open-home')
  await tap('follow')
  assert.match(await shown(), /Thuisaccu/)
  await tap('open-home')
  await tap('follow')
  await tap('back')
  assert.equal(await page.inputValue('#entry'), 'widgets')
  await choose('entry', 'live')
  await choose('example', 'changed')
  await tap('open-car')
  await tap('changed')
  await tap('back')
  assert.match(await shown(), /08:30/)
  assert.doesNotMatch(await shown(), /08:00/)
  await choose('example', 'only')
  const entries = await page.locator('#entry option').evaluateAll(options => options.map(o => o.value))
  for (const entry of entries) {
    await choose('entry', entry)
    assert.doesNotMatch(await shown(), /Tibber|Tesla|Auto|stekker|rit |kabel/i)
  }
  await choose('example', 'charging')
  await choose('device', 'phone')
  await page.addScriptTag({path: frontend.resolve('axe-core/axe.min.js')})
  for (const colorScheme of ['light', 'dark']) {
    await page.emulateMedia({colorScheme})
    for (const entry of entries) {
      await choose('entry', entry)
      const failures = await page.evaluate(async () => {
        const result = await axe.run('#ems58', {runOnly:['wcag2a','wcag2aa','wcag21a','wcag21aa']})
        return result.violations.map(v => [v.id, v.nodes.map(n => n.target)])
      })
      assert.deepEqual(failures, [], [entry, colorScheme].join(' '))
    }
  }
}

function inspectLayouts() {
  const root = document.querySelector('#ems58')
  const screen = root.querySelector('#ems58-screen')
  const options = id => [...root.querySelector(id).options].map(o => o.value)
  function select(id, value) {
    const field = root.querySelector(id)
    field.value = value
    field.dispatchEvent(new Event('change', {bubbles:true}))
  }
  let count = 0
  function verify(context) {
    count++
    const elements = root.querySelectorAll('button,.panel,.app,.tile,.glass,.dial,.line,.caps,.note,.stack,.picker,.foot,#showcase,#ems58-screen')
    const overflow = [...elements].find(el => el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 2)
    if (overflow || document.documentElement.scrollWidth > innerWidth + 1) {
      throw Error('Overflow ' + context + ' in ' + (overflow?.className || 'page'))
    }
  }
  for (const entry of options('#entry')) for (const scene of options('#example')) {
    select('#entry', entry)
    select('#example', scene)
    verify([entry, scene])
    root.querySelector('#privacy').click()
    if (/%|08:00|07:14|Tibber|Tesla/.test(screen.textContent)) throw Error('Private preview ' + entry)
    root.querySelector('#privacy').click()
    if (scene === 'denied') continue
    if (entry === 'island') screen.querySelector('[data-do="expand"]').click()
    const open = screen.querySelector('[data-do^="open-"],[data-do^="wrist-"]')
    if (!open) continue
    open.click()
    const original = screen.textContent
    for (const device of options('#device')) {
      select('#device', device)
      verify([entry, scene, device])
      for (const time of original.match(/\d\d:\d\d/g) || []) {
        if (!screen.textContent.includes(time)) throw Error('Missing time ' + time + ' on ' + device)
      }
    }
  }
  return count
}

async function check(browserType) {
  const browser = await browserType.launch()
  try {
    const page = await browser.newPage({viewport:{width:980,height:850}, reducedMotion:'reduce'})
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.goto(pathToFileURL(path.join(__dirname, 'ems-apple.html')).href)
    await walkthrough(page)
    for (const large of [false,true]) for (const width of [320,390,736,980]) {
      await page.locator('#font').setChecked(large)
      await page.setViewportSize({width,height:800})
      console.log(browserType.name(), large, width, await page.evaluate(inspectLayouts))
    }
    assert.deepEqual(errors, [])
  } finally {
    await browser.close()
  }
}
check(process.argv.includes('--webkit') ? webkit : chromium).catch(error => {
  console.error(error)
  process.exitCode = 1
})
