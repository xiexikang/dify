import type { WebAppLoginRedirect } from '@/app/(shareLayout)/webapp-signin/login-redirect'
import { queryOptions, skipToken, useQuery } from '@tanstack/react-query'
import { useEffect, useSyncExternalStore } from 'react'
import { z } from 'zod'
import { PUBLIC_API_PREFIX } from '@/config'
import { parseWebAppAddress } from '../webapp-address'
import { setWebAppPassport } from '../webapp-auth'
import { setAipAccessToken } from './storage'

const statusSchema = z.object({ managed: z.boolean(), message: z.string().optional() })
const credentialsSchema = z.object({ access_token: z.string().min(1), passport: z.string().min(1) })
const subscribe = () => () => {}
const clientFragment = () => window.location.hash
const serverFragment = () => ''

async function requestJson<T>(path: string, init?: RequestInit) {
  // oxlint-disable-next-line no-restricted-globals -- AIP SSO exchange must carry its HttpOnly transaction cookie through a public transport.
  const response = await fetch(`${PUBLIC_API_PREFIX}${path}`, {
    credentials: 'include',
    ...init,
  })
  if (!response.ok) throw new Error(`AIP SSO request failed: ${response.status}`)
  return response.json() as Promise<T>
}

function exchangeQueryOptions(
  ticket: string | null,
  appCode: string | undefined,
  targetHref: string | undefined,
) {
  return queryOptions({
    queryKey: ['aip-sso-exchange', ticket, appCode, targetHref],
    queryFn:
      ticket && appCode && targetHref
        ? async () => {
            const destination = new URL(targetHref, window.location.origin)
            return credentialsSchema.parse(
              await requestJson<unknown>('/aip/sso/exchange', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  ticket,
                  app_code: appCode,
                  redirect_url: destination.pathname + destination.search + destination.hash,
                }),
              }),
            )
          }
        : skipToken,
    staleTime: Infinity,
    gcTime: 0,
  })
}

function statusQueryOptions(appCode: string | undefined) {
  return queryOptions({
    queryKey: ['aip-sso-status', appCode],
    queryFn: async () =>
      statusSchema.parse(
        await requestJson<unknown>(`/aip/sso/status?app_code=${encodeURIComponent(appCode || '')}`),
      ),
    staleTime: 0,
  })
}

export function useAipSsoLogin(loginRedirect: WebAppLoginRedirect | null) {
  const fragment = useSyncExternalStore(subscribe, clientFragment, serverFragment)
  const tokens = new URLSearchParams(fragment.slice(1))
  const ticket = tokens.get('aip_ticket')
  const appCode = loginRedirect?.appCode
  const targetHref = loginRedirect?.target.href
  const isPublishedApp = loginRedirect?.address.kind !== 'environment'
  const callback = Boolean(ticket)
  const exchange = useQuery({
    ...exchangeQueryOptions(ticket, appCode, targetHref),
    enabled: isPublishedApp,
    retry: false,
  })
  const status = useQuery({
    ...statusQueryOptions(appCode),
    enabled: Boolean(appCode && isPublishedApp && !callback),
    retry: false,
  })

  useEffect(() => {
    if (!appCode || !targetHref || !isPublishedApp) return
    const destination = new URL(targetHref, window.location.origin)
    const address = parseWebAppAddress(destination.pathname)
    if (!address) return
    if (exchange.data) {
      setAipAccessToken(address, exchange.data.access_token)
      setWebAppPassport(address, exchange.data.passport)
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
      window.location.replace(destination.href)
      return
    }
    if (!callback && status.data?.managed && !status.data.message) {
      const params = new URLSearchParams({
        app_code: appCode,
        redirect_url: destination.pathname + destination.search + destination.hash,
      })
      window.location.replace(`${PUBLIC_API_PREFIX}/aip/sso/login?${params.toString()}`)
    }
  }, [exchange.data, callback, appCode, targetHref, isPublishedApp, status.data])

  if (!isPublishedApp) return 'unmanaged'
  if (status.isError || status.data?.message || exchange.isError) return 'error'
  if (callback || status.isPending || status.data?.managed) return 'pending'
  return 'unmanaged'
}
