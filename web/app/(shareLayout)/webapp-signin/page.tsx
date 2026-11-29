'use client'
import { useSuspenseQuery } from '@tanstack/react-query'
import * as React from 'react'
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import AppUnavailable from '@/app/components/base/app-unavailable'
import { LoadingPlaceholder } from '@/app/components/base/loading-placeholder'
import { useWebAppStore } from '@/context/web-app-context'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
import { AccessMode } from '@/models/access-control'
import { useRouter, useSearchParams } from '@/next/navigation'
import { resolveWebAppAddress } from '@/service/webapp-address'
import { webAppLogout } from '@/service/webapp-auth'
import { getClientLoginFallback } from '@/utils/login-redirect'
import { replaceLoginRedirect } from '@/utils/login-redirect.client'
import { basePath } from '@/utils/var'
import ExternalMemberSsoAuth from './components/external-member-sso-auth'
import { resolveWebAppLoginRedirect } from './login-redirect'
import NormalForm from './normalForm'

const subscribeToOrigin = () => () => {}
const getClientOrigin = () => window.location.origin
const getServerOrigin = () => undefined

function WebSSOForm() {
  const { t } = useTranslation(['login', 'share'])
  const { data: systemFeatures } = useSuspenseQuery(systemFeaturesQueryOptions())
  const webAppAccessMode = useWebAppStore((s) => s.webAppAccessMode)
  const searchParams = useSearchParams()
  const router = useRouter()

  const redirectUrl = searchParams.get('redirect_url')
  const currentOrigin = useSyncExternalStore(subscribeToOrigin, getClientOrigin, getServerOrigin)
  const loginRedirect = resolveWebAppLoginRedirect(redirectUrl, currentOrigin)

  useEffect(() => {
    const aipAccessToken = searchParams.get('aip_access_token')
    const aipPassport = searchParams.get('aip_passport')
    if (!aipAccessToken || !aipPassport || !loginRedirect) return
    const destination = new URL(loginRedirect.target.href)
    destination.searchParams.delete('aip_access_token')
    destination.searchParams.delete('aip_passport')
    window.localStorage.setItem('access_token', aipAccessToken)
    window.localStorage.setItem(`passport-${loginRedirect.address.kind === 'environment' ? `environment:${loginRedirect.address.code}` : loginRedirect.address.code}`, aipPassport)
    window.location.replace(destination.href)
  }, [loginRedirect, searchParams])

  useEffect(() => {
    if (process.env.NEXT_PUBLIC_AIP_SSO_ENABLED !== 'true' || !loginRedirect) return
    const params = new URLSearchParams({
      app_code: loginRedirect.appCode,
      redirect_url: loginRedirect.target.href,
    })
    window.location.replace(`/api/aip/sso/login?${params.toString()}`)
  }, [loginRedirect])

  useEffect(() => {
    if (!resolveWebAppLoginRedirect(redirectUrl, window.location.origin))
      replaceLoginRedirect(getClientLoginFallback(), router.replace, basePath)
  }, [redirectUrl, router])

  const getSigninUrl = useCallback(() => {
    const params = new URLSearchParams()
    const resolvedRedirect = resolveWebAppLoginRedirect(redirectUrl, window.location.origin)
    if (resolvedRedirect) params.set('redirect_url', resolvedRedirect.target.href)
    return `/webapp-signin?${params.toString()}`
  }, [redirectUrl])

  const backToHome = useCallback(async () => {
    await webAppLogout(resolveWebAppAddress())
    const url = getSigninUrl()
    router.replace(url)
  }, [getSigninUrl, router])

  if (!loginRedirect) {
    return (
      <div className="flex h-full items-center justify-center">
        <LoadingPlaceholder />
      </div>
    )
  }

  if (!systemFeatures.webapp_auth.enabled) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['webapp.disabled'], { ns: 'login' })}
        </p>
      </div>
    )
  }
  if (
    webAppAccessMode &&
    (webAppAccessMode === AccessMode.ORGANIZATION ||
      webAppAccessMode === AccessMode.SPECIFIC_GROUPS_MEMBERS)
  ) {
    return (
      <div className="w-full max-w-100">
        <NormalForm />
      </div>
    )
  }

  if (webAppAccessMode && webAppAccessMode === AccessMode.EXTERNAL_MEMBERS)
    return <ExternalMemberSsoAuth />

  return (
    <div className="flex h-full flex-col items-center justify-center gap-y-4">
      <AppUnavailable className="size-auto" isUnknownReason={true} />
      <button
        type="button"
        className="cursor-pointer appearance-none system-sm-regular text-text-tertiary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        onClick={backToHome}
      >
        {t(($) => $['login.backToHome'], { ns: 'share' })}
      </button>
    </div>
  )
}

export default React.memo(WebSSOForm)
