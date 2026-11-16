import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'
import vm from 'node:vm'
import ts from 'typescript'

async function browser(search = '', fetch = async () => Response.json({ id: 'user' })) {
  const saved = new Map()
  const local = new Map([['linklens.accessToken', 'legacy']])
  const events = []
  const window = {
    location: { search, pathname: '/', replace(url) { this.redirect = url } },
    sessionStorage: { getItem: k => saved.get(k), setItem: (k, v) => saved.set(k, v), removeItem: k => saved.delete(k) },
    localStorage: { removeItem: k => local.delete(k) },
    history: { replaceState(_a, _b, url) { window.location.cleaned = url } },
    dispatchEvent: event => events.push(event.type),
  }
  const context = vm.createContext({ window, fetch, Headers, URLSearchParams, Event })
  const modules = new Map()
  async function load(name) {
    if (modules.has(name)) return modules.get(name)
    const source = await readFile(new URL(`../src/api/${name}.ts`, import.meta.url), 'utf8')
    const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText
    const module = new vm.SourceTextModule(js, { context, initializeImportMeta(meta) { meta.env = {} } })
    modules.set(name, module)
    await module.link(spec => load(spec.replace('./', '')))
    return module
  }
  const auth = await load('auth')
  await auth.evaluate()
  return { auth: auth.namespace, client: modules.get('client').namespace, window, saved, local, events }
}

test('callback exchanges code once, restores destination, and cleans URL', async () => {
  const requests = []
  const b = await browser('?code=one-use&state=state', async (url, options) => {
    requests.push({ url, options })
    return Response.json({ id: 'sso-user' })
  })
  b.saved.set('linklens.ssoReturn', 'view=assistant&q=hello')
  const first = b.auth.restoreUser()
  assert.equal(first, b.auth.restoreUser())
  assert.equal((await first).id, 'sso-user')
  assert.equal(requests.length, 1)
  assert.equal(requests[0].url, '/api/auth/sso/callback')
  assert.deepEqual(JSON.parse(requests[0].options.body), { code: 'one-use', state: 'state' })
  assert.equal(requests[0].options.credentials, 'include')
  assert.equal(requests[0].options.headers.get('Authorization'), null)
  assert.equal(b.window.location.cleaned, '/?view=assistant&q=hello')
  assert.equal(b.local.size, 0)
})

test('server failure does not trigger logout or SSO navigation', async () => {
  const b = await browser('', async () => Response.json({ detail: 'temporary' }, { status: 503 }))
  await assert.rejects(b.auth.restoreUser(), { status: 503 })
  assert.deepEqual(b.events, [])
  assert.equal(b.window.location.redirect, undefined)
})

test('network failure does not trigger reauthentication', async () => {
  const b = await browser('', async () => { throw new TypeError('offline') })
  await assert.rejects(b.auth.restoreUser(), /offline/)
  assert.deepEqual(b.events, [])
})

test('business API 401 triggers session recovery; stream sends cookie and CSRF header', async () => {
  const requests = []
  const b = await browser('', async (_url, options) => {
    requests.push(options)
    return Response.json({ detail: 'expired' }, { status: 401 })
  })
  await assert.rejects(b.client.apiStream('/api/conversations/id/messages/stream'), { status: 401 })
  assert.deepEqual(b.events, ['linklens:unauthorized'])
  assert.equal(requests[0].credentials, 'include')
  assert.equal(requests[0].headers.get('X-LinkLens-Request'), '1')
})

test('login preserves local destination without forwarding code', async () => {
  const b = await browser('?view=assistant&q=hello&code=old&state=old')
  b.auth.startSSO()
  assert.equal(b.saved.get('linklens.ssoReturn'), 'view=assistant&q=hello')
  assert.equal(b.window.location.redirect, '/api/auth/sso/login')
})

test('SSO error stays on a retry screen instead of starting a redirect loop', async () => {
  const b = await browser('?error=access_denied&state=state')
  await assert.rejects(b.auth.restoreUser(), /SSO/)
  assert.equal(b.window.location.cleaned, '/')
  assert.equal(b.window.location.redirect, undefined)
})
