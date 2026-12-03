'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import {
  Button,
  Form,
  InlineNotification,
  PasswordInput,
  Stack,
  TextInput,
  Tile
} from '@carbon/react'
import { toast } from 'sonner'
import { useStore } from '@/store'
import { AuthAPIError, getMeAPI, loginAPI, resolveBearer } from '@/api/auth'
import { effectiveRole, endpointBase, parseLoginLink } from '@/lib/auth'
import type { LoginRequest } from '@/types/auth'

// Login-link codes this page load has read. Next's router can restore the URL
// a page first loaded with, fragment included, on a later client-side visit.
const readCodes = new Set<string>()

type Method = 'password' | 'code' | 'credential'

/**
 * The sign-in page. It offers name and password, an invite or reset code
 * with a new password ("Have an invite code?"), a token or sign-in key held
 * already (an `agno_pat_` or a CLI `ixp_` key, by the credential rule), and
 * redeems a login link from `ixora ui` (`#code=…&endpoint=…`) with no
 * password. A link never redeems on its own: the page names its endpoint and
 * waits for a click, since the API cannot say whose account a code signs in
 * to before redeeming it. After it redeems, the account is shown. The
 * credential it receives becomes the endpoint's stored credential.
 */
export default function LoginPageClient() {
  const router = useRouter()
  const hydrated = useStore((s) => s.hydrated)
  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const signIn = useStore((s) => s.signIn)

  const [endpoint, setEndpoint] = useState('')
  const [method, setMethod] = useState<Method>('password')
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [credential, setCredential] = useState('')
  // A login link waiting for the user to confirm its endpoint.
  const [link, setLink] = useState<{ code: string; base: string; replaces: boolean } | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  function signedIn(
    base: string,
    stored: string,
    user: { name: string; role: string },
    fromLink = false
  ) {
    signIn(base, stored)
    const title = `Signed in to ${new URL(base).host} as ${user.name} (${user.role})`
    if (fromLink) {
      // The account was not known before redeeming: keep it in view.
      toast.success(title, {
        description: 'Not your account? Sign out from the header.',
        duration: 15_000
      })
    } else {
      toast.success(title)
    }
    router.replace('/chat')
  }

  async function submit(target: string, request: LoginRequest, fromLink = false) {
    const base = endpointBase(target)
    setBusy(true)
    setError(null)
    try {
      const response = await loginAPI(base, request)
      signedIn(base, response.sign_in_key, response.user, fromLink)
    } catch (err) {
      if (err instanceof AuthAPIError && err.errorId === 'password_required' && 'code' in request) {
        // An invite or reset code: the server kept it unused; ask for a password.
        setMethod('code')
        setCode(request.code)
        setNotice(`Invited as ${String(err.body.name)} (${String(err.body.role)}). Choose a password.`)
      } else {
        setError(err instanceof Error ? err.message : String(err))
      }
      setBusy(false)
    }
  }

  // A token or key the user already holds: stored only once the endpoint accepts it.
  async function submitCredential(target: string, value: string) {
    const base = endpointBase(target)
    setBusy(true)
    setError(null)
    try {
      const bearer = await resolveBearer(base, value)
      const me = await getMeAPI(base, bearer.token)
      if (!me) throw new Error('The endpoint refused this token or key.')
      // A service account's user_id is sa:<name>; a person's is their name.
      signedIn(base, value, { name: me.user_id, role: effectiveRole(me) })
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  // Prefill the endpoint, then read a login link once, strip it from the URL
  // and history, and ask before redeeming it.
  useEffect(() => {
    if (!hydrated) return
    setEndpoint(selectedEndpoint)
    const found = parseLoginLink(window.location.hash)
    if (!found) return
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + window.location.search
    )
    if (readCodes.has(found.code)) return
    readCodes.add(found.code)
    const base = endpointBase(found.endpoint ?? selectedEndpoint)
    // The form keeps the selected endpoint: a cancelled link leaves no trace.
    const replaces = useStore
      .getState()
      .savedEndpoints.some((e) => endpointBase(e.url) === base && e.credential)
    setLink({ code: found.code, base, replaces })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated])

  const withCode = method === 'code'
  const mismatch = withCode && confirm !== '' && confirm !== password

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    if (link) {
      const { code: linkCode, base } = link
      setLink(null)
      void submit(base, { code: linkCode }, true)
    } else if (method === 'credential') {
      void submitCredential(endpoint, credential.trim())
    } else if (withCode) {
      if (mismatch) return
      void submit(endpoint, { code: code.trim(), password })
    } else {
      void submit(endpoint, { name: name.trim(), password })
    }
  }

  function choose(next: Method) {
    setMethod(next)
    setLink(null)
    setPassword('')
    setConfirm('')
    setCredential('')
    setNotice(null)
    setError(null)
  }

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        minHeight: '100vh',
        padding: '2rem 1rem',
        background: 'var(--cds-background)'
      }}
    >
      <Tile style={{ width: '100%', maxWidth: '26rem', padding: '2rem' }}>
        <Form onSubmit={handleSubmit}>
          <Stack gap={6}>
            <h1 className="cds--heading-04" style={{ margin: 0 }}>
              Sign in to iXora
            </h1>
            {link ? (
              <InlineNotification
                kind="warning"
                lowContrast
                hideCloseButton
                title={`Sign in to ${new URL(link.base).host}?`}
                subtitle={
                  `This link from ixora ui signs this browser in to ${link.base}, ` +
                  'as the account that created the link; the account is shown once you continue. ' +
                  (link.replaces
                    ? 'It replaces the current sign-in for that endpoint. '
                    : '') +
                  'Continue only if you ran ixora ui yourself.'
                }
              />
            ) : (
              <TextInput
                id="login-endpoint"
                labelText="API URL"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                required
              />
            )}
            {link ? null : method === 'credential' ? (
              <PasswordInput
                id="login-credential"
                labelText="Token or sign-in key"
                helperText="An agno_pat_ service-account token, or an ixp_ sign-in key."
                autoComplete="off"
                value={credential}
                onChange={(e) => setCredential(e.target.value)}
                required
              />
            ) : withCode ? (
              <>
                <TextInput
                  id="login-code"
                  labelText="Invite code"
                  placeholder="ixc_…"
                  autoComplete="off"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  required
                />
                <PasswordInput
                  id="login-new-password"
                  labelText="Choose a password (12+ characters)"
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
                <PasswordInput
                  id="login-confirm-password"
                  labelText="Confirm password"
                  autoComplete="new-password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  invalid={mismatch}
                  invalidText="The passwords do not match."
                  required
                />
              </>
            ) : (
              <>
                <TextInput
                  id="login-name"
                  labelText="User"
                  autoComplete="username"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                />
                <PasswordInput
                  id="login-password"
                  labelText="Password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </>
            )}
            {notice && (
              <InlineNotification kind="info" lowContrast hideCloseButton title={notice} />
            )}
            {error && (
              <InlineNotification kind="error" lowContrast hideCloseButton title={error} />
            )}
            <Button type="submit" disabled={busy || mismatch}>
              {busy
                ? 'Signing in…'
                : link
                  ? `Sign in to ${new URL(link.base).host}`
                  : 'Sign in'}
            </Button>
            {method !== 'password' || link ? (
              <Button kind="ghost" size="sm" onClick={() => choose('password')} disabled={busy}>
                {link ? 'Cancel' : 'Sign in with a password'}
              </Button>
            ) : null}
            {!link && method !== 'code' ? (
              <Button kind="ghost" size="sm" onClick={() => choose('code')} disabled={busy}>
                Have an invite code?
              </Button>
            ) : null}
            {!link && method !== 'credential' ? (
              <Button kind="ghost" size="sm" onClick={() => choose('credential')} disabled={busy}>
                Use a token or sign-in key
              </Button>
            ) : null}
          </Stack>
        </Form>
      </Tile>
    </div>
  )
}
