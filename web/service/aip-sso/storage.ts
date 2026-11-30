import type { WebAppAddress } from '../webapp-address'
import { getWebAppScopeKey } from '../webapp-address'

function accessTokenKey(address: WebAppAddress) {
  return `aip-access-token-${getWebAppScopeKey(address)}`
}

export function getAipAccessToken(address: WebAppAddress | null) {
  // oxlint-disable-next-line no-restricted-globals -- Tokens are stored under a dynamic per-WebApp key shared with the existing auth adapter.
  return address ? localStorage.getItem(accessTokenKey(address)) || '' : ''
}

export function setAipAccessToken(address: WebAppAddress, token: string) {
  // oxlint-disable-next-line no-restricted-globals -- Tokens are stored under a dynamic per-WebApp key shared with the existing auth adapter.
  localStorage.setItem(accessTokenKey(address), token)
}

export function clearAipAccessToken(address: WebAppAddress | null) {
  // oxlint-disable-next-line no-restricted-globals -- Tokens are stored under a dynamic per-WebApp key shared with the existing auth adapter.
  if (address) localStorage.removeItem(accessTokenKey(address))
}
